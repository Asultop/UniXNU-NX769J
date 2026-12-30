#!/usr/bin/env python3
"""Build or audit an offline NX769J Android v4 boot_a candidate. No device I/O."""
import argparse
import os
import io
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib

from pyfatfs.PyFatFS import PyFatBytesIOFS
import nx769j_bds as bds
import nx769j_clock as clock
import nx769j_data_adt as fat
import nx769j_prelink_apps as apps
import nx769j_prelink_hid as hid
import nx769j_prelink_peripherals as ports
import nx769j_prelink_revival as lineage
import nx769j_wifi_payload as sparse

HERE = Path(__file__).resolve().parent
ARGS = runpy.run_path(str(HERE / 'build-nx769j-prelink-bootargs.py'))
UEFI = ARGS['LOADER']
COMMON = runpy.run_path(str(HERE / 'build-nx769j-resident-image.py'))
BOOT = COMMON['BOOT']
ADT = COMMON['ADT_PATCH']
require = BOOT['require']
sha = BOOT['sha256']
SOURCE = '8eb5ded40d37d784ee94573d3298156c83dd712812c8567cafb1b5bd8a1a4ca4'
AVB = '78a50c8620985709f2e131cf948dcd66ecc43f09ed735e09d75751a7e21e4eb8'
RTC = '26b027f49c42167507010d89fbcfcbfedb624cbc548231b4d5555859401c53cf'
PACKED = '8b3a326062baee88a179274e92df05a3a07792d25ef84daa23b71aa47b4a2326'
CLOSURE = '0da97b14ca2480a6a6286f9f8eb36cb8b893c10ab872e44449f052b714d1b1c5'
# The recovered 128 MiB FAT entry has no split-XNUP initrd adjustment.
# This is a pairing requirement, never a claim about the current handset.
STOCK_VENDOR = '8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906'
FD_OFFSET = 0x2820000 + 192
FAT_OFFSET = BOOT['FAT_OFFSET']
ROOT = '/EFI/UniXNU/'
MENU = ROOT + 'unixnu.toml'
DIR = ROOT + 'Payloads/'
KERNEL = DIR + 'kernel.macho'
ADDON, CACHE, TREE = KERNEL + '.gpuaddon', KERNEL + '.trustcache', KERNEL + '.adt'
SEED = DIR + 'scratch-data.img'
# Keep the loader's packed initrd contract without any disk contents.
EMPTY = struct.pack('<8sIIQQ', b'DBRDISK1', 1, 4096, 4096, 0)
EDIT = (MENU, SEED, TREE, CACHE, ADDON, KERNEL)
ORIGINAL = {
    MENU: 'ce9549abe35af74b98f97a73efeaefcd71ed88ed6d24070461f8f0ac039a25a2',
    SEED: '630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9',
    TREE: 'fd910f20c6fcc0fad825d7bd9149381bfb3477bd5cd3ac1f5ffe9d14791c6977',
    DIR + 'adsp.lzm': 'b75bc8cc09e79bfcd84cd2e9beb80f4916f54df450fd7ecbc35c3486b32fb52e',
    DIR + 'prov.lzm': 'e54ecf335fc7b0770dce4dac3468789ebd20b853f9e06df14d742acd485da2a1',
    ADDON: '4b735670a6acda92bcd454cf67281e56a6b2fc5180a5af39f671aa65bb7833e9',
    CACHE: '7418154b87a78b0149f33c93466de4035d69eeb6c33a7fead7c8afe98d0f7911',
    KERNEL: '857d5c94783869feafe76a2c2bbc45affa18000619bd7238b065ef5c28c18b1b',
}


def hashes(files):
    return {path: sha(data) for path, data in files.items()}


def checked(path, digest=None):
    require(path.is_file() and not path.is_symlink(), 'Expected a regular file ' + str(path))
    data = path.read_bytes()
    require(digest is None or sha(data) == digest, 'Input digest mismatch ' + str(path))
    return data


def chosen(blob):
    root = ADT['parse_adt'](blob)
    node, = [n for n in root['children'] if n['property_map'].get('name') == (7, b'chosen\0')]
    memory, = [n for n in node['children'] if n['property_map'].get('name') == (11, b'memory-map\0')]
    props = memory['property_map']
    require(set(props) == {'name', 'PackedRAMDisk', 'GpuAddon', 'TrustCache'} and
            all(props[name][0] == 16 for name in ('PackedRAMDisk', 'GpuAddon', 'TrustCache')),
            'Expected one packed initrd and the existing GPU and trust cache map')
    BOOT['check_marker'](blob)
    return {name: data for name, (_, data) in node['property_map'].items()}


def add_clock(blob, kernel, anchor):
    require(clock.NAME not in chosen(blob) and clock.MARKER in kernel, 'Unexpected fileset clock contract')
    wire = clock.wire(anchor)
    result = COMMON['add_clock_slot'](blob, kernel, anchor)
    require(len(wire) == 40 and len(result) == len(blob) + 76 and
            chosen(result) == {**chosen(blob), clock.NAME: wire}, 'Clock ADT slot readback failed')
    return result


def files(image):
    """Read back through an independent FAT reader, including both fixed payloads."""
    require(len(image) == 128 << 20, 'Expected the original 128 MiB FAT')
    with PyFatBytesIOFS(io.BytesIO(image)) as fs:
        paths = list(fs.walk.files())
        require(sorted(paths) == sorted(ORIGINAL), 'Changed FAT paths')
        return {name: fs.readbytes(name) for name in paths}


def layout(image, clean=False):
    """Reject cross-links, lost chains, malformed lengths and inconsistent FAT copies."""
    sector, cluster, start, base, root = fat._fat32_layout(image)
    require((sector, cluster, start, base, root) == (512, 1024, 16384, 1056768, 2) and
            len(image) == 128 << 20 and image[16] == 2 and
            struct.unpack_from('<II', image, 32) == (262144, 1016) and
            struct.unpack_from('<HH', image, 48) == (1, 6) and
            image[512:516] == b'RRaA' and image[996:1000] == b'rrAa', 'Unexpected R136 FAT geometry')
    middle = (base + start) // 2
    require(image[start:middle] == image[middle:base], 'FAT mirrors differ')
    end = 2 + (len(image) - base) // cluster
    table = struct.unpack_from(f'<{end}I', image, start)
    owners, entries = {}, {}
    for name in ('/', '/EFI', ROOT.rstrip('/'), DIR.rstrip('/'), *ORIGINAL):
        entry = {'cluster': root} if name == '/' else fat._fat32_find(image, name)
        identifier, count = entry['cluster'], 0
        while True:
            require(2 <= identifier < end and identifier not in owners, 'Invalid or shared FAT chain ' + name)
            owners[identifier] = name
            count += 1
            identifier = table[identifier] & 0xfffffff
            if identifier >= 0xffffff8:
                break
        if name in ORIGINAL:
            require(not entry['attr'] & 0x10 and count == (entry['size'] + cluster - 1) // cluster,
                    'Invalid FAT file allocation ' + name)
            entries[name] = entry
        else:
            require(count == 1 and (name == '/' or entry['attr'] & 0x10), 'Unexpected directory ' + name)
    unused = [n for n in range(2, end) if n not in owners]
    require(all(table[n] == 0 for n in unused), 'Orphan clusters')
    if clean:
        free, next_free = struct.unpack_from('<II', image, 512 + 488)
        require(free == len(unused) and next_free == (unused[0] if unused else 0xffffffff),
                'Stale FAT free-space metadata')
        zero = bytes(cluster)
        require(all(image[base + (n - 2) * cluster:base + (n - 1) * cluster] == zero for n in unused),
                'Residual data in a released cluster')
    return entries, owners, unused


def replace_files(image, changes):
    """Preserve directory names, timestamps and firmware files. Clear all released storage."""
    require(set(changes) == set(EDIT) and changes[SEED] == EMPTY, 'Unexpected FAT edits or initrd')
    entries, owners, unused = layout(image)
    _, width, start, base, _ = fat._fat32_layout(image)
    available = sorted(unused + [n for n, path in owners.items() if path in changes])
    need = sum((len(data) + width - 1) // width for data in changes.values())
    require(need <= len(available) and all(changes.values()), 'Payload exceeds FAT capacity')
    result = bytearray(image)
    at = 0
    for name in EDIT:
        data, pos = changes[name], entries[name]['entry_offset']
        count = (len(data) + width - 1) // width
        chain = available[at:at + count]
        at += count
        struct.pack_into('<H', result, pos + 20, chain[0] >> 16)
        struct.pack_into('<HI', result, pos + 26, chain[0] & 0xffff, len(data))
        for i, n in enumerate(chain):
            struct.pack_into('<I', result, start + n * 4, chain[i+1] if i+1 < count else 0xfffffff)
            offset = base + (n - 2) * width
            result[offset:offset+width] = data[i*width:(i+1)*width].ljust(width, b'\0')
    free = available[at:]
    for n in free:
        struct.pack_into('<I', result, start + n * 4, 0)
        offset = base + (n - 2) * width
        result[offset:offset+width] = bytes(width)
    middle = (start + base) // 2
    result[middle:base] = result[start:middle]
    struct.pack_into('<II', result, 512 + 488, len(free), free[0] if free else 0xffffffff)
    layout(result, clean=True)
    return bytes(result)


def original(source):
    header, bundle, tail = BOOT['unpack_boot'](checked(source, SOURCE))
    require(struct.unpack_from('<III', header, 12) == (0, 0, 1584) and
            struct.unpack_from('<I', header, 40)[0] == 4 and header[1580:1584] == bytes(4) and
            struct.unpack_from('<Q', bundle, 16)[0] == len(bundle) and tail[:4] == b'\xd0\r\xfe\xed',
            'Unexpected boot v4 carrier')
    fw = bundle[FD_OFFSET:FD_OFFSET + (3 << 20)]
    require(sha(fw) == UEFI['BASE'], 'Unexpected R136 FD')
    old = bundle[FAT_OFFSET:]
    layout(old)
    members = files(old)
    require(hashes(members) == ORIGINAL and sha(sparse.expand(members[KERNEL])) == lineage.ORIGINAL['adapters.macho'],
            'Original FAT or expanded R136 fileset changed')
    require(clock.NAME not in chosen(members[TREE]), 'Unexpected original clock slot')
    return header, bundle, tail, members



def pair(directory):
    client=lineage.CLIENTS.get(sha(checked(directory/'pair.json')))
    if client:
        return client['pair'](directory)
    # Verify every code directory page, the two trust entries, kernel ABI
    # and matching 17-member archive before binding them to the fileset.
    _, audit = apps.metal_inputs(directory)
    receipt = audit['receipt']
    pair_digest=sha(checked(directory/'pair.json'))
    current=pair_digest==lineage.METAL_PAIR
    pins=lineage.ACTIVE_PINS if current else lineage.PINS
    addon = checked(directory / 'gpuaddon', receipt['gpuaddon_sha256'])
    cache = checked(directory / 'trustcache', receipt['trustcache_sha256'])
    require(receipt['backend'] == 'NativeMetalV2' and receipt['build'] == '24A446' and
            receipt['nativemetal_revision'] == pins['drivers/NativeMetal'] and
            receipt['adreno740_revision'] == lineage.PINS['drivers/Adreno740'] and
            audit['pages']['plugin'] == receipt['plugin_pages'], 'NativeMetal identity mismatch')
    if current:
        require(receipt['core_revision']==lineage.METAL_CORE and
                receipt['plugin_sha256']==lineage.METAL_PLUGIN,'Wrong user revision')
    joint=pair_digest in ports.VERSIONED_PAIRS
    if joint:
        # This input has already passed the R400 signature, provenance and
        # trust-module checks. Check the actual decompressed writer ABI too.
        import nx769j_metal_pair as pair_tools
        plugin=pair_tools.decode_addon(addon)[pair_tools.ADDON_PATH][1]
        require(all(x in plugin for x in (b'nx-j=1'+bytes(1),b'nx-writer=1'+bytes(1),
                    b'nx-ub=1'+bytes(1),b'nx_ub_stage')), 'Missing signed joint frontend')
        if pair_digest in ports.COMPOSITOR_PLUGINS:
            require(sha(plugin)==ports.COMPOSITOR_PLUGINS[pair_digest] and b'nx-gop-layout=0'+bytes(1) in plugin,
                    'Signed compositor missing its GOP adapter')
        contract=COMMON['verify_gpuaddon_payload'](addon)
    else:
        contract = COMMON['verify_gpuaddon_payload'](addon, writer=True)
    return addon, cache, dict(pair=receipt, pages=audit['pages'], contract=contract)


def linked_path(value):
    """Resolve absolute paths emitted by the Ubuntu 24.04 link on either host."""
    require(value.startswith('/') and '..' not in value.split('/'), 'Expected absolute build input')
    if os.name != 'nt':
        return Path(value)
    if value.startswith('/mnt/') and len(value) > 7 and value[5].isalpha() and value[6] == '/':
        return Path(value[5].upper() + ':/' + value[7:])
    return Path(r'\\wsl.localhost\Ubuntu-24.04') / value.lstrip('/')


def address_space(core, image, overrides, listing):
    """Check DarwinBoot segment coverage and the XNU mappings retained after startup."""
    parser = core / 'kits/XnuPrelink/kc_image.py'
    checked(parser, 'fb7a8bab0ed57a1c74ebe44476b518017d1d040031241e85abdb198c851f59dc')
    Image = runpy.run_path(str(parser))['Image']
    root = Image(image)
    require('com.apple.kernel' in root.entries and root.kind == 12, 'Missing kernel fileset member')
    inner = Image(image, root.entries['com.apple.kernel'][1])
    require(inner.kind == 2, 'Expected an executable kernel member')

    def protection(seg):
        return struct.unpack_from('<II', image, seg['command_offset'] + 56)

    def segments(obj):
        table = {s['name']: s for s in obj.segments}
        active = sorted((s for s in obj.segments if s['size']), key=lambda s: s['va'])
        require(len(table) == len(obj.segments) and 0 < len(active) <= 64, 'Ambiguous kernel segments')
        for s in active:
            require(s['filesize'] <= s['size'] and s['fileoff'] + s['filesize'] <= len(image),
                    'Unbacked segment ' + s['name'])
        require(all(a['va'] + a['size'] <= b['va'] for a, b in zip(active, active[1:])),
                'Overlapping virtual segments')
        return table, active

    roots, parents = segments(root)
    members, children = segments(inner)
    span = max(p['va'] + p['size'] for p in parents) - root.base
    require(span <= 254 << 20, 'Kernel exceeds the DarwinBoot parser window')
    for address, off in root.entries.values():
        require(any(p['fileoff'] <= off and off + 32 <= p['fileoff'] + p['filesize'] and
                    address == p['va'] + off - p['fileoff'] for p in parents), 'Unbacked fileset entry')
    for c in children:
        require(any(c['va'] >= p['va'] and c['va'] + c['size'] <= p['va'] + p['size'] and
                    not (protection(c)[1] & ~protection(p)[1]) and (not c['filesize'] or
                    (c['fileoff'] == p['fileoff'] + c['va'] - p['va'] and
                     c['fileoff'] + c['filesize'] <= p['fileoff'] + p['filesize'])) for p in parents),
                'Invalid DarwinBoot parent mapping for ' + c['name'])
    data = members['__DATA']
    writable = roots.get('__NATIVE_DATA', roots['__DATA'])
    marker = members['__PRELINK_DATA']
    require(not marker['size'] and roots['__DATA']['va'] <= marker['va'] <=
            roots['__DATA']['va'] + roots['__DATA']['size'], 'Invalid kext data boundary')
    require(protection(data) == protection(writable) == (3, 3) and
            data['va'] >= writable['va'] and data['va'] + data['size'] <= writable['va'] + writable['filesize'] and
            data['fileoff'] == data['va'] - root.base and 0 < data['filesize'] <= data['size'] and
            not any(image[data['fileoff'] + data['filesize']:data['fileoff'] + data['size']]),
            'Native data must be RW/NX with zero-filled tail')
    if '__NATIVE_DATA' in roots:
        require(all(data[k] == writable[k] for k in ('va', 'size', 'fileoff')) and
                writable['filesize'] == data['size'] and not (data['va'] | data['size']) & 4095,
                'Wrong dedicated native data mapping')
    zeros = {}
    for section in inner.sections:
        if section['segment'] != '__DATA':
            continue
        delta = section['va'] - data['va']
        length = section['size']
        require(0 <= delta <= data['size'] - length, 'Section escapes the native Data segment')
        start = data['fileoff'] + delta
        if section['flags'] & 0xff in (1, 0xc, 0x12):
            require(not any(image[start:start+length]), 'Nonzero native zero-fill section ' + section['name'])
            zeros[section['name']] = length
        else:
            require(delta + length <= data['filesize'] and inner.read(section['va'], length) ==
                    root.read(section['va'], length), 'Unreadable native section ' + section['name'])
    require(zeros.get('__bss') and zeros.get('__common'), 'Missing kernel BSS or common storage')
    result = dict(span=span, hid=hid.verify(root), native_data_va=hex(data['va']), data_file_bytes=data['filesize'],
                  data_bytes=data['size'], zero_sections=zeros)
    if '__NATIVE_RODATA' in roots or '__NATIVE_RODATA' in members:
        require('__NATIVE_RODATA' in roots and '__NATIVE_RODATA' in members and 'arm_vm_init.o' in overrides,
                'Split constants require the XNU RNX mapping override')
        ro, inner_ro = roots['__NATIVE_RODATA'], members['__NATIVE_RODATA']
        require(protection(ro) == protection(inner_ro) == (1, 1) and
                all(ro[k] == inner_ro[k] for k in ('va', 'fileoff', 'size', 'filesize')) and
                ro['size'] == ro['filesize'] > 0 and ro['fileoff'] == ro['va'] - root.base,
                'Split constants must be readable and non-executable')
        vm = overrides['arm_vm_init.o']
        patch = core / 'patches/xnu-12377/native-rodata-segment.patch'
        checked(patch, '396705909ae60d614ae1bc8da96a40fc0cc21dfb2c39da6c40649a83ed910879')
        source = checked(linked_path(vm['source']), vm['source_sha256'])
        obj = checked(linked_path(listing[vm['slot']]), vm['sha256'])
        require(sha(source) == 'aeb5cac8b43a56d369e38f7b99b910ee66854d6707501e8db011cd5304ca5bd1' and
                b'getsegdatafromheader(&_mh_execute_header, "__NATIVE_RODATA", &segSizeNATIVERODATA)' in source and
                b'arm_vm_page_granular_RNX(segNATIVERODATAB, segSizeNATIVERODATA,' in source and
                b'segNATIVERODATAB <= addr && addr < (segNATIVERODATAB + segSizeNATIVERODATA)' in source,
                'Missing native RO lookup, RNX protection or text bounds')
        for name in ('__NATIVE_RODATA', '_segNATIVERODATAB', '_segSizeNATIVERODATA',
                     '_getsegdatafromheader', '_kernel_text_contains', '_arm_vm_prot_init'):
            token = name.encode('ascii') + bytes(1)
            require(token in obj and token in image, 'Compiled RNX provider missing ' + name)
        result.update(native_rodata_va=hex(ro['va']), rodata_bytes=ro['size'], vm_object_sha256=sha(obj))
    return result


def link_inputs(release, record, gpu, image, core):
    """Follow the exact native link back to its loaded archives and PExpert override."""
    native = linked_path(record['native'])
    require(native.is_absolute(), 'Missing absolute native link input')
    checked(native, record['inputs']['native_sha256'])
    root = native.parent
    link = json.loads(checked(root / 'native.json'))
    require(link['native'] == record['inputs']['native_sha256'] and not link['unresolved'],
            'Unresolved or mismatched native image')
    overrides = json.loads(checked(root / 'overrides.json', link['overrides']))
    listing = checked(root / 'link.filelist', link['filelist']).decode().splitlines()
    require(len(listing) == link['slots'] and len(set(listing)) == len(listing), 'Duplicate native input')
    for name, info in overrides.items():
        obj = linked_path(listing[info['slot']])
        require(obj.name == name, 'Wrong native object slot ' + name)
        checked(obj, info['sha256'])
        if 'source_sha256' in info:
            checked(linked_path(info['source']), info['source_sha256'])
        if name == 'ubc_subr.o':
            startup = json.loads(checked(obj.parent / 'startup.json', info['startup_sha256']))
            require(info['slot'] == startup['slot'] == 698 and info['sha256'] == startup['sha256'] and
                    startup['source_sha256'] == info['source_sha256'], 'Startup object drift')
            checked(obj.parent / 'Nx769jResidentSha2.inc', startup['header_sha256'])
            keep = startup.get('keep_dyld',False)
            require(type(keep) is bool and (b'NX769J DYLD UBC requests=' in image)==keep,
                    'Kernel and UBC scan policy differ')
            if keep:
                rules = runpy.run_path(str(HERE/'build-nx769j-prelink-startup.py'))
                warm=startup.get('dyld_advice',False)
                require(type(warm) is bool and (b'NX769J DYLD ADVICE pairs=' in image)==warm,
                        'Read advice mismatched with prelink source')
                digest,patches=rules['DYLD_STAGED'],rules['DYLD_PATCHES']
                if warm:
                    advice=runpy.run_path(str(HERE.parent/'package/storage/nx769j_dyld_advice.py'))
                    digest,patches=advice['STAGED'],advice['PATCHES']
                    require(startup['advice_receipt']==advice['PREVIOUS'] and
                            advice['FLAG'] in startup['cmd'],'Unknown UBC advice source')
                require(startup['scan_hint'] and startup['source_sha256']==digest and
                        startup['patches']==patches, 'Unrecognized cache retention policy')
        if name == 'kern_exec.o':
            src = linked_path(info['source'])
            if (src.parent / 'Nx769jPrelinkAirWarm.inc').exists():
                meta = json.loads(checked(src.parents[2] / 'source.json'))
                require(meta['outputs']['bsd/kern/kern_exec.c'] == info['source_sha256'], 'Kernel source drift')
                checked(src.parent / 'Nx769jPrelinkAirWarm.inc',meta['headers']['Nx769jPrelinkAirWarm.inc'])
                require(b'NX769J AIR warm status=' in image, 'Missing AIR read-ahead worker')
        if name == 'decmpfs.o':
            src = linked_path(info['source'])
            headers = {linked_path(p): h for p,h in info['local_headers'].items()}
            require(set(headers) == {src.parent/n for n in ('Nx769jHfsCompression.inc', 'Nx769jBv41.inc')},
                    'Unexpected decmpfs header map')
            for path, pin in headers.items():
                checked(path, pin)
    require({'kern_exec.o', 'vfs_conf.o', 'decmpfs.o', 'kern_shutdown.o', 'bootargs.o'} <= overrides.keys(),
            'Missing XNU mount, startup or shutdown override')
    if 'vfs_vnops.o' in overrides or b'NX769J SVCSTAT id=' in image:
        stat = runpy.run_path(str(lineage.BOARD/'package/services/native425/build.py'))
        stat['verify'](overrides, image)
    args = json.loads(checked(release / 'bootargs.json'))
    require(args['object_sha256'] == overrides['bootargs.o']['sha256'] and
            args['line_sha256'] == sha(checked(release / 'bootargs.txt')), 'PExpert command line mismatch')
    require(args.get('joint',False) is ('joint' in link.get('peripherals',{})),
            'Wrong command-line submission mode')
    require(args.get('board_smmu',False) is link.get('peripherals',{}).get('board_smmu',False),
            'Wrong prelink display owner')
    require(args.get('prelink_ubwc',False) is link.get('peripherals',{}).get('ubwc',False),
            'GOP client and firmware options do not match')
    ars, pins = {}, {}
    for path, value in link['archives'].items():
        f = linked_path(path)
        require(f.name not in ars and '-Wl,-force_load,' + path in link['command'], 'Duplicate or unused archive')
        checked(f, value)
        ars[f.name] = f
        pins[f.name] = value
    ports.audit(link,root,linked_path,pins)
    driver = ars['libNX769JGpu.a']
    cpu = ars['libArmCpu.a']
    cpu_record = checked(cpu.parent / 'record.json')
    receipt = json.loads(checked(driver.parent / 'gpu-build.json'))
    abi=driver.parent/'adreno740/NativeAdrenoABI.h'
    upstream=gpu['nativemetal_revision']==lineage.GOP31['METAL']
    require(receipt.get('upstream',False) is upstream and
            upstream==('upstream_gop' in link.get('peripherals',{})), 'Different IRQ and display profiles')
    if upstream:
        stack=link['peripherals']['upstream_gop']
        owner=lineage.display_profile(args['upstream_gop']['scan'],args['upstream_gop']['pair'])
        # The immutable boot record is paired to the actual forced archive.
        # Validate capabilities from this record instead of ordering releases.
        group=args['upstream_gop']
        require(sha(checked(release/'bootargs.json'))==owner['BOOT'] and
                lineage.payload_profile({'native_link':{'archives':pins},'graphics':{'pair':gpu}}) is owner and
                sha(checked(linked_path(stack['display']+'/official.json')))==owner['DISPLAY'],
                'Wrong forced display or boot receipt')
        features={k:v for k,v in group.items() if type(v) is bool and k not in
                  ('requires_linked_consumer_check','framebuffer_env_override','icon_env_override')}
        require(all(stack.get(k) is v for k,v in features.items()) and
                all(not stack.get(k) for k in ('framebuffer_env_override','icon_env_override')) and
                group.get('requires_linked_consumer_check') is True,
                'Unmatched boot and link capabilities')
        for key in ('single_fence_pass','private_inflight_guard','completed_prefix','owned_civac','adreno433'):
            require(bool(receipt.get(key))==bool(group.get(key)), 'Wrong GPU provider '+key)
        require(('vfs_vnops.o' in overrides)==bool(group.get('single_fence_pass')) and
                ('timing430' in link['peripherals'])==bool(group.get('dbv_latest')) and
                ('adreno433' in link['peripherals'])==bool(group.get('adreno433')) and
                ('radio433' in link['peripherals'])==bool(group.get('radio433')) and
                stack.get('backlight_slots')==group.get('backlight_slots') and
                (not group.get('completed_prefix') or
                    (receipt['display_unlock_pending']==owner['PENDING'] and
                     sha(checked(ars['libNX769JBattery.a'].parent/'battery.json'))==owner['POWER_RECEIPT'])),
                'Wrong peripheral, display or retirement group')
        policy=lineage.GOP31['api']('service417/build.py')
        require(overrides['bootargs.o']['slot']==1030 and
                overrides['bootargs.o']['sha256']==ARGS['STOCK'] and
                sha(checked(release/'bootargs.o'))==ARGS['STOCK'] and
                overrides['kern_exit.o']['slot']==policy['SLOT'] and
                overrides['kern_exit.o']['source_sha256']==policy['STAGED'] and
                overrides['vfs_syscalls.o']['slot']==411 and
                overrides['vfs_syscalls.o']['source_sha256']==lineage.GOP31['VFS'] and
                overrides['backtrace.o']['slot']==policy['BT_SLOT'] and
                overrides['backtrace.o']['source_sha256']==policy['BT_STAGED'] and
                policy['BT_MARKER'] in image and policy['MARKER'] in image, 'Unmatched PExpert or service exit source')
        provider=lineage.GOP31['api']('direct_cpu/verify.py')
        require(cpu.parent==linked_path(json.loads(cpu_record)['command'][2]).parent and
                sha(cpu_record)==provider['RECORD'] and
                linked_path(receipt['cpu_pair']['path'])==cpu.parent/'ArmCpu.o' and
                receipt['cpu_pair']['sha256']==provider['OBJECT'] and
                sorted(receipt['cpu_pair']['required'])==provider['REQUIRED'] and
                receipt['irq_provider']=='ArmCpu' and receipt['private_spi'] is False,
                'Wrong Direct ArmCpu provider')
        require(not receipt.get('joint') and not {'mach_msg.o','mk_timer.o'}&overrides.keys() and
                gpu['plugin_sha256']==owner['PLUGIN'] and
                receipt['catalog_head']==stack['core']==lineage.GOP31['CORE'] and
                stack['pair']==args['upstream_gop']['pair']==owner['PAIR'] and
                args['upstream_gop']['scan']==owner['DISPLAY'] and
                args['upstream_gop']['gpu']==owner['GPU'] and
                args['upstream_gop']['plugin']==owner['PLUGIN'] and
                sha(checked(release/'bootargs.json'))==owner['BOOT'] and
                sha(checked(linked_path(stack['apps']+'/source.json')))==owner['APP'] and
                linked_path(overrides['kern_exec.o']['source'])==linked_path(stack['apps']+'/bsd/kern/kern_exec.c'),
                'Stale overlay or different client in the upstream link')
        owner['check_link'](image)
    if receipt.get('joint',False):
        joint=json.loads(checked(driver.parent/'joint.json'))
        abi_path,=[key for key in receipt['adreno_inputs'] if key.endswith('/NativeAdrenoABI.h')]
        abi=linked_path(abi_path)
        expected={digest:pair for pair,digest in ports.COMPOSITOR_PLUGINS.items()}.get(
            gpu['plugin_sha256'],ports.JOINT_PAIR)
        if expected==lineage.METAL_PAIR:
            if 'settled' in joint:
                appsrc=linked_path(overrides['kern_exec.o']['source'])
                checked(appsrc.parents[2]/'source.json',ports.REUSED_APPS)
                checked(appsrc.parent/'Nx769jPrelinkGeneration.inc',ports.REUSED_HEADER)
                require(b'NX769J UBSTABLE resumed=' in image and
                        joint['settled']['generation']==ports.REUSED_HEADER and
                        b'nx_generation_create' not in checked(linked_path(listing[overrides['kern_exec.o']['slot']])),
                        'Wrong installed-only generation')
            require(joint['main25']['kernel_core']==lineage.CORE and
                    joint['main25']['user_core']==gpu['core_revision']==lineage.METAL_CORE and
                    receipt['main25']==json.loads(checked(driver.parent/'main25.json')) and
                    json.loads(checked(driver.parent/'pair.json'))==gpu and
                    joint['trustcache_sha256']==gpu['trustcache_sha256'],
                    'Signed receipts disagree with the new kernel pairing')
        require(args.get('joint') and joint['plugin_sha256']==gpu['plugin_sha256'] and
                joint['addon_sha256']==gpu['gpuaddon_sha256'] and joint['pair_sha256']==expected and
                joint['kernel_abi_sha256']==receipt['adreno_inputs'][abi_path] and
                joint['gpu_build_sha256']==sha(checked(driver.parent/'gpu-build.json')),
                'Joint kernel and signed client differ')
    require(receipt['entry'] == 'prelink-bsd-init' and receipt['kernel_abi'] == 2 and
            receipt['native_metal_revision'] == gpu['nativemetal_revision'] and
            receipt['adreno740_revision'] == gpu['adreno740_revision'] and
            receipt['kernel_abi_sha256'] == gpu['kernel_abi_sha256'] ==
                sha(checked(abi)) and
            receipt['cp_irq_intid'] == 332 and receipt['cp_irq'] and receipt['orderly_edl'] and
            receipt['cpu_pair']['sha256'] == sha(checked(cpu.parent / 'ArmCpu.o')) and
            receipt['cp_irq_archive_sha256'] == pins[driver.name], 'GPU, CPU or kernel ABI drift')
    require(json.loads(cpu_record)['archive_sha256'] == pins[cpu.name],
            'Wrong paired CPU archive')
    usb = json.loads(checked(ars['libNX769JCamera.a'].parent / 'binding-audit.json'))
    require(usb['archive_sha256'] == pins['libNX769JCamera.a'], 'Camera archive mismatch')
    sys.path.insert(0, str(HERE.parent / 'package/camera/tests'))
    from CheckUvcKernel import check_branches
    check_branches(record, usb)
    extra={}
    if upstream and owner.get('UPSTREAM_WORKER'):
        selected=lineage.linked_group(owner,pins)
        proof=sha(json.dumps(link['providers'],sort_keys=True).encode())
        require(proof==selected['providers'] and
                link['wifi']==selected['wifi'] and
                link['peripherals']['wireless']==selected['wireless'] and
                all(pins.get(k)==v for k,v in selected['libraries'].items()),
                'Different component graph or actual archive')
        extra['providers']=proof
        extra['wireless']=selected['wireless']
    return {**extra, 'address_space': address_space(core, image, overrides, listing),
            'native_sha256': link['native'], 'overrides_sha256': link['overrides'],
            'archives': pins}


def kernel_input(release, gpu, core):
    image = checked(release / 'kernel.macho')
    record = json.loads(checked(release / 'kernel.json'))
    require(len(image) >= 32 and len(image) % 4096 == 0 and
            struct.unpack_from('<II', image) == (0xfeedfacf, 0x0100000c) and
            struct.unpack_from('<I', image, 12)[0] == 12 and b'com.apple.kernel\0' in image and
            record['format'] == 'MH_FILESET' and record['candidate_written'] is True and
            record['candidate_bytes'] == len(image) and record['candidate_sha256'] == sha(image) and
            record['inputs']['kernelcache_sha256'] == 'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95' and
            record['inputs']['native_sha256'] != lineage.ORIGINAL['adapters.native'] and
            record['collection_slide'] == '0x0' and
            record['early_security_init'] == {'com.apple.driver.AppleMobileFileIntegrity': '0xfffffff00921000c'} and
            len(record['closure']) == 55 and sha(json.dumps(sorted(record['closure'])).encode()) == CLOSURE and
            record['mapping_complete'] is True and not record['allow_missing'] and not record['missing'] and
            not record['stubbed'], 'Expected a new, strict D94AP 24A446 fileset')
    current=gpu['pair']['nativemetal_revision']==lineage.METAL_COMMIT
    upstream=gpu['pair']['nativemetal_revision']==lineage.GOP31['METAL']
    if upstream:
        trace=json.loads(checked(release/'lineage.json'))
        require(trace['core']==trace['client_core']==gpu['pair']['core_revision']==lineage.GOP31['CORE'] and
                trace['client_pair'] in lineage.CLIENTS and trace['upstream_gop']['pair']==trace['client_pair'] and
                trace['upstream_gop']['plugin']==gpu['pair']['plugin_sha256']==lineage.CLIENTS[trace['client_pair']]['PLUGIN'] and
                trace['components']==lineage.GOP_PINS and not trace['replay_only'] and
                trace['native']==record['inputs']['native_sha256'] and trace['output']==sha(image),
                'Different upstream fileset or client')
    elif current or (release / 'lineage.json').exists():
        trace = json.loads(checked(release / 'lineage.json'))
        require(not trace['replay_only'] and trace['native'] == record['inputs']['native_sha256'] and
                trace['output'] == sha(image) and
                trace['components'] == (lineage.ACTIVE_PINS if current else lineage.PINS),
                'Release lineage disagrees with strict prelink')
        if current:
            # Root, four immutable child paths and the member format string.
            directory=b'/private/var/ngpu/p-'+lineage.METAL_PLUGIN[:24].encode()
            suffixes=(b'',b'/bin',b'/addons',b'/addons/NativeAdrenoMetal.bundle',
                      b'/addons/NativeAdrenoMetal.bundle/_CodeSignature',b'/%s')
            require(trace['core']==lineage.CORE and trace['kernel_components']==lineage.PINS and
                    trace['client_core']==lineage.METAL_CORE and trace['client_pair']==lineage.METAL_PAIR and
                    trace['client_joint']==(ports.SETTLED_JOINT if b'NX769J UBSTABLE resumed=' in image
                                            else ports.MAIN25_JOINT) and
                    image.count(b'NX769J PLGPU rev='+lineage.METAL_COMMIT[:8].encode()+b' ')==1 and
                    image.count(b'/private/var/ngpu/p-')==len(suffixes) and
                    all(image.count(directory+s+bytes(1))==1 for s in suffixes) and
                    bytes.fromhex(ports.COMPOSITOR_PLUGIN) not in image,'Stale client in prelinked image')
    required = (b'_nx769j_prelink_data_device\0', b'_nx769j_prelink_hfs_shutdown\0',
                b'_nx769j_hfs_bv4_start\0', b'_nx769j_hfs_16g_active\0', b'_hfs_vfsops\0',
                b'_native_source_storage_start\0', b'_native_ram_block_gpu_addon\0',
                b'_nx769j_cdc_orderly_finish\0', b'_nx769j_ufs_shutdown_state\0',
                b'NX769J prelink HFSX first=119807744 blocks=4194304 fua=1',
                b'NX769J HFSX bv41 scoped=1 types=15,16',
                b'NX769J OPP governor=%u ceiling=prelink cap_khz=1400000',
                b'NX769J GT9916R\0', b'NX769J side keys\0',
                b'NX769J HFSX dev=%d blocks=4194304 journal=1 stamp=1 bv41=%d',
                b'/private/var/.nx769j-hfs-seed\0', b'NX769J PRELINK STOP NST1 10180\0',
                b'_query_trust_cache\0', clock.MARKER)
    # The Direct pipeline checks the official SPI exports and rejects private IRQ shims.
    if not upstream:
        required += (b'_nx769j_gpu_spi_claim\0', b'_nx769j_gpu_spi_mask\0',
                     b'_nx769j_gpu_spi_quiet\0', b'_nx769j_gpu_spi_here\0', b'NX769J CP IRQ state=')
    for required_bytes in required:
        require(required_bytes in image, 'Missing fileset interface ' + repr(required_bytes))
    for legacy in (b'PackedRAMDisk\0', b'NX769J OwnerData UFS first=', b'NX769J RAM Data max_gib=4',
                   b'8B08A137-2902-40D5-8DC1-44B8F570ABB8', bytes.fromhex(ORIGINAL[SEED]),
                   bytes.fromhex(ORIGINAL[ADDON])):
        require(legacy not in image, 'Historical Data or GPU path remains in the kernel')
    for key in ('gpuaddon_sha256', 'plugin_sha256', 'vktest_sha256', 'plugin_cdhash', 'vktest_cdhash'):
        require(image.count(bytes.fromhex(gpu['pair'][key])) == 1, 'Fileset and GPU pair differ at ' + key)
    require(UEFI['mailbox'](image)['orderly'], 'No orderly stop capability')
    return image, COMMON['verify_root_inputs'](image), link_inputs(release, record, gpu['pair'], image, core)


def arguments(line):
    require(line and line.isascii() and line.isprintable(), 'Invalid kernel command')
    tokens = line.split()
    keys = [x.partition('=')[0] for x in tokens]
    require(len(set(keys)) == len(keys), 'Duplicate kernel argument')
    required = set(UEFI['REQUIRED']) | {
        'nx769j-ufs-ro=1', 'nx769j-root=1', 'native-ufs-root=1', 'data-persist=0',
        'sheng-data-persist=0', 'nx-data=1', 'nx-hfs=1', 'nx769j-epss=1', 'nx-irq=1',
        'nx769j-pmic-ro=1', 'owner-staged-apps=1', 'sheng-gpu-addon=1'}
    require(required <= set(tokens), 'Missing required boot tokens ' + repr(sorted(required - set(tokens))))
    for token in tokens:
        name, _, value = token.partition('=')
        if name in ('log', 'platform-sleep', 'armcpu-psci-idle', 'nx769j-opp-ro'):
            require(value == '0', 'Unexpected storage, sleep or thermal mode')
        require(name not in ('rd', 'rootdev', 'nx769j-fw', 'cpus', 'nx769j-edl'), 'Unexpected boot override')
    return UEFI['configuration'](line)


def firmware(core, release, old, kernel, tree, anchor):
    sys.path.insert(0, str(core / 'scripts'))
    from unixnu import boot_template as bt
    uefi = release / 'uefi'
    rec = json.loads(checked(uefi / 'uefi.json'))
    require(rec['base_sha256'] == UEFI['BASE'] == sha(old) and rec['kernel_sha256'] == sha(kernel) and
            rec['darwinboot'] == UEFI['DARWIN'] and rec['fileset'] is True and rec['clock'] is True and
            rec['mailbox'] == UEFI['mailbox'](kernel) and rec['sources']['PackedRamdisk.h'] == PACKED and
            rec['preserved_modules'] == 58 and rec['menu_sha256'] == bds.MENU_SHA,
            'Firmware does not match this kernel and memory layout')
    quiet = b'NX769J MPSS exit mask=' in kernel
    require(quiet == ('NxMpssExit.h' in rec['sources']) and (not quiet or
            (kernel.count(b'NX9MPSS2'+bytes(24))==1 and b'NX769J PLSTOP wifi=' in kernel and
             all(rec['sources'][h] == sha(checked(UEFI['CHARGER']/'owner'/h)) for h in
                 ('NxMpssExit.h','NxMpssMap.h','NxMpssPages.h','NxMpssRecord.h')))),
            'Unmatched MPSS reservation or shutdown profile')
    line = checked(release / 'bootargs.txt').decode('ascii').strip()
    menu = checked(uefi / 'unixnu.toml', rec['configuration_sha256'])
    require(menu == arguments(line) and len(line) == rec['boot_arguments'], 'Boot menu mismatch')
    fd = checked(uefi / 'normal.fd', rec['fd_sha256'])
    loader = checked(uefi / 'DarwinBoot.efi', rec['loader_sha256'])
    require(len(fd) == 3 << 20 and loader.count(bytes.fromhex(sha(kernel))) == 1 and sparse.MARKER in loader and
            b'06 CHECK MH_FILESET' in loader and b'18 DARWINENTER' in loader and
            b'nx769j-clock\0' in loader and
            all(b'NX769J EDL ' + key in loader for key in (b'STOPPING ', b'QUIESCED ', b'ERROR ORDERLY REFUSED')),
            'Missing loader, RTC or CPU1 binding')
    v3='NxMpssExitV3.h' in rec['sources']
    require(v3==('NxMpssPagesV3.h' in rec['sources'])==(b'NX769J MPSS pages attr=' in loader),
            'Partial MPSS page checks')
    if v3:
        owner=UEFI['CHARGER']/'owner'
        stage=runpy.run_path(str(owner/'stage_mpss_v3.py'))
        require(quiet and rec['sources']['NxMpssPagesV3.h']==sha(checked(owner/'NxMpssPagesV3.h')) and
                rec['sources']['NxMpssExitV3.h']==sha(stage['exit_header']()),
                'Missing paired modem reservation checks')
    require(kernel.count(b'NX769J PRELINK STOP NST2 10180\0') == 1 and
            loader.count(b'NX769J OBSERVER STOP NST2 10180\0') == 1,
            'Independent physical stop requires the paired NST2 kernel and observer')
    require(rec['fan_auto'] == (b'NX769J COOLING fileset n=' in kernel) ==
            (b'NX769J FAN observer cutoff=1' in loader), 'Fan handoff mismatch')
    bds.verify(bt, fd, rec, True)
    _, _, _, section, expanded = bt.compressed_volume(fd)
    require(section[24:] == checked(uefi / 'encoded.bin') and expanded == checked(uefi / 'expanded.bin') and
            len(expanded) - 8 <= 0x410000 and bt.loader_pe(fd, UEFI['RAM']['LOADER']) == loader and
            sha(bt.loader_pe(fd, bds.MENU)) == bds.MENU_SHA, 'Embedded FV readback failed')

    def inventory(blob):
        return [(name, sha(data)) for _, name, data in bt.fv_files(bt.compressed_volume(blob)[4], 8)[2]
                if name not in (UEFI['RAM']['LOADER'], bds.MENU, bds.BDS)]

    require(len(inventory(fd)) == 58 and inventory(fd) == inventory(old), 'Unrelated firmware modules changed')
    clock.check(kernel, chosen(tree), {'clock_reference': anchor}, rec)
    return fd, menu


def plan(args, bundle, members):
    addon, cache, graphics = pair(args.pair)
    original_line = tomllib.loads(members[MENU].decode('ascii'))['entry'][0]['args']
    options=json.loads(checked(args.release / 'bootargs.json'))
    bcl=options.get('prelink_bcl',False)
    compressed=options.get('prelink_ubwc',False)
    joint=options.get('joint',False)
    require(type(joint) is bool and joint==(sha(checked(args.pair/'pair.json')) in ports.VERSIONED_PAIRS),
            'Unpaired executable generation')
    board=options.get('board_smmu',False)
    require(type(board) is bool and type(compressed) is bool, 'Invalid scanout policy')
    require(type(bcl) is bool, 'Invalid prelink BCL selection')
    upstream=sha(checked(args.pair/'pair.json')) in lineage.CLIENTS
    command=checked(args.release / 'bootargs.txt').decode('ascii')
    if upstream:
        require(board and bcl and not joint and not compressed and 'upstream_gop' in options,
                'Mixed official and private presenter options')
        policy=lineage.GOP31['api']('sdr_boot/build.py')
        policy['check_line'](command,original_line)
    else:
        ARGS['check_line'](command, original_line, bcl=bcl, ubwc=compressed, board_smmu=board, joint=joint)
    kernel, roots, inputs = kernel_input(args.release, graphics, args.core)
    if upstream:
        entries=lineage.GOP31['api']('upstream_client/pair.py')['decode_addon'](addon)
        owner=lineage.display_profile(options['upstream_gop']['scan'],options['upstream_gop']['pair'])
        owner['check_consumers'](kernel,entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'][1])
    if bcl:
        ARGS['check_bcl_consumer'](kernel)
    if upstream:
        require(board and b'nx-dpu'+bytes(1) in kernel and
                b'NX769J backboardd SDR environment requested' not in kernel and
                b'NX769J service exit name=' in kernel,'Wrong native display profile')
    elif board:
        require(compressed and b'nx-dpu'+bytes(1) in kernel and
                b'NX769J backboardd SDR environment requested for nx-dpu=2' in kernel and
                b'NX769J backboardd SDR environment requested for dpu-scanout=2' not in kernel,
                'Missing paired NX display mode in the actual fileset')
    if compressed:
        import nx769j_metal_pair as pair_tools
        plugin=pair_tools.decode_addon(addon)[pair_tools.ADDON_PATH][1]
        require(bcl and all(token in plugin for token in (b'nx-ub=1',b'nx-ub=0',b'nx_ub_stage',b'nx-writer=1')) and
                b'NX769J PLUB confirmed=' in kernel and b'NX769J PLSTOP scanout=' in kernel and
                b'nx-clock'+bytes(1) in kernel, 'No paired UBWC client or clock consumer')
    anchor = json.loads(checked(args.rtc, RTC))
    tree = add_clock(members[TREE], kernel, anchor)
    carrier = tomllib.loads(checked(HERE / 'data/nx769j-xnup.toml').decode())['carrier']
    require(carrier['stock_vendor_boot_sha256'] == STOCK_VENDOR, 'Board vendor boot pin changed')
    old = bundle[FD_OFFSET:FD_OFFSET + (3 << 20)]
    fd, menu = firmware(args.core, args.release, old, kernel, tree, anchor)
    packed = sparse.pack(kernel)
    require(sparse.expand(packed) == kernel, 'Sparse fileset does not round-trip')
    changes = {KERNEL: packed, ADDON: addon, CACHE: cache, TREE: tree, MENU: menu, SEED: EMPTY}
    report = dict(target='nx769j', os_profile=lineage.PROFILE, target_partition='boot_a', header_version=4,
                  kernel_args=tomllib.loads(menu.decode('ascii'))['entry'][0]['args'],
                  payload_kernel_sha256=sha(kernel), kernel_sparse_sha256=sha(packed),
                  fd_sha256=sha(fd), clock_reference=anchor, rtc_slot_bytes=40, graphics=graphics,
                  root_pins=roots, native_link=inputs, data_blocks=4194304, data_first=119807744,
                  initrd=dict(bytes=len(EMPTY), logical_bytes=4096, extents=0, sha256=sha(EMPTY)),
                  changed_members=sorted(changes), members={**ORIGINAL, **hashes(changes)},
                  required_vendor_boot_a_sha256=STOCK_VENDOR, vendor_boot_included=False,
                  hardware_tested=False, offline_only=True)
    return changes, fd, report



def avb(tool, path):
    checked(tool, AVB)
    subprocess.run([sys.executable, '-B', tool, 'verify_image', '--image', path], check=True)


def verify_image(path, avbtool, before, expected, fd, report):
    image = checked(path)
    header, bundle, tail = BOOT['unpack_boot'](image)
    prior_header, prior_bundle, prior_tail = before
    require(header[:8] == prior_header[:8] and header[12:] == prior_header[12:] and tail == prior_tail,
            'Android v4 header or transport DTB changed')
    require(bundle[:FD_OFFSET] == prior_bundle[:FD_OFFSET] and
            bundle[FD_OFFSET:FD_OFFSET + len(fd)] == fd and
            bundle[FD_OFFSET + len(fd):FAT_OFFSET] == prior_bundle[FD_OFFSET + len(fd):FAT_OFFSET],
            'Boot entry or non-firmware bytes changed')
    raw = bundle[FAT_OFFSET:]
    require(sha(raw) == report['fat_sha256'], 'FAT allocation or directory metadata changed')
    _, _, free = layout(raw, clean=True)
    members = files(raw)
    require(hashes(members) == report['members'] and all(members[k] == v for k, v in expected.items()) and
            members[SEED] == EMPTY and sha(sparse.expand(members[KERNEL])) == report['payload_kernel_sha256'],
            'Candidate payload readback differs from current inputs')
    require(chosen(members[TREE])[clock.NAME] == clock.wire(report['clock_reference']),
            'Embedded RTC window differs')
    avb(avbtool, path)
    return {'output_sha256': sha(image), 'bundle_sha256_after': sha(bundle), 'bytes': len(image),
            'compressed_bytes': struct.unpack_from('<I', header, 8)[0], 'fat_free_bytes': len(free) * 1024,
            'transport_dtb_sha256': sha(tail), 'avb_verified': True}


def execute(args):
    checked(args.avbtool, AVB)
    header, bundle, tail, members = original(args.source)
    avb(args.avbtool, args.source)
    expected, fd, details = plan(args, bundle, members)
    replaced = replace_files(bundle[FAT_OFFSET:], expected)
    require(hashes(files(replaced)) == details['members'], 'FAT round-trip differs')
    details['source_sha256'] = SOURCE
    details['bundle_sha256_before'] = sha(bundle)
    details['fat_sha256'] = sha(replaced)
    dest = args.out / 'boot.img'
    receipt = args.out / 'repack.json'
    before = (header, bundle, tail)
    if args.verify_only:
        result = verify_image(dest, args.avbtool, before, expected, fd, details)
        require(json.loads(checked(receipt)) == {**details, **result}, 'Candidate receipt changed')
    else:
        require(not args.out.exists(), 'Use a fresh candidate directory')
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.out.parent, prefix='.fileset-') as tmp:
            work = Path(tmp) / 'candidate'
            work.mkdir()
            image = work / 'boot.img'

            def edit(prior, _):
                require(prior == bundle, 'Original boot image changed during preparation')
                return prior[:FAT_OFFSET] + replaced, {}

            envelope = BOOT['repack'](args.source, image, args.avbtool, None, edit, firmware=fd)
            result = verify_image(image, args.avbtool, before, expected, fd, details)
            require(all(envelope[k] == v for k, v in {**details, **result}.items() if k in envelope),
                    'Outer envelope differs from candidate verification')
            (work / receipt.name).write_text(json.dumps({**details, **result}, sort_keys=True, indent=2) + '\n')
            require(not args.out.exists(), 'Output appeared during candidate verification')
            work.rename(args.out)
    print(json.dumps(dict(image=str(dest), sha256=result['output_sha256'], bytes=result['bytes'],
                          kernel=details['payload_kernel_sha256'], fd=details['fd_sha256'],
                          fat_free=result['fat_free_bytes'], offline_only=True), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, required=True, help='Prepared UniXNU checkout')
    parser.add_argument('--release', type=Path, required=True, help='kernel.macho, kernel.json, bootargs.txt and uefi/')
    parser.add_argument('--out', type=Path, required=True, help='Fresh offline candidate directory')
    parser.add_argument('--source', type=Path, help='Unmodified R136 candidate boot.img')
    parser.add_argument('--pair', type=Path, help='Signed D94AP Metal pair directory')
    parser.add_argument('--rtc', type=Path, help='R385 RTC reference JSON')
    parser.add_argument('--avbtool', type=Path, help='Reviewed avbtool.py')
    parser.add_argument('--verify-only', action='store_true', help='Verify the existing boot.img and receipt')
    args = parser.parse_args()
    args.release = args.release.resolve()
    base = args.release.parents[1]
    args.source = args.source or base / 'r136-r103-ufs/candidate/boot.img'
    args.pair = args.pair or base / 'tb-new/metal/pair'
    args.rtc = args.rtc or base / 'r385-dpu/logs/rtc-refreshed.json'
    args.avbtool = args.avbtool or base / 'a-probe-20261211-002813/tools/avbtool.py'
    require(not args.out.is_symlink(), 'Expected a standalone output directory')
    args.out = args.out.resolve()
    require(args.out != args.source.resolve().parent and args.out != args.release,
            'Keep candidate, historic image and new kernel separate')
    execute(args)


if __name__ == '__main__':
    main()
