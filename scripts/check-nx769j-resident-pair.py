#!/usr/bin/env python3
"""Read back the split 24A446 pair, including Android and XNU payload boundaries."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import tomllib
from pyfatfs.PyFatFS import PyFatFS

HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE / 'build-nx769j-resident-image.py'))
require = BUILD['require']
sha = BUILD['SHA']


def check(folder, stock, core, hfs_seed=None, hfs_mode=None, app_namespace='bind', *, single_fv_menu=False):
    sys.path.insert(0, str(core / 'scripts'))
    from unixnu import boot_template, vendor_boot
    record = json.loads((folder / 'manifest.json').read_bytes())
    BUILD['check_namespace_record'](record['inputs'], app_namespace, record, record['loader'])
    vendor = record['vendor_boot_a']
    require(record.get('carrier') == 'vendor_boot_a' and
            record.get('boot_fat_role') == 'menu-only' and
            record.get('boot_fat_bytes') == 64 << 20 and
            record.get('boot_fat_files') == [BUILD['MENU']] and
            'NX769J.XNUP' in record.get('boot_fat_forbidden', []),
            'resident carrier contract missing')
    require(vendor.get('carrier') == 'vendor_boot_a' and
            vendor.get('partition_bytes') == 96 << 20 and
            vendor.get('payload_limit') >= vendor.get('xnup_bytes', 0) and
            vendor.get('payload_headroom') == vendor['payload_limit'] - vendor['xnup_bytes'] and
            {'kernel', 'devicetree', 'cmdline', 'ramdisk', 'gpuaddon', 'trustcache'} <=
            set(vendor.get('payload_entries', [])), 'vendor payload contract missing')
    pinned = tomllib.loads((HERE / 'data/nx769j-xnup.toml').read_text())['carrier']
    for path, expected in [(stock, pinned['stock_vendor_boot_sha256']),
                           (folder / 'boot.img', record['output_sha256']),
                           (folder / 'vendor_boot.img', vendor['output_sha256'])]:
        with path.open('rb') as f:
            require(path.stat().st_size == 96 << 20 and hashlib.file_digest(f, 'sha256').hexdigest() == expected,
                    'wrong partition image ' + path.name)
    _, bundle, _ = BUILD['BOOT']['unpack_boot']((folder / 'boot.img').read_bytes(), fat_bytes=64 << 20)
    require(len(bundle) == BUILD['BOOT']['FAT_OFFSET'] + BUILD['BOOT_FAT_BYTES'] and
            struct.unpack_from('<Q', bundle, 16)[0] == len(bundle),
            'Linux Image size')
    entry_slot = bundle[0x2801000:0x2810000]
    BUILD['BOOT']['verify_dual_entry'](entry_slot)
    require(bool(record.get('dual_entry_sha256')), 'missing dual_entry_sha256 in manifest')
    fd = bundle[0x28200c0:0x2b200c0]
    require(sha(fd) == record['fd_sha256'], 'FD mismatch')
    fw = record['firmware_replacement']
    import nx769j_bds as bds
    bds.verify(boot_template, fd, fw, single_fv_menu)
    require(sha(boot_template.loader_pe(fd, fw['loader_guid'])) == record['loader_sha256'] and
            sha(boot_template.loader_pe(fd, fw['menu']['loader_guid'])) == fw['menu_sha256'] and
            record['loader']['payload_source'] == 'vendor_boot_a', 'wrong FV menu or loader')
    with tempfile.TemporaryDirectory() as tmp:
        fat = Path(tmp) / 'menu.fat'
        fat.write_bytes(bundle[BUILD['BOOT']['FAT_OFFSET']:])
        with PyFatFS(str(fat), read_only=True) as fs:
            require(list(fs.walk.files()) == [BUILD['MENU']], 'unexpected FAT payload')
            cfg = tomllib.loads(fs.readbytes(BUILD['MENU']).decode())
            if single_fv_menu:
                require(cfg['boot'] == bds.SELECTOR, 'power menu selection or timeout changed')
            require(cfg['boot']['default'] == 'xnu' and cfg['entry'][0]['type'] == 'xnu' and
                    [e['action'] for e in cfg['entry'][1:]] ==
                    ['boot-android', 'boot-recovery', 'edl', 'fastboot', 'shutdown'], 'menu actions')
    old = vendor_boot.parse(stock.read_bytes())
    new = vendor_boot.parse((folder / 'vendor_boot.img').read_bytes())
    data = new['ramdisk']
    end = 8 + struct.unpack_from('<I', data, 4)[0]
    require(end == vendor['xnup_bytes'] and not end % 8 and data[end:] == old['ramdisk'] and
            new['dtb'] == old['dtb'] and new['bootconfig'] == old['bootconfig'] and
            new['table'][8:] == old['table'][8:], 'Android handoff')
    payload = data[:end]
    require(sha(payload) == record['xnup_sha256'] == vendor['xnup_sha256'], 'XNUP hash')
    items = {e['name']: payload[e['offset']:e['offset'] + e['size']]
             for e in BUILD['XNUP']['parse'](payload)['entries']}
    require(set(items) == set(vendor['payload_entries']) and
            {'kernel', 'devicetree', 'cmdline', 'ramdisk', 'gpuaddon', 'trustcache'} <= set(items) and
            {k: sha(v) for k, v in items.items()} == record['inputs']['members'], 'member mismatch')
    kernel = items['kernel']
    BUILD['check_namespace_inputs'](items, record['inputs'], record['loader'], app_namespace)
    BUILD['check_hfs_mode'](kernel, hfs_mode, hfs_seed is not None)
    require(record['inputs'].get('hfs_mode') == hfs_mode, 'HFSX manifest mode mismatch')
    command = items['cmdline']
    fields = command.rstrip(b'\0').decode().split()
    delta = record['inputs'].get('display_delta', False)
    writer = record['inputs'].get('display_writer', False)
    irq = record['inputs'].get('cp_irq', False)
    store = record['inputs'].get('linear_store', False)
    ubwc = record['inputs'].get('tb_ubwc', False)
    suffix = BUILD['graphics_suffix'](delta, writer, irq, store, ubwc)
    BUILD['check_graphics_options'](kernel, command.rstrip(b'\0').decode(),
                                    record['inputs'].get('metal_profile'), delta, writer, irq, store, ubwc)
    bringup = [field.split('=', 1)[1] for field in fields if field.startswith('nx769j-bringup=')]
    require(len(bringup) == 1, 'bring-up profile mismatch')
    checks=fields.count('nx769j-memory-check=1')
    require(checks<=1,'duplicate memory diagnostic')
    smp=fields.count('smp=1')
    require(smp<=1,'duplicate SMP flag')
    caps=[x.split('=',1)[1] for x in fields if x.startswith('nx769j-epss-cap-khz=')]
    require(len(caps)<=1,'duplicate EPSS cap')
    cap=int(caps[0]) if caps else 0
    serial=fields.count('apfs_par=1')
    require(serial<=1,'duplicate APFS worker override')
    pmic=fields.count('nx769j-pmic-ro=1')
    require(pmic<=1,'duplicate PMIC survey')
    lease=fields.count('nx769j-lease-probe=1')
    require(lease<=1,'duplicate lease probe')
    compressor=[x.split('=',1)[1] for x in fields if x.startswith('vm_compression_limit=')]
    require(len(compressor)==1,'missing or duplicate compressor budget')
    compressor_pages=int(compressor[0])
    expected=BUILD['resident_command'](bringup[0],bool(checks),bool(smp),cap,bool(lease),compressor_pages,bool(pmic),bool(serial))
    if record['inputs'].get('gpu_display_vote', False):
        expected = expected.replace('nx769j-gpu-display-vote=0', 'nx769j-gpu-display-vote=1')
    walk = record['inputs'].get('gpu_bo_walk', 0)
    if walk:
        expected = expected.replace(' nx769j-gpu-display-vote=1', f' nx769j-gpu-display-vote=1 nx-bo-walk={walk}')
    if record['inputs'].get('plain_clock', False):
        require(hfs_seed is not None and app_namespace == 'alias', 'unexpected clock profile')
        expected += ' nx769j-plain-clock=1'
    if record['inputs'].get('calendar_cache', False):
        require(hfs_seed is not None and app_namespace == 'alias' and hfs_mode == 'shadow', 'unexpected calendar cache profile')
        expected += ' nx769j-calendar=1'
    if record['inputs'].get('widget_ls_shadow', False):
        require(hfs_seed is not None and app_namespace == 'alias' and hfs_mode == 'shadow', 'unexpected widget LS profile')
        expected += ' nx-widget-ls=2' if record['inputs'].get('widget_refresh') else ' nx-widget-ls=1'
    if record['inputs'].get('widget_ls_persist', False):
        require(hfs_seed is not None and app_namespace == 'alias' and hfs_mode == 'persistent-16g' and
                record['inputs'].get('root_identity') == 3, 'unexpected physical widget repair profile')
        expected += ' nx-widget-repair=1'
    end_adt,adt=BUILD['parse_node'](items['devicetree'],0)
    chosen,=[n for n in adt['children'] if n['name']=='chosen']
    BUILD['clock'].check(kernel, chosen['props'], record['inputs'], record['loader'])
    BUILD['check_adsp_member'](items, chosen, record['inputs'], (folder/'loader.efi').read_bytes())
    BUILD['check_auto_fan'](kernel, hfs_mode, record['inputs'].get('local_power_estimate',False),
                            record['inputs'].get('fan_auto',False),record['inputs'].get('fan_pulse',False),
                            (folder/'loader.efi').read_bytes())
    require(record['inputs'].get('fan_auto',False) is record['loader'].get('fan_auto',False),
            'observer fan receipt mismatch')
    BUILD['check_local_power'](kernel, fields, hfs_mode, record['inputs'].get('local_power_estimate', False))
    BUILD['check_fan_pulse'](kernel, hfs_mode, record['inputs'].get('local_power_estimate', False),
                             record['inputs'].get('fan_pulse', False))
    require(end_adt==len(items['devicetree']) and chosen['props']['ephemeral-storage']==
            struct.pack('<I',int(hfs_seed is None)), 'ADT Data lifetime mismatch')
    if hfs_seed is not None:
        expected=BUILD['hfs_command'](expected+' nx-owner-disk=1',kernel,hfs_seed,hfs_mode,
                                      record['inputs'].get('shadow_grow',False))
        if record['inputs'].get('air_capture') is True:
            expected += ' nx-air=1'
        if record['inputs'].get('air_seed') is True:
            expected += ' nx-air=2'
        expected += suffix
        storage='ShengUfs verified roots, separate journaled HFSX /dev/nxvar on /private/var'
        require(command==expected.encode()+b'\0' and record['inputs']['command']==expected and
                record['inputs']['storage']==storage, 'HFSX seed binding mismatch')
    else:
        profiles = [mode for mode, value in [('off', b''), ('ro', b' nx-owner-disk=1'), ('rw', b' nx-owner-disk=2')]
                    if command == expected.encode() + value + suffix.encode() + b'\0']
        require(command == record['inputs']['command'].encode() + b'\0', 'storage command mismatch')
        require(len(profiles) == 1 and BUILD['storage_profile'](profiles[0], kernel, bringup[0],bool(checks),bool(smp),cap,bool(lease),compressor_pages,bool(pmic),bool(serial)) ==
                (record['inputs']['command'].removesuffix(suffix), record['inputs']['storage']), 'storage mode mismatch')
    require(struct.unpack_from('<I', kernel, 12)[0] == 2 and kernel == (folder / 'kernel.macho').read_bytes(),
            'native XNU mismatch')
    BUILD['verify_graphics_record'](kernel,items,record['inputs'])
    require(BUILD['verify_root_inputs'](kernel) == record['inputs']['root_pins'], 'kernel binding mismatch')
    print(f'Checked split carrier, dual-boot entry, six menu entries, {end} XNUP bytes, Android suffix and D94AP policies')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('folder', 'stock', 'core'):
        cli.add_argument('--' + name, required=True, type=Path)
    cli.add_argument('--hfs-seed', type=Path, help='require the exact journaled volume identity')
    cli.add_argument('--hfs-mode', choices=BUILD['HFS_MODES'], help='require the expected HFSX policy')
    cli.add_argument('--single-fv-menu', action='store_true', help='require the reviewed BDS and eight-second selector')
    cli.add_argument('--app-namespace', choices=BUILD['APP_NAMESPACES'], default='bind',
                     help='require the expected application namespace in the embedded kernel')
    args = cli.parse_args()
    check(args.folder, args.stock, args.core, args.hfs_seed, args.hfs_mode, args.app_namespace,
          single_fv_menu=args.single_fv_menu)
