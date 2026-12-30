#!/usr/bin/env python3
"""Build a v4 A-slot normal boot image from the installed Tango and board firmware."""
import argparse
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zlib

from pyfatfs.PyFatFS import PyFatFS
import fdt
import nx769j_adsp
import nx769j_adsp_ram as adsp_ram
import nx769j_stock_fdt
import nx769j_wifi

ROOT = Path(__file__).resolve().parents[1]
REC = runpy.run_path(str(ROOT / 'scripts/build-recovery-menu-image.py'))
adt_node = runpy.run_path(str(ROOT / 'scripts/extract-ipsw-pins.py'))['adt_node']
data_adt_tool = runpy.run_path(str(ROOT / 'scripts/nx769j_data_adt.py'))
add_scratch_data_marker = data_adt_tool['add_scratch_data_marker']
check_scratch_data_marker = data_adt_tool['check_scratch_data_marker']
PINS = dict(runpy.run_path(str(ROOT / 'scripts/build-ram-probe-payload.py'))['KERNEL_CDC'],
            **{'kernel.macho': 'c8f459b910861a4ccac528abcb1bb94cc6748fe0a7f6c8e5e35a55917ef8cbe9'})
BASE, INFO, ENTRY, SHIM, FAT = 0xa8000000, 0x02800000, 0x02801000, 0x02820000, 0x02b21000
FD_ADDRESS, LIMIT = 0xa7100000, 0xb8000000
LEGACY_SIZE, LARGE_SIZE = 64 << 20, 128 << 20
FAT_TAG = b'NX769J-FAT-RAM02'
PROFILE = 'ios-27.0.1-24A446'
GZIP_LOAD_OFFSET = 0x80000
ORIGINAL = '5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110'
SIGNATURE = 0x315257504a36374e
require = REC['require']


def option_int(value):
    return int(str(value), 0)


def checked_fat(source, dest, kernel_sha256):
    shutil.copyfile(source, dest)
    require(dest.stat().st_size == LEGACY_SIZE, 'Unexpected FAT size')
    with PyFatFS(str(dest)) as volume:
        menu = '/EFI/UniXNU/unixnu.toml'
        require(volume.readbytes(menu) == REC['MENU'].read_bytes(), 'Expected the verified recovery FAT')
        volume.writebytes(menu, (ROOT / 'firmware/menu/power-on.toml').read_bytes())
    with PyFatFS(str(dest), read_only=True) as volume:
        require(volume.readbytes(menu) == (ROOT / 'firmware/menu/power-on.toml').read_bytes(), 'FAT menu readback')
        for name, pin in {**PINS, 'kernel.macho': kernel_sha256}.items():
            data = volume.readbytes('/EFI/UniXNU/Payloads/' + name)
            require(hashlib.sha256(data).hexdigest() == pin, name)
            if name == 'kernel.macho':
                require(b'no unixnu partition' in data and b'no userdata partition' not in data,
                        'Expected the dedicated unixnu GPT root driver')
    return dest.read_bytes()


# The 16 GiB NX769J SKU exposes upper memory as four conventional runs.
# DarwinBoot owns the 14 GiB envelope from High_RAM0 through High_RAM3; the
# two holes stay excluded from the XNU window by the ADT table.
HIGH_RAM = (
    ('High_RAM0', 0x880000000, 0x02F700000),
    ('High_RAM1', 0x8B0000000, 0x008F00000),
    ('High_RAM2', 0x8C0000000, 0x140000000),
    ('High_RAM3', 0xA00000000, 0x200000000),
)
HIGH_BASE = HIGH_RAM[0][1]
HIGH_SIZE = OWNED_SIZE = 0x380000000
LEGACY_OWNED_SIZE = 3 << 30
DRAM_SIZE = 0xB80000000
OWNED_RANGE_SLOTS = 64
BASE_FAT = 'a2e82b70273f98a2ef393eee45387d535dd449ab7712298c504427e3d5329bf4'
DATA_SEED = '09ec91c102655901cf43e05b191de6bf63cd7d0ffe340ae52dbae2bd6e2605dd'
DATA_UUID = '69971F45-B35F-4712-9051-376F36B9DDBC'
DATA_ADT = 'c2777a3db7f2bb72a5ad9e53dea6459f8774f809c8cb18a43dea50be0528661f'
DATA_TRUST = 'd29198a360894248df37b1aab9c470596903048c7333c732e7d7a7f251dbbd5c'


def check_memory_window(spec):
    """Pin the 24A446 SKU to the live MemoryMapLib high-RAM split."""
    adt = spec['adt']
    owned = option_int(adt['owned_memory_size'])
    excluded = option_int(adt.get('owned_memory_excluded_ranges', 0))
    outside = option_int(adt.get('owned_memory_outside_ranges', 0))
    span = HIGH_RAM[-1][1] + HIGH_RAM[-1][2] - HIGH_RAM[0][1]
    require(option_int(spec['dram_size']) == DRAM_SIZE, 'Expected the NX769J 16 GiB DDR envelope')
    require(owned == OWNED_SIZE == span, 'Expected a 14 GiB DarwinBoot high-memory window')
    require(excluded == outside == OWNED_RANGE_SLOTS,
            'Expected 64 excluded and 64 outside high-memory ranges')
    args = spec['kernel_args']
    for option in ('window-auto=0', 'outside-bs=0', 'outside-splash-tail=0',
                   'payload-disk-outside=0', 'vm_compression_limit=524288'):
        key = option.partition('=')[0]
        require([item for item in args if item.partition('=')[0] == key] == [option],
                'Split-memory boot requires exactly one ' + option)
    require(not any(item.partition('=')[0] in ('maxmem', 'outside-unused-pil') for item in args),
            'Do not truncate the managed span or reclaim firmware memory')
    require(all(left[1] + left[2] <= right[1] for left, right in zip(HIGH_RAM, HIGH_RAM[1:])),
            'High_RAM descriptors must be ordered and separated by the live holes')


def high_ram_descriptor(name, address, length):
    return struct.pack('<32sQQIIIIQ', name.encode(), address, length, 1, 0, 0x703c07, 7, 1)


def check_high_ram_descriptors(fd):
    """Require every split conventional descriptor, not the obsolete 4 GiB run."""
    require(high_ram_descriptor('High_RAM', 0x8c0000000, 4 << 30) not in fd,
            'FD contains the obsolete single High_RAM descriptor')
    for name, address, length in HIGH_RAM:
        require(fd.count(high_ram_descriptor(name, address, length)) == 1,
                'FD requires exactly one ' + name + ' conventional memory descriptor')


def data_adt(blob):
    require(hashlib.sha256(blob).hexdigest() == PINS['kernel.macho.adt'], 'Unknown base ADT')
    # The measured tree has one memory-map node with name and TrustCache properties.
    def map_header(count):
        return struct.pack('<II32sI12s', count, 0, b'name', 11, b'memory-map')

    def memory_request(count):
        return struct.pack('<32sIQ', b'darwinboot-memory-size', 8, count)

    result = blob.replace(map_header(2), map_header(3) + struct.pack('<32sI16x', b'PackedRAMDisk', 16))
    result = result.replace(memory_request(256 << 20), memory_request(LEGACY_OWNED_SIZE))
    require(hashlib.sha256(result).hexdigest() == DATA_ADT, 'Unexpected 3 GiB Data ADT')
    return result


def scratch_data_adt(blob):
    """Allow APFS scratch Data without opening the production SEP path."""
    changed = add_scratch_data_marker(blob)
    check_scratch_data_marker(changed)
    return changed


def lockscreen_fat(args, dest):
    shutil.copyfile(args.fat, dest)
    with dest.open('rb') as fp:
        require(hashlib.file_digest(fp, 'sha256').hexdigest() == BASE_FAT, 'Expected the verified union boot FAT')
    kernel = args.lockscreen_kernel.read_bytes()
    seed = args.data_seed.read_bytes()
    require(hashlib.sha256(kernel).hexdigest() == args.root_kernel_sha256, 'Unexpected Data kernel')
    require(hashlib.sha256(seed).hexdigest() == DATA_SEED, 'Expected the checked 20F66 OwnerData seed')
    require(all(value in kernel for value in (DATA_UUID.encode(), b'no unixnu partition', b'nx769j-data-init\0'))
            and b'no userdata partition' not in kernel, 'Expected the dedicated Data kernel')
    menu_path = '/EFI/UniXNU/unixnu.toml'
    prefix = '/EFI/UniXNU/Payloads/'
    with PyFatFS(str(dest), utc=True) as volume:
        installed = volume.readbytes(prefix + 'kernel.macho')
        policies = ROOT / '.cache/verified-root/policies/ios-16.5-20F66'
        for name, size in (('OS.policy.bin', 544), ('SystemOS.policy.bin', 544), ('trusted-key.bin', 395)):
            policy = (policies / name).read_bytes()
            require(len(policy) == size and policy in installed and policy in kernel,
                    'Signed root input differs from the installed kernel: ' + name)
        files = {menu_path: (ROOT / 'firmware/menu/lockscreen.toml').read_bytes(),
                 prefix + 'kernel.macho': kernel, prefix + 'scratch-data.img': seed,
                 prefix + 'kernel.macho.adt': data_adt(volume.readbytes(prefix + 'kernel.macho.adt'))}
        for name, data in files.items():
            if volume.exists(name):
                volume.remove(name)
            volume.writebytes(name, data)
            # Match UniXNU's FAT epoch when recreating directory entries.
            volume.setinfo(name, {'details': dict.fromkeys(('created', 'modified', 'accessed'), 315532800)})
    with PyFatFS(str(dest), read_only=True) as volume:
        for name, data in files.items():
            require(volume.readbytes(name) == data, 'FAT readback failed for ' + name)
        trust = volume.readbytes(prefix + 'kernel.macho.trustcache')
        require(hashlib.sha256(trust).hexdigest() == DATA_TRUST, 'Unexpected root trust cache')
    return dest.read_bytes()


def check_geometry(boot_sector, size):
    require(size in (LEGACY_SIZE, LARGE_SIZE) and len(boot_sector) >= 512 and
            boot_sector[11:13] == b'\x00\x02' and boot_sector[19:21] == b'\0\0' and
            int.from_bytes(boot_sector[32:36], 'little') * 512 == size and boot_sector[510:512] == b'\x55\xaa',
            'FAT BPB does not match the RAM volume')


def check_kernel(kernel, record, profile):
    digest = hashlib.sha256(kernel).hexdigest()
    require(record.get('candidate_sha256') == digest and record.get('candidate_bytes') == len(kernel),
            'Kernel differs from the build record')
    require(len(kernel) >= 32 and struct.unpack_from('<3I', kernel) == (0xfeedfacf, 0x100000c, 0xc0000002)
            and b'24A446' in kernel and b'no userdata partition' not in kernel, 'Expected the 24A446 ARM64e kernel')
    kind = struct.unpack_from('<I', kernel, 12)[0]
    if kind == 2:
        require(record.get('format') == 'MH_EXECUTE' and record.get('native_sha256') == digest and
                record.get('mode') == 'native-only' and record.get('prelink_skipped') is True and
                record.get('kernelcache_kexts_added') is False, 'Missing native-only build record')
    else:
        prelink = profile['kernel']['prelink']
        initializer, address = prelink['early_security_init'].split('=')
        require(kind == 12 and record.get('format') == 'MH_FILESET' and record.get('candidate_written') is True and
                record.get('allow_missing') is False and record.get('mapping_complete') is True and
                record.get('missing') == {} and record.get('stubbed') == {} and
                record.get('inputs', {}).get('kernelcache_sha256') == prelink['kernelcache_sha256'] and
                record['inputs'].get('entry') == 'com.apple.kernel' and
                record.get('early_security_init') == {initializer: address} and
                set(prelink['roots']).issubset(record.get('closure') or []),
                'Incomplete or mismatched D94AP fileset')


def check_adt(blob, profile, spec, has_addon, has_data=False):
    def child(node, name):
        matches = [n for n in node['children'] if n['name'] == name]
        require(len(matches) == 1, 'Expected exactly one ADT node named ' + name)
        return matches[0]

    try:
        end, root = adt_node(blob, 0)
    except (struct.error, RecursionError) as error:
        raise ValueError('Malformed ADT') from error
    identity = profile['ipsw']
    props = root['props']
    require(end == len(blob) and props.get('model') == identity['product'].encode() + b'\0' and
            props.get('compatible', b'').startswith(identity['device_class'].upper().encode() + b'\0'),
            'Unexpected D94AP ADT identity or length')
    owned = option_int(spec['adt']['owned_memory_size'])
    vnode_target = owned // 65536 + 1024
    defaults = child(root, 'defaults')['props']
    require('hw.memsize' not in defaults, 'Do not cap the split window through hw.memsize')
    require(defaults.get('kern.maxvnodes') == struct.pack('<I', vnode_target),
            'D94AP ADT must size vnodes for its owned memory window')
    chosen = child(root, 'chosen')
    props = chosen['props']
    require(props.get('dram-base') == struct.pack('<Q', 0x80000000) and
            props.get('dram-size') == struct.pack('<Q', DRAM_SIZE),
            'Unexpected physical DRAM envelope')
    seed = props.get('unique-chip-id', b'')
    require(props.get('chip-id') == struct.pack('<I', identity['chip_id']) and
            props.get('board-id') == struct.pack('<I', identity['board_id']) and
            props.get('darwinboot-memory-size') == struct.pack('<Q', owned) and
            len(props.get('random-seed', b'')) == 256 and len(seed) == 8 and any(seed),
            'Unexpected D94AP ADT chosen properties')
    for key, name in (('owned_memory_excluded_ranges', 'darwinboot-memory-excluded'),
                      ('owned_memory_outside_ranges', 'darwinboot-memory-outside')):
        slots = option_int(spec['adt'].get(key, 0))
        if slots:
            require(props.get(name) == bytes(16 * slots), 'Unexpected ' + name + ' table')
        else:
            require(name not in props, 'Unexpected ' + name + ' table')
    if has_data and spec['adt'].get('data_no_sep'):
        filesystems = child(root, 'filesystems')
        require(filesystems['props'].get('DoNotUseSEP') == data_adt_tool['MARKER_VALUE'],
                'Development Data requires /filesystems/DoNotUseSEP=1')
    memory = child(chosen, 'memory-map')
    expected = {'name': b'memory-map\0', 'TrustCache': bytes(16)}
    if has_data:
        expected['PackedRAMDisk'] = bytes(16)
    if has_addon:
        expected['GpuAddon'] = bytes(16)
    require(memory['props'] == expected and not memory['children'], 'Unexpected ADT sidecar mappings')
    return root


def startup_adt(blob, profile, spec, *, has_addon=False):
    """Provide a local startup identity for MobileGestalt, not a Wi-Fi driver.

    As in giulia and houji, add a single six-byte property to the development
    RAM image only. Never replace a supplied address. Preserve the original
    flags, padding and order of every property, including the random seed.
    """
    tree = check_adt(blob, profile, spec, has_addon, True)
    chosen = next(n for n in tree['children'] if n['name'] == 'chosen')
    key = 'mac-address-wifi0'
    if key in chosen['props']:
        addr = chosen['props'][key]
        require(len(addr) == 6 and any(addr) and not addr[0] & 1, 'Bad existing Wi-Fi identity')
        return blob
    seed = chosen['props']['unique-chip-id']
    addr = bytearray(hashlib.sha256(b'nx769j-d94ap-development-wifi-v1\0' + seed).digest()[:6])
    addr[0] = (addr[0] & 0xfc) | 2

    def end_of_properties(at, node):
        count, = struct.unpack_from('<I', blob, at)
        require(count == len(node['props']), 'Duplicate ADT property')
        at += 8
        for _ in range(count):
            size, = struct.unpack_from('<I', blob, at + 32)
            at += 36 + (((size & 0x7fffffff) + 3) & ~3)
        return at

    start = end_of_properties(0, tree)
    for child in tree['children']:
        if child is chosen:
            break
        start, _ = adt_node(blob, start)
    at = end_of_properties(start, chosen)
    prop = struct.pack('<32sI6s2x', key.encode(), 6, addr)
    changed = (blob[:start] + struct.pack('<I', len(chosen['props']) + 1) + blob[start+4:at] + prop + blob[at:])
    chosen['props'][key] = bytes(addr)
    require(check_adt(changed, profile, spec, has_addon, True) == tree, 'Unexpected startup ADT changes')
    return changed


def check_ufs_handoff(root):
    """Check the D94AP UFS route before handing the ADT to XNU."""
    buses = [node for node in root['children'] if node['name'] == 'arm-io']
    require(len(buses) == 1, 'Expected one arm-io bus for UFS')
    children = buses[0]['children']
    hosts = [node['props'] for node in children if node['name'] == 'ufshc']
    providers = [node['props'] for node in children if node['name'] == 'apps-smmu']
    require(len(hosts) == len(providers) == 1, 'Expected one UFS host and one apps SMMU')
    host, smmu = hosts[0], providers[0]
    # IODTGetICellCounts dereferences the parent found by AAPL,phandle.
    # The format 2 exporter emits phandle. ArmCpu attaches INTID 297 itself.
    require('interrupts' not in host and 'interrupt-parent' not in host,
            'UFS completion belongs to ArmCpu. Keep interrupts-extended in the FDT')
    handle = smmu.get('phandle', b'')
    require(len(handle) == 4 and any(handle) and smmu.get('#iommu-cells') == struct.pack('<I', 2)
            and host.get('iommus') == handle + struct.pack('<II', 0x60, 0),
            'Unexpected UFS apps-SMMU stream')


def check_gop_display(root, record, arguments):
    """A RAM boot must pair the D94AP framebuffer provider with one real DT nub."""
    for arg in ('offline-mobile-graphics-load=1', 'offline-legacy-register=1', 'offline-legacy-phase=4',
                'offline-legacy-gop=1', 'offline-legacy-pm=1', 'offline-legacy-validate=1',
                'offline-legacy-transfer=1', 'offline-legacy-cpu-present=1', 'dpu-scanout=0', 'vsync=120', 'nx769j-keys=1', 'nx769j-hid=1',
                'nx769j-touch=1', 'offline-key-events=1', 'sheng-aks=1'):
        require([a for a in arguments if a.partition('=')[0] == arg.partition('=')[0]] == [arg],
                'CPU display requires exactly one ' + arg)
    forbidden = ('fb-diff', 'nx769j-keyinject', 'offline-hid-home', 'offline-hid-auto-home',
                 'offline-keystore', 'sheng-aks-sls')
    require(not any(a.partition('=')[0] in forbidden for a in arguments), 'Unsupported display, input or RAM state override')
    # Houji separates presenter ownership from the component's GPU-copy mode.
    # Keep both defaults absent and require this exact pair for the controlled slice.
    gpu_pair = [a for a in arguments if a.partition('=')[0] in ('sheng-fb-gpu', 'fb-gpu')]
    require(not gpu_pair or (sorted(gpu_pair) == ['fb-gpu=1', 'sheng-fb-gpu=1'] and
                             'sheng-gpu-addon=1' in arguments and 'nx769j-gpu=11' in arguments),
            'The GPU GOP handoff requires sheng-fb-gpu=1 and fb-gpu=1 with the checked GPU addon')
    buttons = [node['props'] for node in root['children'] if node['name'] == 'buttons']
    require(len(buttons) == 1 and buttons[0].get('compatible') == b'buttons\0' and
            buttons[0].get('device_type') == b'buttons\0' and
            buttons[0].get('button-names') == b'hold\0voldown\0volup\0' and
            buttons[0].get('home-button-type') == struct.pack('<I', 2),
            'Expected one D94AP buttons node with three side keys and gesture navigation')
    preview = [a for a in arguments if a.partition('=')[0] == 'nx769j-fb']
    require(not preview or preview == ['nx769j-fb=1'] and 'nx769j-cdc-early=1' in arguments and
            'nx769j-cdc-wd=1' in arguments, 'GOP preview requires one explicit flag and a supervised CDC boot')
    chosen = [node['props'] for node in root['children'] if node['name'] == 'chosen']
    buses = [node for node in root['children'] if node['name'] == 'arm-io']
    require(len(chosen) == len(buses) == 1 and chosen[0].get('display-scale') == struct.pack('<I', 3) and
            chosen[0].get('display-rotation') == bytes(4), 'Expected a single portrait scale-3 display')
    displays = [n for n in buses[0]['children'] if n['name'] == 'disp0' or
                n['props'].get('device_type') == b'display-subsystem\0']
    require(len(displays) == 1 and displays[0]['name'] == 'disp0' and
            displays[0]['props'].get('compatible') == b'nx769j,display\0' and
            displays[0]['props'].get('device_type') == b'display-subsystem\0', 'Unexpected GOP provider')
    fixture = json.loads((ROOT / 'scripts/legacy-display-24A446-d94ap.json').read_bytes())
    require(record.get('collection_slide') == fixture['collection_slide'] == '0x0' and
            record['inputs']['kernelcache_sha256'] == fixture['kernelcache_sha256'], 'D94AP display ABI mismatch')
    branches = record.get('native_original_branches', [])
    for name, target in fixture['bindings'].items():
        if name in ('__ZN25IOMobileFramebufferLegacy10gMetaClassE', '__ZTV25IOMobileFramebufferLegacy'):
            continue  # Absolute data symbols, not executable adapters.
        owner = 'IOSurface' if name.startswith('_native_legacy_surface_') else 'IOMobileGraphicsFamily'
        require([(b['target'], b['owner']) for b in branches if b['symbol'] == name] ==
                [(target, 'com.apple.iokit.' + owner)], 'Missing or misdirected GOP binding ' + name)

    # Never resolve a side-key call through the 20F66 implementation or a stub.
    hid = json.loads((ROOT / 'scripts/hid-device-24A446-d94ap.json').read_bytes())
    require(hid['kernelcache_sha256'] == fixture['kernelcache_sha256'] and hid['collection_slide'] == '0x0' and
            hid['instance_size'] == '0xd0' and len(hid['slots']) == 207, 'D94AP IOHIDDevice ABI mismatch')
    expected = {s: va for s, va in hid['bindings'].items()
                if s not in ('__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice')}
    actual = [b for b in branches if b['owner'] == 'com.apple.iokit.IOHIDFamily' or '11IOHIDDevice' in b['symbol']]
    require(len(actual) == len(expected) == 52 and all(b['owner'] == 'com.apple.iokit.IOHIDFamily' for b in actual) and
            {b['symbol']: b['target'] for b in actual} == expected, 'Unexpected D94AP HID binding')


def check_large_firmware(entry, driver):
    require(FAT_TAG in entry and FAT_TAG in driver, 'Rebuild both the normal entry and firmware for 128 MiB')


OBSERVER_SMP = ('cpumask=0xfd', 'smp=1', 'armcpu-spi-ipi=1', 'armcpu-self-ipi=1')


def check_observer_cpus(root):
    """XNU consumes one cpumask bit per ADT child, including disabled nodes."""
    cpus = [n for n in root['children'] if n['name'] == 'cpus']
    psci = [n for n in root['children'] if n['name'] == 'psci']
    require(len(cpus) == len(psci) == 1 and len(cpus[0]['children']) == 8 and
            psci[0]['props'].get('method') == b'smc\0', 'Expected eight ordered CPUs and PSCI SMC')
    for i, node in enumerate(cpus[0]['children']):
        props = node['props']
        require(node['name'] == f'cpu{i}' and props.get('device_type') == b'cpu\0' and
                props.get('reg') == struct.pack('<I', i << 8) and
                props.get('state') == (b'waiting\0' if i else b'running\0'),
                f'Unexpected CPU at ADT index {i}. Reserve MPIDR 0x100 for CDC')


def check_bcl_handoff(blob):
    nodes = dict(fdt.walk(blob))
    bus = '/soc/qcom,spmi@c42d000'
    for name, sid in (('qcom,pm8550@1', 1), ('qcom,pm8550b@7', 7)):
        parent = bus + '/' + name
        child = parent + '/bcl@4700'
        require(all(path in nodes and nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0')
                    for path in (bus, parent, child)) and
                nodes[parent].get('reg') == struct.pack('>II', sid, 0) and
                nodes[child].get('compatible') == b'qcom,bcl-v5\0' and
                nodes[child].get('reg') == struct.pack('>II', 0x4700, 0x100),
                f'Unexpected NX769J BCL binding at SID{sid}')
        # The stock signed current conversion assumes the default range.
        # The QG selector is global to both banks in bcl_pmic5.ko.
        for prop in ('qcom,ibat-use-qg-adc-5a', 'qcom,ibat-ccm-hw-support', 'nvmem-cell-names'):
            require(prop not in nodes[child], f'Unexpected BCL current scale at SID{sid} from {prop}')


def check_gpu_handoff(blob):
    nodes = dict(fdt.walk(blob))
    def expect(name, *cells):
        require(nodes.get('/soc/' + name, {}).get('reg') == struct.pack('>' + 'I' * len(cells), *cells),
                'Unexpected NX769J GPU resource ' + name)
    expect('clock-controller@100000', 0x100000, 0x1f4200)
    expect('clock-controller@3d90000', 0x3d90000, 0x9800)
    expect('kgsl-smmu@3da0000', 0x3da0000, 0x40000)
    # The unit address is not the beginning of the stock GMU register window.
    expect('qcom,gmu@3d69000', 0x3d68000, 0x37000, 0xb280000, 0x10000, 0x3d40000, 0x10000)
    smmu = nodes['/soc/kgsl-smmu@3da0000']
    gmu = nodes['/soc/qcom,gmu@3d69000']
    handle = smmu.get('phandle', b'')
    require(len(handle) == 4 and handle not in (bytes(4), b'\xff' * 4) and
            smmu.get('#iommu-cells') == struct.pack('>I', 2) and
            smmu.get('qcom,actlr') == struct.pack('>III', 0, 0x3ff, 0x32b) and
            smmu.get('qcom,use-3-lvl-tables') == smmu.get('dma-coherent') == b'' and
            gmu.get('compatible') == b'qcom,gen7-gmu\0' and
            gmu.get('qcom,gmu-freq-table') == struct.pack('>4I', 260000000, 64, 625000000, 128),
            'Unexpected NX769J GMU or SMMU binding')
    for path, sid in [('qcom,gmu@3d69000', 5), ('qcom,kgsl-iommu@3da0000/gfx3d_user', 0),
                      ('qcom,kgsl-iommu@3da0000/gfx3d_lpac', 1), ('qcom,kgsl-iommu@3da0000/gfx3d_secure', 2)]:
        consumer = nodes.get('/soc/' + path, {})
        require(consumer.get('iommus') == handle + struct.pack('>II', sid, 0) and
                all(n.get('status', b'okay\0') in (b'okay\0', b'ok\0') for n in (smmu, consumer)),
                'Unexpected NX769J GPU stream ' + path)
    require(nodes.get('/soc/qcom,kgsl-3d0@3d00000', {}).get('qcom,chipid') == struct.pack('>I', 0x43051401),
            'Unexpected NX769J KGSL chip ID')


def check_desktop_services(kernel, arguments):
    def values(name):
        return [a for a in arguments if a.partition('=')[0] == name]
    if values('nx-data'):
        require(values('nx-data') == ['nx-data=1'] and values('native-ufs-root') == ['native-ufs-root=1']
                and values('data-persist') == ['data-persist=0']
                and values('sheng-data-persist') == ['sheng-data-persist=0']
                and b'NX769J OwnerData UFS first=120856320 blocks=1048576 fua=1' in kernel
                and b'NX769J UFS Data started bytes=' in kernel
                and b'NX769J OwnerData first durable write' in kernel,
                'Direct Data requires its dedicated window and disabled generic overlays')
    if values('nx769j-static'):
        require(values('nx769j-static') == ['nx769j-static=1'] and
                b'NX769J IOKit static drivers root_busy=' in kernel and b'NX769J media pass=' in kernel,
                'Static matching needs the paired registry and media observers')
    if values('nx769j-power-ro'):
        required = ('nx769j-power-ro', 'nx769j-kick', 'nx769j-epss', 'nx769j-keys',
                    'nx769j-cdc-early', 'nx769j-cdc-wd', 'nx769j-ufs-ro', 'native-ufs-root')
        require(all(values(name) == [name + '=1'] for name in required) and
                not any(values(name) for name in ('nx769j-qbg-ro', 'nx769j-scpq-ro')) and
                all(marker in kernel for marker in (b'nx769j-power-ro\0', b'NX769J QBG n=',
                                                    b'NX769J SCPQ routes', b'NX769J SCPQ n=',
                                                    b'NX769J SCPQ input n=', b'NX769J SCPQ usbin n=')),
                'Desktop power survey needs paired read-only charger and gauge observers')


def check_storage_addon(kernel, arguments, report):
    """Require the signed 24A446 cache, the matching kernel and the owner module together."""
    def values(name):
        return [arg for arg in arguments if arg.partition('=')[0] == name]

    addon = 'b869be4c51f96cc8810cc1feccea17d37196c30dd5d5fec7ae87c4a9a10c4823'
    trust = '1fa325d301a38e33bc07b67f64f701911ee803a99740a9ee1c52c6758cd7162b'
    has_addon = report.get('gpu_addon_sha256') == addon
    has_trust = report.get('trust_cache_sha256') == trust
    if not (values('nx-sa') or has_addon or has_trust):
        return
    require(values('nx-sa') == ['nx-sa=1'] and values('nx-data') == ['nx-data=1'] and
            values('sheng-gpu-addon') == ['sheng-gpu-addon=1'] and has_addon and has_trust and
            report.get('data_ramdisk_sha256') and
            all(marker in kernel for marker in (
                b'NX769J storage cache stage=', b'NX769J storage Data blocks=',
                b'/private/var/ngpu/nx769j-xpc-24A446\0',
                bytes.fromhex('ace2f9da4e309126d7c9ad31e4d55df97bb17c7f6d89ce63527994bf3f4dc1b0'),
                bytes.fromhex('76db6b585d970a412a866675f1b0815836137e94111e96cf5ac4cfb7b0ef38dc'))),
            'SpaceAttribution requires the paired D94AP kernel, signed addon, trust cache and direct Data')


def mpss_record_tag(kernel, loader):
    # A v1 loader pins just the two MDT slots. Pair it only with old kernels.
    marker = 'NX769J MPSS record vacant bytes=32'.encode('utf-16le')
    version = marker + ' scratch=20480'.encode('utf-16le')
    tag = b'NX9MPSS2' if version in loader else b'NX9MPSS1' if marker in loader else None
    require(loader.count(marker) <= 1 and
            all(kernel.count(t) == int(t == tag) for t in (b'NX9MPSS1', b'NX9MPSS2')),
            'Pair the MPSS record and loader revision')
    return tag


def check_early_console(kernel, loader, arguments, root=None):
    """Check the same file-backed mapping DarwinBoot will search after loading."""
    check_desktop_services(kernel, arguments)
    kick = [a for a in arguments if a.partition('=')[0] == 'nx769j-kick']
    if kick:
        require(kick == ['nx769j-kick=1'] and 'nx769j-cdc-early=1' in arguments
                and 'nx769j-epss=1' in arguments and 'nx769j-fb=1' in arguments
                and b'NX769J WD owner=XNU' in loader and b'nx769j-kick=1\0' in loader
                and b'NX769J WD kernel beat=' in kernel and b'limit_dC=850' in kernel,
                'Kernel watchdog requires its paired observer and the D94AP thermal sampler')
    probe = [a for a in arguments if a.partition('=')[0] == 'nx769j-opp-ro']
    control = [a for a in arguments if a.partition('=')[0] == 'nx769j-epss']
    survey = [a for a in arguments if a.partition('=')[0] == 'nx769j-adsp-ro']
    gpu = [a for a in arguments if a.partition('=')[0] in ('nx769j-gpu-ro', 'nx769j-gpu-cx')]
    modem = [a for a in arguments if a.partition('=')[0] == 'nx769j-modem-ro']
    bcl = [a for a in arguments if a.partition('=')[0] == 'nx769j-bcl']
    plan = [a for a in arguments if a.partition('=')[0] == 'nx769j-gmu-plan']
    qbg = [a for a in arguments if a.partition('=')[0] == 'nx769j-qbg-ro']
    scpq = [a for a in arguments if a.partition('=')[0] == 'nx769j-scpq-ro']
    fan = [a for a in arguments if a.partition('=')[0] == 'nx769j-fan-ro']
    wifi = [a for a in arguments if a.partition('=')[0] in ('nx769j-wifi-ro', 'wifi')]
    if any(a.partition('=')[0] == 'nx769j-wifi-ro' for a in wifi):
        required = ('nx769j-root=1', 'nx769j-ufs-ro=1', 'native-ufs-root=1', 'nx769j-bcl=1', 'nx769j-cdc-wd=1',
                    'nx769j-cdc-early=1', 'data-persist=0', 'sheng-data-persist=0')
        require(wifi == ['nx769j-wifi-ro=1'] and
                all([a for a in arguments if a.partition('=')[0] == flag.partition('=')[0]] == [flag]
                    for flag in required) and
                all(marker in kernel for marker in (b'nx769j-wifi-ro\0', b'NX769J WIFI gcc status=')),
                'Wi-Fi GCC survey requires supervised RAM and no active Wi-Fi driver')
    bt = [a for a in arguments if a.partition('=')[0] in ('nx769j-bt-ro', 'bluetooth')]
    if any(a.partition('=')[0] == 'nx769j-bt-ro' for a in bt):
        require(bt == ['nx769j-bt-ro=1'] and wifi == ['nx769j-wifi-ro=1'] and
                # The verified SourceStorage runtime replaced the old passive
                # Nx769jUfsProbe path, so the WCN/IO SMMU scan markers no longer
                # exist. Require the remaining radio-bound inventory markers.
                all(marker in kernel for marker in (b'nx769j-bt-ro\0', b'NX769J BT gcc status=', b'NX769J WCN rails valid=',
                                                   b'NX769J WCN pins status=')),
                'Bluetooth inventory requires the supervised Wi-Fi survey and no active Bluetooth driver')
    require(not any(a.partition('=')[0] in ('usb', 'usb-host', 'usb-back') for a in arguments),
            'The early CDC observer owns USB. Do not start another controller or switch roles')
    if fan:
        require(fan == ['nx769j-fan-ro=1'] and qbg == ['nx769j-qbg-ro=1'] and
                all(marker in kernel for marker in (b'nx769j-fan-ro\0', b'NX769J FAN lpg', b'NX769J FAN unavailable')),
                'Fan LPG needs the supervised read-only SPMI observer')
    if scpq:
        require(scpq == ['nx769j-scpq-ro=1'] and qbg == ['nx769j-qbg-ro=1'] and
                all(marker in kernel for marker in (b'nx769j-scpq-ro\0', b'NX769J SCPQ routes',
                                                     b'NX769J SCPQ n=', b'path=%s state=%s check=',
                                                     b'sts4=%d wcfg=', b'ibat2=%04x present2=')),
                'SCPQ needs the read-only charger observer and the paired QBG reader')
    if qbg:
        require(qbg == ['nx769j-qbg-ro=1'] and bcl == ['nx769j-bcl=1'] and
                all(marker in kernel for marker in (b'NX769J QBG n=', b'NX769J QBG unavailable',
                                                     b'nx769j-qbg-ro\0', b'ibat_raw=')),
                'QBG needs the supervised BCL image and its read-only PM8550B observer')
    # Staging in CX mode also requests the read-only SMMU inventory. Older
    # CX-only images have no BCL guard and cannot enter this combination.
    cx_inventory = gpu == ['nx769j-gpu-cx=1'] and plan == ['nx769j-gmu-plan=1']
    if plan:
        require(plan == ['nx769j-gmu-plan=1'] and bcl == ['nx769j-bcl=1'] and
                (cx_inventory or gpu == ['nx769j-gpu-ro=1']) and
                b'NX769J GPU GMU plan=' in kernel and b'nx769j-gmu-plan\0' in kernel,
                'GMU staging requires the pinned RAM kernel, BCL and a single GPU mode')
        if cx_inventory:
            require(all(marker in kernel for marker in (b'NX769J GPU GMU tcm=', b'NX769J GPU SMMU scan=', b'NX769J GPU SMMU controls first=',
                                                        b'NX769J GPU CX deferred', b'NX769J GPU GMU clean=',
                                                        b'NX769J GPU GMU released', b'NX769J GPU PERF plan=',
                                                        b'NX769J GPU DCVS plan=', b'NX769J GPU BW plan=1', b'NX769J GPU HFI plan=1', b'NX769J GPU ACD plan=1',
                                                        b'NX769J GPU CTRL plan=1',
                                                        b'NX769J GPU GMU tables=')),
                    'GMU inventory requires the monitored CX worker and private translation tables')
    if bcl:
        require(bcl == ['nx769j-bcl=1'] and control == ['nx769j-epss=1'] and
                (gpu == ['nx769j-gpu-ro=1'] or cx_inventory) and
                [a for a in arguments if a.partition('=')[0] == 'nx769j-keys'] == ['nx769j-keys=1'] and
                all(marker in kernel for marker in (b'NX769J BCL routes sid1=', b'NX769J BCL trip sid=',
                                                     b'NX769J BCL sid=', b'NX769J BCL low sid=7',
                                                     b'NX769J BAT boot rc=', b'nx769j-bcl\0')),
                'BCL requires the supervised governor, SPMI keys and a guarded GPU mode')
    split = [a for a in arguments if a.partition('=')[0] == 'nx769j-split-ro']
    stage = [a for a in arguments if a.partition('=')[0] == 'nx769j-adsp-stage']
    cold = [a for a in arguments if a.partition('=')[0] == 'nx769j-adsp-cold']
    aop = [a for a in arguments if a.partition('=')[0] == 'nx769j-aop-link']
    smp2p = [a for a in arguments if a.partition('=')[0] == 'nx769j-smp2p']
    proxy = [a for a in arguments if a.partition('=')[0] == 'nx769j-adsp-proxy']
    battery = [a for a in arguments if a.partition('=')[0] == 'nx769j-batt']
    # Older kernels only support the cold survey. A PIL-capable image must
    # carry both the proof destination and the live worker, never a saved grant.
    pil = b'NX769J BATT PIL ' in kernel or b'NX9CHRG1' in kernel
    if pil and battery:
        require(not proxy and 'nx769j-cdc-early=1' in arguments and
                all(marker in kernel for marker in (
                    b'NX769J BATT PIL launch valid=', b'NX769J BATT PIL bound gen=',
                    b'NX769J BATT PIL retired gen=', b'NX769J BATT adsp: sample=')),
                'Incomplete PIL battery service or conflicting cold proxy')
    if battery:
        require(battery == ['nx769j-batt=2'] and smp2p == ['nx769j-smp2p=1'] and
                aop == ['nx769j-aop-link=1'] and
                all(marker in kernel for marker in (b'nx769j-batt\0', b'NX769J BATT adsp start gen=',
                                                     b'NX769J BATT adsp reset reason=')),
                'Battery publication requires the authenticated PMIC GLINK owner and its result markers')
    if cold:
        require(cold == ['nx769j-adsp-cold=1'] and survey == ['nx769j-adsp-ro=1'] and
                stage == ['nx769j-adsp-stage=1'] and not proxy and
                all(marker in kernel for marker in (b'nx769j-adsp-cold\0', b'NX769J ADSP cold ready=',
                                                     b' ready=%u layout=%u pas=%u')),
                'ADSP cold preflight requires the supervised RAM image, stage pin and exclusive read-only mode')
    bcm = [a for a in arguments if a.partition('=')[0] == 'nx769j-bcm-ro']
    if bcm:
        require(bcm == ['nx769j-bcm-ro=1'] and proxy == ['nx769j-adsp-proxy=1'] and
                all(marker in kernel for marker in (b'nx769j-bcm-ro\0', b'NX769J ADSP bcm rc=', b'NX769J ADSP bcm id=')),
                'BCM readback requires the supervised ADSP proxy and both result markers')
    if proxy:
        require(proxy == ['nx769j-adsp-proxy=1'] and smp2p == ['nx769j-smp2p=1'] and
                bcl == ['nx769j-bcl=1'] and not any(a.partition('=')[0] == 'outside-unused-pil' for a in arguments) and
                all(marker in kernel for marker in (b'nx769j-adsp-proxy\0', b'NX769J ADSP grant valid=',
                                                     b'NX769J ADSP grant revoked=', b'NX769J ADSP grant accepted=',
                                                     b'NX769J ADSP votes rc=', b'NX769J ADSP support api=',
                                                     b'NX769J ADSP L14B rc=', b'NX769J ADSP rails inhibited=arc-unverified')) and
                b'NX769J ADSP load on=' not in kernel and b'NX769J ADSP rail-check before=' not in kernel,
                'ADSP proxy requires BCL, the AP endpoint and the supervised single memory window')
    if smp2p:
        require(smp2p == ['nx769j-smp2p=1'] and aop == ['nx769j-aop-link=1'] and
                all(marker in kernel for marker in (b'nx769j-smp2p\0', b'NX769J ADSP smp2p ',
                                                     b'NX769J ADSP master rc=', b'NX769J ADSP master blocked')),
                'SMP2P requires the AOP owner and the guarded AP endpoint')
    if aop:
        require(aop == ['nx769j-aop-link=1'] and stage == ['nx769j-adsp-stage=1'] and
                all(marker in kernel for marker in (b'nx769j-aop-link\0', b'NX769J ADSP qmp result=',
                                                     b'NX769J ADSP qmp blocked')),
                'AOP channel requires the verified ADSP stage and the bounded channel owner')
    if stage:
        require(stage == ['nx769j-adsp-stage=1'] and split in ([], ['nx769j-split-ro=1']) and
                all(marker in kernel for marker in (b'nx769j-adsp-stage\0', b'NX769J ADSP stage alloc=',
                                                     b'NX769J ADSP proxy ', b'NX769J ADSP aoss ')),
                'ADSP staging requires split verification and the read-only power survey')
    if split:
        require(split == ['nx769j-split-ro=1'] and modem == ['nx769j-modem-ro=1'] and
                all(marker in kernel for marker in (b'nx769j-split-ro\0', b'NX769J ADSP split status=',
                                                     b'NX769J ADSP plan status=', b'NX769J ADSP link n=')),
                'ADSP split audit requires the supervised read-only modem reader and split verifier')
    if modem:
        require(modem == ['nx769j-modem-ro=1'] and survey == ['nx769j-adsp-ro=1'] and
                [a for a in arguments if a.partition('=')[0] == 'nx769j-root'] == ['nx769j-root=1'] and
                [a for a in arguments if a.partition('=')[0] == 'native-ufs-root'] == ['native-ufs-root=1'] and
                all(marker in kernel for marker in (b'NX769J ADSP modem ok=', b'image/battmgr.jsn',
                                                     b'image/adsp_dtb.mdt', b'image/adsp.mdt')),
                'Modem survey requires supervised RAM, verified root and the read-only metadata reader')
    if gpu:
        cx = gpu == ['nx769j-gpu-cx=1']
        if cx:
            require(control == ['nx769j-epss=1'] and bcl == ['nx769j-bcl=1'] and
                    [a for a in arguments if a.partition('=')[0] == 'nx769j-root'] == ['nx769j-root=1'] and
                    [a for a in arguments if a.partition('=')[0] == 'native-ufs-root'] == ['native-ufs-root=1'] and
                    b'NX769J GPU CX status=' in kernel and b'nx769j-gpu-cx' in kernel,
                    'GPU CX requires BCL, the supervised governor, verified root and guarded CX driver')
        require((cx or gpu == ['nx769j-gpu-ro=1']) and survey == ['nx769j-adsp-ro=1'] and
                not any(a.partition('=')[0] in ('nx769j-gpu', 'gpu-addon') for a in arguments) and
                all(marker in kernel for marker in (b'NX769J GPU gates stage=', b'NX769J GPU ARC match=')),
                'GPU survey requires supervised RAM and exactly one clock mode')
    if survey:
        needed = (*OBSERVER_SMP, 'nx769j-cdc-early=1', 'nx769j-cdc-wd=1', 'nx769j-fb=1',
                  'nx769j-ufs-ro=1', 'sheng-data-persist=0', 'data-persist=0', 'offline-legacy-cpu-present=1')
        require(survey == ['nx769j-adsp-ro=1'] and all(
            [a for a in arguments if a.partition('=')[0] == flag.partition('=')[0]] == [flag] for flag in needed
        ) and all(marker in kernel for marker in (b'NX769J ADSP smem rc=', b'NX769J ADSP cmd-db ok=')),
                'ADSP survey requires the supervised RAM image and sparse readers')
    if control:
        required = (*OBSERVER_SMP, 'nx769j-cdc-early=1', 'nx769j-fb=1', 'offline-legacy-cpu-present=1',
                    'nx769j-cdc-wd=1', 'data-persist=0', 'sheng-data-persist=0', 'nx769j-ufs-ro=1')
        require(control == ['nx769j-epss=1'] and not probe and all(
            [a for a in arguments if a.partition('=')[0] == flag.partition('=')[0]] == [flag] for flag in required
        ) and not any(a.partition('=')[0] in ('nx769j-dvfs', 'sheng-cpufreq') for a in arguments),
                'Bounded EPSS requires the supervised RAM image and exclusive control')
        require(all(marker in kernel for marker in (b'NX769J DVFS n=', b'NX769J DVFS stop',
                                                    b'NX769J OPP n=', b'NX769J THERM n=')),
                'Missing bounded EPSS governor')
    if probe:
        require(probe == ['nx769j-opp-ro=1'] and all(a in arguments for a in
                (*OBSERVER_SMP, 'nx769j-cdc-early=1', 'nx769j-fb=1', 'offline-legacy-cpu-present=1')) and
                not any(a.partition('=')[0] in ('nx769j-dvfs', 'sheng-cpufreq') for a in arguments),
                'Read-only OPP diagnostics require supervised SMP without a governor')
        require(b'NX769J OPP n=' in kernel and b'NX769J THERM n=' in kernel, 'Missing read-only OPP probe')
    if 'nx769j-cdc-early=1' not in arguments:
        return
    keys = {a.partition('=')[0] for a in (*OBSERVER_SMP, 'cpus')}
    topology = sorted(a for a in arguments if a.partition('=')[0] in keys)
    if topology != ['cpus=1']:
        require(topology == sorted(OBSERVER_SMP) and root is not None, 'Early console owns CPU1')
        require(all(a.encode() + b'\0' in loader for a in OBSERVER_SMP), 'Rebuild DarwinBoot for observer SMP')
        check_observer_cpus(root)
    for arg in ('nx769j-cdc=1', 'nx769j-cdc-wd=1', 'nx769j-cdc-early=1'):
        key = arg.partition('=')[0]
        require([a for a in arguments if a.partition('=')[0] == key] == [arg],
                'Early console needs exactly one ' + arg)
    require(b'NX769J DARWINBOOT 24A446 ExitBootServices OK' in loader and b'NX769J-24A446' in loader,
            'Rebuild DarwinBoot with the 24A446 observer')
    kind, count, cmd_bytes = struct.unpack_from('<III', kernel, 12)
    pos, end = 32, 32 + cmd_bytes
    require(end <= len(kernel), 'Truncated kernel commands')
    mailbox = 0
    charger_slots = 0
    rail_slots = 0
    rail_loader = 'NX769J rail report vacant bytes=736'.encode('utf-16le') in loader
    require(rail_loader == (b'NX9RAIL1' in kernel), 'Pair the R33 rail report and loader')
    mpss_slots = 0
    mpss_loader = mpss_record_tag(kernel, loader)
    threaded = False
    code = seal = None
    for _ in range(count):
        require(pos + 8 <= end, 'Missing kernel command')
        cmd, length = struct.unpack_from('<II', kernel, pos)
        require(8 <= length <= end - pos and length % 8 == 0, 'Bad kernel command size')
        if kind == 2:
            require(cmd != 0x80000034, 'Standalone XNU has chained fixups. Use nx769j_ios27_native_defconfig')
        if cmd == 0x19:  # LC_SEGMENT_64
            require(length >= 72, 'Short kernel segment')
            va, mem, start, size, _, prot, sections = struct.unpack_from('<4Q3I', kernel, pos + 24)
            require(size <= mem and start + size <= len(kernel) and sections * 80 <= length - 72,
                    'Bad kernel segment bounds')
            if prot == 3:
                if mpss_loader:
                    slot = kernel.find(mpss_loader, start, start + size)
                    while slot >= 0:
                        if (va + slot - start) % 64 == 0:
                            require(slot + 32 <= start + size and not any(kernel[slot + 8:slot + 32]),
                                    'Truncated or nonzero MPSS record')
                            mpss_slots += 1
                        slot = kernel.find(mpss_loader, slot + 8, start + size)
                if rail_loader:
                    slot = kernel.find(b'NX9RAIL1', start, start + size)
                    while slot >= 0:
                        if (va + slot - start) % 64 == 0:
                            require(slot + 736 <= start + size and not any(kernel[slot + 8:slot + 736]),
                                    'Truncated or nonzero rail report')
                            rail_slots += 1
                        slot = kernel.find(b'NX9RAIL1', slot + 8, start + size)
                if pil and battery:
                    slot = kernel.find(b'NX9CHRG1', start, start + size)
                    while slot >= 0:
                        if (va + slot - start) % 64 == 0:
                            require(slot + 392 <= start + size and not any(kernel[slot + 8:slot + 392]),
                                    'Truncated or nonzero PIL battery mailbox')
                            charger_slots += 1
                        slot = kernel.find(b'NX9CHRG1', slot + 8, start + size)
                at = kernel.find(b'NX27LOG1', start, start + size)
                while at >= 0:
                    if (va + at - start) % 64 == 0 and at + 0x10100 <= start + size:
                        require(not any(kernel[at + 8:at + 0x10100]), 'Nonzero early console state')
                        mailbox += 1
                    at = kernel.find(b'NX27LOG1', at + 8, start + size)
            segment = kernel[pos + 8:pos + 24].rstrip(b'\0')
            if kind == 2 and segment in (b'__TEXT', b'__TEXT_EXEC'):
                for slot in range(pos + 72, pos + 72 + sections * 80, 80):
                    name = kernel[slot:slot + 16].rstrip(b'\0')
                    if name not in (b'__text', b'__fips_hmacs', b'__thread_starts'):
                        continue
                    address, nbytes, offset = struct.unpack_from('<QQI', kernel, slot + 32)
                    require(start <= offset and offset + nbytes <= start + size and
                            address == va + offset - start and kernel[slot + 16:slot + 32].rstrip(b'\0') == segment,
                            'Bad standalone section bounds')
                    if name == b'__thread_starts' and segment == b'__TEXT':
                        threaded = nbytes >= 8 and nbytes % 4 == 0
                    if name == b'__text':
                        require(code is None and nbytes, 'Expected one standalone code section')
                        code = memoryview(kernel)[offset:offset + nbytes]
                    if name == b'__fips_hmacs':
                        require(seal is None and nbytes == 32, 'Expected one standalone POST digest')
                        seal = kernel[offset:offset + nbytes]
        pos += length
    require(pos == end and mailbox == 1, 'Expected one aligned, writable early console mailbox')
    if rail_loader:
        require(pil and battery and rail_slots == 1, 'Expected one vacant rail report with PIL')
    if mpss_loader:
        require(pil and battery and mpss_slots == 1, 'Expected one vacant MPSS record with PIL')
    if pil and battery:
        require(charger_slots == 1, 'Expected one aligned, writable PIL battery mailbox')
    if kind == 2:
        require(threaded, 'Missing standalone __thread_starts. Use nx769j_ios27_native_defconfig')
        # Mirror seal-source-crypto-kernel.py without modifying the payload.
        require(code is not None and seal == hmac.digest(b'\0', code, 'sha256'),
                'Standalone POST digest mismatch. Use the final .unstripped kernel')


def check_ram_data(blob, kernel, arguments):
    """Validate the seed used for RAM boot or identification of direct Data."""
    for arg in ('data-persist=0', 'sheng-data-persist=0'):
        require([a for a in arguments if a.partition('=')[0] == arg.partition('=')[0]] == [arg],
                'RAM Data requires exactly one ' + arg)
    require(len(blob) >= 32, 'Short DBRDISK1 header')
    magic, version, page, logical, count = struct.unpack_from('<8sIIQQ', blob)
    if 'nx-data=1' in arguments:
        require(logical == 4 << 30 and hashlib.sha256(blob).hexdigest() ==
                '630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9',
                'Unexpected APFS Data role or seed for the NX769J direct window')
    require((magic, version, page) == (b'DBRDISK1', 1, 4096) and 0 < logical <= 4 << 30 and
            logical % page == 0 and 0 < count <= 65536 and 32 + count * 16 <= len(blob),
            'Expected a packed Data volume up to 4 GiB')
    if logical > 2 << 30:
        require(logical == 4 << 30 and b'NX769J RAM Data max_gib=4' in kernel,
                '4 GiB Data requires matching sparse RamBlock support')
    cursor = 32 + count * 16
    end = 0
    identities = set()
    for i in range(count):
        offset, length = struct.unpack_from('<QQ', blob, 32 + i * 16)
        require(length and (offset | length) % page == 0 and end <= offset <= logical - length and
                length <= len(blob) - cursor, 'Bad Data extent')
        if not i:
            require(offset == 0 and struct.unpack_from('<4sIQ', blob, cursor + 32) ==
                    (b'NXSB', page, logical // page), 'Data APFS geometry mismatch')
        for pos in range(cursor, cursor + length, page):
            if blob[pos+32:pos+36] == b'APSB' and struct.unpack_from('<I', blob, pos + 24)[0] == 13:
                identities.add(uuid.UUID(bytes=blob[pos+240:pos+256]))
        cursor += length
        end = offset + length
    require(cursor == len(blob) and len(identities) == 1, 'Expected one APFS Data volume and no trailing bytes')
    volume = identities.pop()
    require(volume.int and str(volume).upper().encode() + b'\0' in kernel, 'Data UUID absent from the kernel')
    label = 'UFS identity seed' if 'nx-data=1' in arguments else 'RAM Data'
    print(f'{label}: {logical} bytes, {len(blob)} packed, UUID {str(volume).upper()}')


def check_recovery_protocols(menu, driver):
    # Check the interfaces in both PE images. DEBUG strings may be stripped.
    for name, guid in (
            ('Android', '920a6781-a7ce-46d3-bddb-21beff58fd8f'),
            ('recovery request', 'e335b60a-719d-4f31-9018-78bfe371cc2c'),
            ('recovery ramdisk', '6aab42ac-6a28-438b-9b62-61bc4a58e81e')):
        token = uuid.UUID(guid).bytes_le
        require(token in menu and token in driver, f'Missing paired {name} protocol')
    require(b'action: nx769j-twrp recovery request verified' in menu and
            b'action: boot-recovery: ramdisk ' in menu and
            b'action: boot-recovery: request ' in menu and
            b'NX769J: booting TWRP from ABL recovery ramdisk' not in menu,
            'The 24A446 menu needs user-selected TWRP recovery')


def power_menu(first, timeout, *, edl_test=False, recovery=True):
    """Build the final FAT menu. Keep the verified kernel arguments unchanged."""
    default = 'edl' if edl_test else 'xnu'
    return (f'version = 1\n[boot]\ndefault = "{default}"\ntimeout = {timeout}\nfallback_timeout = {timeout}\n'
            '[ui]\ntheme = "oc-like"\n[kits]\nautoload = false\n[[entry]]\n' +
            ''.join(f'{key} = {json.dumps(value)}\n' for key, value in first.items()) +
            '[[entry]]\nid = "android"\ntitle = "Android"\ntype = "action"\naction = "boot-android"\n'
            + ('[[entry]]\nid = "twrp"\ntitle = "TWRP (Recovery)"\ntype = "action"\naction = "boot-recovery"\n'
               if recovery else '') +
            '[[entry]]\nid = "edl"\ntitle = "EDL (9008)"\ntype = "action"\naction = "edl"\n')


def large_fat(args, dest, loader):
    """Install the dual-boot menu and the RAM-only startup identity on a copy."""
    board = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf-8'))
    spec = board['payload']
    check_memory_window(spec)
    profile = tomllib.loads((ROOT / 'os-profiles' / PROFILE / 'profile.toml').read_text(encoding='utf-8'))
    report = json.loads(args.payload_report.read_bytes())
    require(board['board']['os_profile'] == PROFILE and spec['size_mib'] << 20 == LARGE_SIZE and
            report['payload_bytes'] == args.fat.stat().st_size == LARGE_SIZE, 'Unexpected 24A446 payload size')
    shutil.copyfile(args.fat, dest)
    with dest.open('rb') as fp:
        require(hashlib.file_digest(fp, 'sha256').hexdigest() == report['payload_sha256'], 'Payload hash mismatch')
        fp.seek(0)
        check_geometry(fp.read(512), LARGE_SIZE)
    require(report['trust_cache_sha256'] in profile['payload']['trust_cache_sha256'], 'Wrong D94AP trust cache')
    has_data = report['data_ramdisk_sha256'] is not None
    require(has_data == (args.data_seed is not None), 'Pass the same --data-seed as the 24A446 payload')
    require(report['kernel_args'] == ' '.join(spec['kernel_args']) and
            report['kernel_sha256'] == report['payload_kernel_sha256'] and report['panic_screen'] is False,
            'Expected the board diagnostic arguments and kernel')
    menu = '/EFI/UniXNU/unixnu.toml'
    prefix = '/EFI/UniXNU/Payloads/kernel.macho'
    pins = {prefix: report['payload_kernel_sha256'], prefix + '.adt': report['adt_sha256'],
            prefix + '.trustcache': report['trust_cache_sha256']}
    seed_path = '/EFI/UniXNU/Payloads/scratch-data.img'
    if has_data:
        require(spec['adt'].get('packed_data_ramdisk') and 0 < args.data_seed.stat().st_size < LARGE_SIZE,
                'Expected a packed RAM Data seed')
        pins[seed_path] = report['data_ramdisk_sha256']
        with args.data_seed.open('rb') as fp:
            require(hashlib.file_digest(fp, 'sha256').hexdigest() == pins[seed_path], 'Wrong Data seed digest')
    if report['gpu_addon_sha256']:
        pins[prefix + '.gpuaddon'] = report['gpu_addon_sha256']
    with PyFatFS(str(dest)) as volume:
        require(set(volume.walk.files()) == {menu, *pins}, 'Unexpected files on the diagnostic volume')
        kernel = volume.readbytes(prefix)
        record = json.loads(args.kernel_report.read_bytes())
        check_kernel(kernel, record, profile)
        check_storage_addon(kernel, spec['kernel_args'], report)
        adt_path = prefix + '.adt'
        blob = volume.readbytes(adt_path)
        require(hashlib.sha256(blob).hexdigest() == pins[adt_path], 'Unexpected source ADT digest')
        updated = blob
        if has_data:
            require('nx-data=1' in spec['kernel_args'], 'Scratch Data marker requires nx-data=1')
            updated = scratch_data_adt(updated)
        if has_data and 'owner-staged-apps=1' in spec['kernel_args']:
            updated = startup_adt(updated, profile, spec, has_addon=bool(report['gpu_addon_sha256']))
        if updated != blob:
            volume.remove(adt_path)
            volume.writebytes(adt_path, updated)
            pins[adt_path] = hashlib.sha256(updated).hexdigest()
            print('RAM Data ADT sha256', pins[adt_path])
            blob = updated
        root = check_adt(blob, profile, spec, bool(report['gpu_addon_sha256']), has_data)
        defaults = next(n['props'] for n in root['children'] if n['name'] == 'defaults')
        mpss = board['os_overrides'][PROFILE]['adt']['defaults']['u32'].get('nx769j-mpss-stage')
        if mpss is not None or 'nx769j-mpss-stage' in defaults:
            import nx769j_connectivity
            nx769j_connectivity.check_modem(nx769j_stock_fdt.tree(args.abl_fdt.read_bytes()))
            require(mpss == 1 and defaults.get('nx769j-mpss-stage') == struct.pack('<I', 1) and
                    all(tag in kernel for tag in (b'nx769j-mpss-stage\0', b'NX769J MPSS stage status=',
                        b'NX769J MPSS launch owner=', b'NX769J MPSS link rc=', b'image/modem.mdt\0',
                        b'NX769J MPSS plan ok=')) and mpss_record_tag(kernel, loader) and
                    has_data and {'nx-data=1', 'nx769j-ufs-ro=1', 'native-ufs-root=1'} <= set(spec['kernel_args']),
                    'Expected paired 24A446 MPSS reader and Data profile')
        require(b'NX769J RAM base=' in kernel and b'NX769J loader usable=' in loader,
                'Rebuild XNU and DarwinBoot for the supervised split window')
        check_early_console(kernel, loader, spec['kernel_args'], root)
        if 'nx769j-bcl=1' in spec['kernel_args']:
            check_bcl_handoff(args.abl_fdt.read_bytes())
        if 'nx769j-wifi-ro=1' in spec['kernel_args']:
            require(has_data, 'Wi-Fi GCC survey needs a RAM Data seed')
            check = nx769j_wifi.check_radio if 'nx769j-bt-ro=1' in spec['kernel_args'] else nx769j_wifi.check_handoff
            check(nx769j_stock_fdt.tree(args.abl_fdt.read_bytes()))
        if 'nx769j-fan-ro=1' in spec['kernel_args']:
            nx769j_stock_fdt.fan_route(nx769j_stock_fdt.tree(args.abl_fdt.read_bytes()))
        if 'nx769j-adsp-ro=1' in spec['kernel_args']:
            require(has_data, 'ADSP survey needs a RAM Data seed')
            nx769j_adsp.check_handoff(args.abl_fdt.read_bytes())
            if {'nx769j-gpu-ro=1', 'nx769j-gpu-cx=1'}.intersection(spec['kernel_args']):
                check_gpu_handoff(args.abl_fdt.read_bytes())
        data_start = (b'NX769J UFS Data started bytes=' if 'nx-data=1' in spec['kernel_args']
                      else b'NX769J RAM Data started bytes=')
        require(has_data == (data_start in kernel), 'Data and kernel mode differ')
        if has_data:
            check_ram_data(volume.readbytes(seed_path), kernel, spec['kernel_args'])
            require(b'NX769J RAM events status=' in kernel, 'Missing D94AP RAM notification provider')
            check_gop_display(root, record, spec['kernel_args'])
        if 'native-ufs-root=1' in spec['kernel_args']:
            check_ufs_handoff(root)
        # Replace the generic reset and shutdown actions on the packaged copy.
        config = tomllib.loads(volume.readtext(menu))
        first = config['entry'][0]
        expected = dict(id='xnu', title=spec['title'], type='xnu', path='Payloads/kernel.macho')
        if has_data:
            expected['initrd'] = 'Payloads/scratch-data.img'
        expected['args'] = report['kernel_args']
        require(first == expected, 'Unexpected XNU entry')
        menu_bytes = power_menu(expected, spec['timeout'], edl_test=args.edl_menu_test,
                                recovery=True).encode()
        # pyfatfs truncates multi-cluster files by freeing the tail without
        # terminating the first cluster. Recreate the menu on this copy.
        volume.remove(menu)
        volume.writebytes(menu, menu_bytes)
        import nx769j_wifi_payload as wifi
        wireless = getattr(args, 'wifi_firmware', None)
        require((wifi.MARKER in loader) == bool(wireless), 'Pair the sparse loader and --wifi-firmware')
        if wireless:
            addon = prefix + '.gpuaddon'
            require(getattr(args, 'adsp_providers', None) and pins.get(addon) == wifi.BASE and
                    b'NX769J WIFI worker ' in kernel and hashlib.sha256(kernel).hexdigest() == pins[prefix] and
                    bytes.fromhex(pins[prefix]) in loader, 'Wrong Wi-Fi kernel, loader or base addon')
            posters = getattr(args, 'metal_posters', False)
            enlarged = wifi.with_firmware(volume.readbytes(addon), wireless, posters=posters)
            sparse = wifi.pack(kernel)
            for path, content in ((prefix, sparse), (addon, enlarged)):
                volume.remove(path)
                volume.writebytes(path, content)
                pins[path] = hashlib.sha256(content).hexdigest()
            print('WCN7850 sparse kernel', len(sparse), pins[prefix], 'addon', len(enlarged), pins[addon])
        if getattr(args, 'adsp_ram', None) is not None:
            require('nx769j-batt=2' in spec['kernel_args'] and b'NX9CHRG1' in kernel and
                    'NX769J ADSP RAM verified'.encode('utf-16le') in loader and
                    bytes.fromhex(adsp_ram.PACKED_SHA) in loader and bytes.fromhex(adsp_ram.RAW_SHA) in loader,
                    'ADSP volume needs the paired RAM loader and battery kernel')
            archive = args.adsp_ram.read_bytes()
            adsp_ram.verify(archive)
            volume.writebytes(adsp_ram.DEST, archive)
            pins[adsp_ram.DEST] = adsp_ram.PACKED_SHA
            if getattr(args, 'adsp_providers', None) is not None:
                require(b'NX769J BATT PIL launch valid=' in kernel and
                        'nx769j-adsp-stage=1' in spec['kernel_args'] and
                        not any(a.partition('=')[0] in ('nx769j-adsp-proxy', 'outside-unused-pil')
                                for a in spec['kernel_args']), 'Conflicting ADSP launch')
                volume.writebytes(adsp_ram.PROVIDERS, args.adsp_providers.read_bytes())
                pins[adsp_ram.PROVIDERS] = adsp_ram.PROVIDER_SHA
    with PyFatFS(str(dest), read_only=True) as volume:
        require(volume.readbytes(menu) == menu_bytes, 'FAT menu readback failed')
        for name, digest in pins.items():
            require(hashlib.sha256(volume.readbytes(name)).hexdigest() == digest, 'FAT readback failed for ' + name)
        if wireless:
            require(wifi.expand(volume.readbytes(prefix)) == kernel, 'Sparse kernel readback failed')
            wifi.verify_addon(volume.readbytes(addon), posters=posters)
        fs = volume.fs
        clusters = (LARGE_SIZE // 512 - fs.first_data_sector) // fs.bpb_header['BPB_SecPerClus']
        free = fs.fat[2:2+clusters].count(0) * fs.bytes_per_cluster
        print(f'FAT{fs.fat_type} free after allocation: {free} bytes')
    return dest.read_bytes()


def verify_layout(abl, phys, high_memory=False, fat_size=LEGACY_SIZE):
    require(fat_size in (LEGACY_SIZE, LARGE_SIZE), 'Unsupported normal boot FAT capacity')
    require(40 <= len(abl) <= 2 << 20 and len(abl) == int.from_bytes(abl[4:8], 'big') and
            int.from_bytes(abl[:4], 'big') == fdt.DTB_MAGIC, 'Invalid ABL FDT header')
    nodes = dict(fdt.walk(abl))
    props = nodes['/chosen']
    start, end = [int.from_bytes(props['linux,initrd-' + key], 'big') for key in ('start', 'end')]
    bundle_end = BASE + GZIP_LOAD_OFFSET + FAT + fat_size
    require(bundle_end <= phys and phys % 8 == start % 8 == 0 and phys + len(abl) <= start < end <= LIMIT,
            'Bundle exceeds the observed ABL load bounds')

    def check_reservation(addr, length, source):
        if not length:
            return
        require(addr >= bundle_end or addr + length <= FD_ADDRESS, 'ABL reservation overlaps boot bundle: ' + source)
        if high_memory:
            require(not any(addr < base + size and addr + length > base for _, base, size in HIGH_RAM),
                    'High_RAM overlaps ' + source)

    for name in ('/', '/reserved-memory'):
        require(nodes[name]['#address-cells'] == nodes[name]['#size-cells'] == b'\0\0\0\2', 'Expected 64-bit FDT cells')
    require(nodes['/reserved-memory'].get('ranges') == b'', 'Expected identity-mapped ABL reservations')
    banks = list(struct.iter_unpack('>QQ', nodes['/memory']['reg']))
    require(any(base <= FD_ADDRESS and base + size >= LIMIT for base, size in banks),
            'Boot window is outside the installed ABL memory map')
    if high_memory:
        for name, high_base, high_size in HIGH_RAM:
            require(any(base <= high_base and base + size >= high_base + high_size for base, size in banks),
                    name + ' is outside the installed ABL memory map')
    for path, props in nodes.items():
        if path.startswith('/reserved-memory/') and 'reg' in props:
            for addr, length in struct.iter_unpack('>QQ', props['reg']):
                check_reservation(addr, length, path)
    # Check the FDT header's reservation map as well as /reserved-memory nodes.
    rsv = struct.unpack_from('>I', abl, 16)[0]
    require(rsv >= 40 and rsv % 8 == 0, 'Invalid FDT reservation table')
    while rsv + 16 <= len(abl):
        addr, length = struct.unpack_from('>QQ', abl, rsv)
        rsv += 16
        if (addr, length) == (0, 0):
            break
        check_reservation(addr, length, 'FDT header')
    else:
        raise ValueError('Unterminated FDT reservation table')


def check_capacity(compressed_bytes, maximum):
    page = REC['PAGE']
    require(0 < compressed_bytes and 0 < maximum <= 96 << 20, 'Invalid boot_a capacity or empty payload')
    used = page + (compressed_bytes + page - 1) // page * page
    require(used <= maximum, f'Compressed boot image needs {used} bytes before AVB, maximum {maximum}')
    return maximum - used


def build(args, work):
    stock = args.boot.read_bytes()
    require(hashlib.sha256(stock).hexdigest() == ORIGINAL, 'Expected the installed 96 MiB Tango boot backup')
    hdr = bytearray(stock[:4096])
    klen, rlen, _, hsize = struct.unpack_from('<4I', hdr, 8)
    require(hdr[:8] == b'ANDROID!' and hsize == 1584 and rlen == 0 and int.from_bytes(hdr[40:44], 'little') == 4
            and not any(hdr[1580:1584]), 'Unexpected boot v4 geometry')
    kernel = stock[4096:4096 + klen]
    offset, runtime = struct.unpack_from('<QQ', kernel, 8)
    require(kernel[56:60] == b'ARM\x64' and offset == 0 and klen <= runtime <= INFO, 'Unexpected Tango layout')
    data_profile = args.lockscreen_kernel is not None
    large = args.payload_report is not None
    if not large:
        require(data_profile == (args.data_seed is not None), 'Pass both the Data kernel and seed')
    require(large == (args.kernel_report is not None) and not (large and data_profile),
            'Pass both 24A446 reports or use the legacy 20F66 inputs')
    fat_size = LARGE_SIZE if large else LEGACY_SIZE
    require(args.fat.stat().st_size == fat_size, 'Wrong FAT capacity for this boot mode')
    verify_layout(args.abl_fdt.read_bytes(), args.fdt_address, data_profile or large, fat_size)
    shim, dtb, fd = [p.read_bytes() for p in (args.shim, args.dtb, args.fd)]
    require(hashlib.sha256(shim).hexdigest() == REC['SHIM_SHA'] and hashlib.sha256(dtb).hexdigest() == REC['DTB_SHA'],
            'Wrong NX769J BootShim or transport DTB')
    extract = runpy.run_path(str(ROOT / 'scripts/extract-uefi-drivers.py'))
    drivers = {e['name']: e['payload'] for e in extract['flatten'](extract['collect'](fd))}
    names = drivers.keys()
    providers = getattr(args, 'adsp_providers', None)
    if getattr(args, 'metal_posters', False):
        require(getattr(args, 'wifi_firmware', None), 'Poster clients require the verified extended addon')
    if getattr(args, 'wifi_firmware', None):
        require(large and providers, 'WCN7850 requires the full 24A446 payload and late providers')
    require(bool(providers) == (adsp_ram.PROVIDER_MARKER in drivers.get('DarwinBoot', b'')),
            'Use the paired late loader and provider archive together')
    if providers:
        require(large and args.adsp_ram and not args.edl_menu_test,
                'Late ADSP requires the normal 24A446 volume and verified RAM disk')
        inert = adsp_ram.verify_providers(providers.read_bytes(), drivers, fd)
        names = names - inert
    if getattr(args, 'adsp_ram', None) is not None:
        require(large and not {'UFSDxe', 'PartitionDxe', 'GLinkDxe', 'PILDxe', 'PILProxyDxe'} & names,
                'RAM media qualification requires the 24A446 FD without vendor UFS, PIL or GLINK producers')
    require(len(fd) == 0x300000 and {'Nx769jPowerOnFatDxe', 'UniXNU', 'DarwinBoot'} <= names and
            not {'Nx769jRecoveryFatDxe', 'UniXNURamDiskDxe'} & names, 'Expected the normal-entry board FD')
    entry = args.entry.read_bytes()
    if data_profile or large:
        check_high_ram_descriptors(fd)
    if large:
        check_large_firmware(entry, drivers['Nx769jPowerOnFatDxe'])
        require(b'action: nx769j-edl smccc-v1' in drivers['UniXNU'] and
                b'MODE RESTORE READBACK' in drivers['UniXNU'],
                'The 24A446 menu needs the checked NX769J EDL action')
        check_recovery_protocols(drivers['UniXNU'], drivers['Nx769jPowerOnFatDxe'])
        fat = large_fat(args, work / 'menu.fat', drivers['DarwinBoot'])
    elif data_profile:
        fat = lockscreen_fat(args, work / 'menu.fat')
    else:
        fat = checked_fat(args.fat, work / 'menu.fat', args.root_kernel_sha256)
    require(len(fat) == fat_size, 'FAT length changed during menu update')
    check_geometry(fat, fat_size)
    require(0 < len(entry) <= 0xf000 and SHIM + len(shim) + len(fd) <= FAT, 'Overlapping firmware input')
    bundle = bytearray(FAT + fat_size)
    bundle[:klen] = kernel
    # Retain Tango in place. Only its first page header changes before SEC.
    struct.pack_into('<II', bundle, 0, 0x14000000 | (ENTRY // 4), 0)
    struct.pack_into('<Q', bundle, 16, len(bundle))
    struct.pack_into('<Q', bundle, 56, 0x644d5241)  # raw Image, no PE entry
    struct.pack_into('<QQ64s', bundle, INFO, SIGNATURE, klen, kernel[:64])
    if large:
        struct.pack_into('16s', bundle, INFO + 144, FAT_TAG)
    bundle[ENTRY:ENTRY + len(entry)] = entry
    bundle[SHIM:SHIM+len(shim)+len(fd)] = shim + fd
    bundle[FAT:] = fat
    compressed = gzip.compress(bundle, mtime=0) + dtb
    struct.pack_into('<I', hdr, 8, len(compressed))
    avb = [sys.executable, str(args.avbtool)]
    maximum = int(subprocess.check_output(avb + ['add_hash_footer', '--partition_name', 'boot',
                  '--partition_size', str(len(stock)), '--calc_max_image_size']))
    free = check_capacity(len(compressed), maximum)
    print(f'RAM FAT {fat_size >> 20} MiB, gzip + DTB {len(compressed)} bytes, space before AVB {free} bytes')
    image = work / 'boot.img'
    image.write_bytes(hdr + REC['padded'](compressed))
    subprocess.run(avb + ['add_hash_footer', '--image', str(image), '--partition_name', 'boot', '--partition_size',
                  str(len(stock)), '--algorithm', 'NONE', '--salt', ORIGINAL,
                  '--prop', 'com.android.build.boot.os_version:14', '--prop', 'com.android.build.boot.security_patch:2025-03-01',
                  '--prop', 'com.android.build.boot.fingerprint:nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys'], check=True)
    subprocess.run(avb + ['verify_image', '--image', str(image)], check=True)
    with image.open('rb') as fp:
        require(fp.read(4096) == hdr and image.stat().st_size == len(stock), 'Boot geometry readback failed')
        stream = zlib.decompressobj(31)
        raw = stream.decompress(fp.read(len(compressed)))
    require(stream.eof and stream.unused_data == dtb and raw == bundle and
            raw[INFO+16:INFO+80] + raw[64:klen] == kernel, 'Kernel reconstruction or bundle readback failed')
    return image


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('boot', 'entry', 'shim', 'dtb', 'abl-fdt', 'fd', 'fat', 'avbtool', 'out'):
        cli.add_argument('--' + key, type=Path, required=True)
    cli.add_argument('--root-kernel-sha256', default=PINS['kernel.macho'],
                     help='pin the linked kernel containing the owner-signed root policies')
    cli.add_argument('--lockscreen-kernel', type=Path, help='20F66 kernel built with persistent Data')
    cli.add_argument('--data-seed', type=Path, help='checked OwnerData DBRDISK1 image')
    cli.add_argument('--adsp-ram', type=Path, help='pinned HyperOS4 RAM media archive for DarwinBoot')
    cli.add_argument('--wifi-firmware', type=Path, help='pinned WCN7850 hw2.0 files for a matched sparse loader')
    cli.add_argument('--metal-posters', action='store_true', help='enable the five 24A446 wallpaper extension clients')
    cli.add_argument('--adsp-providers', type=Path, help='pinned late-load provider archive for the normal XNU route')
    cli.add_argument('--payload-report', type=Path, help='24A446 payload.json for the 128 MiB normal volume')
    cli.add_argument('--kernel-report', type=Path, help='matching 24A446 kernel.json from UniXNU')
    cli.add_argument('--fdt-address', type=lambda s: int(s, 0), required=True)
    cli.add_argument('--edl-menu-test', action='store_true',
                     help='temporary 24A446 test only: select EDL on the menu countdown')
    args = cli.parse_args()
    if args.edl_menu_test and not args.payload_report:
        cli.error('--edl-menu-test requires a 24A446 payload')
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        os.link(build(args, Path(tmp)), args.out)
    with args.out.open('rb') as fp:
        print(args.out, hashlib.file_digest(fp, 'sha256').hexdigest())
