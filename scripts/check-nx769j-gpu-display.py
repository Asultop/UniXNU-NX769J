#!/usr/bin/env python3
"""Audit the D94AP collection and the selected arm64e kernel without device I/O."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import sys
import tomllib

DEVICE = Path(__file__).resolve().parents[1]
PROFILE = DEVICE / 'os-profiles/ios-27.0.1-24A446/profile.toml'


def require(value, why):
    if not value:
        raise ValueError(why)


def check_iig_dispatch(names):
    # Both Create and Set take an OSString and an OSDictionary. The
    # portable generator must provide a typed receiver for each handler.
    handlers = {name for name in names
                if name.startswith('__ZZN9IOService9_Dispatch')
                and '__invokeIJP8OSStringP12OSDictionaryEE' in name}
    require(len(handlers) >= 2, 'Missing typed IOService notification handlers. Rebuild DriverKit IIG objects.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tree', required=True, type=Path)
    ap.add_argument('--kernelcache', required=True, type=Path)
    ap.add_argument('--nm', default='llvm-nm')
    ap.add_argument('--fileset-dir', type=Path, help='Verify kernel.macho and kernel.json together')
    options = ap.parse_args()
    tree = options.tree.resolve()
    sys.path.insert(0, str(tree / 'kits/XnuPrelink'))
    from kc_image import Image
    from fileset_emit import dependency_closure
    from fileset_layout import Layout
    plan = tomllib.loads(PROFILE.read_text())['kernel']['prelink']
    raw = options.kernelcache.read_bytes()
    require(sha256(raw).hexdigest() == plan['kernelcache_sha256'], 'Wrong D94AP kernelcache')
    kc = Image(raw)
    closure = dependency_closure(kc, plan['roots'])
    require(sha256(json.dumps(sorted(closure)).encode()).hexdigest() ==
            '0da97b14ca2480a6a6286f9f8eb36cb8b893c10ab872e44449f052b714d1b1c5',
            'Expected the complete 55-entry D94AP closure')
    owners = {'com.apple.iokit.' + name for name in
              ('IOGPUFamily', 'IOSurface', 'IOHIDFamily', 'IOMobileGraphicsFamily')}
    require(owners <= closure, 'Missing D94AP driver dependencies')
    blocks = [
        (0xfffffff00a04e610, 240, '68666a4852e320c9950bac97f7b786cc8d6fc7ed882dfd3e3bb322526d521f4f'),
        (0xfffffff00a0533fc, 40, 'c16034f358b931cfd661734bf49a5e01ba2279cd7319ef4f652dc88088967feb'),
        (0xfffffff0082984a0, 168*8, 'faf32d0a21835bcbf9af7baf0b4519bd64780fe56c5ec19a0429de30514bb3da'),
        (0xfffffff00a335748, 0x660, 'af5b9855ffab562ee81325e51ba57c5dc2930128d696e78841eb4559d1a00592'),
    ]
    for va, size, digest in blocks:
        at = kc.offset(va, size)
        require(sha256(raw[at:at+size]).hexdigest() == digest, f'D94AP ABI drift at {va:#x}')
    report = json.loads((tree / 'build/native-legacy-display/build-report.json').read_text())
    require(report['kernelcache_sha256'] == plan['kernelcache_sha256'], 'Wrong display build')
    require(report['accelerator_bindings'] == {
        '__ZN15IOAcceleratorESC2EPK11OSMetaClass': '0xfffffff00a04e610',
        '__ZN15IOAcceleratorESD2Ev': '0xfffffff00a04e680',
        '__ZN15IOAcceleratorES10gMetaClassE': '0xfffffff00b952818',
    }, 'Unexpected IOAcceleratorES imports')
    for key, va in zip(('offset', 'size', 'width', 'height', 'stride', 'element'),
                       (0xa335748, 0xa335814, 0xa3358e0, 0xa3359ac, 0xa335c10, 0xa335cdc)):
        require(int(report['bindings']['_native_legacy_surface_plane_' + key], 16) ==
                0xfffffff000000000 + va, f'Wrong IOSurface {key}')
    kernel = tree / plan['kernel']
    native = Image(kernel.read_bytes())
    require(struct.unpack_from('<4I', native.data) == (0xfeedfacf, 0x100000c, 0xc0000002, 2),
            'Wrong native kernel format')
    missing = subprocess.check_output([options.nm, '-u', kernel], text=True).strip()
    require(not missing, f'Unresolved native symbols {missing}')
    names = {name for values in native.symbols().values() for name in values}
    check_iig_dispatch(names)
    required = {'_sheng_gpu_power_probe', '_native_gpu_metal_stage', '_native_adreno_publish',
                '_native_gpu_dcvs', '_native_adreno_accelerator_allocate', '_native_pmap_user_mappings',
                '_iokit_physical_descriptor_close_notify', '_nx769j_dpu10_backend_probe',
                '_nx769j_display_dpu_checked_leaves', '_qcom_dsi_backlight_set_level',
                '_native_dpu_ubwc_ready', '_sheng_dpu_vblank_arm'}
    required.update({'_nx769j_ifnet_set_xflag29', '_nx769j_os_log_coprocessor_with_log',
                     '_nx769j_log_rtb_metric', '___llvm_profile_get_size_for_buffer_internal',
                     '___llvm_profile_write_buffer_internal'})
    require(required <= names, f'Missing providers {sorted(required - names)}')
    require('_nx769j_gpu_start' not in names, 'Old GPU path present')
    require('_boot_progress_poll' in names and '_nx769j_verified_root_polls' in names,
            'Missing source storage progress observer')
    for name in ('__sdt', '__sdt_cstring', '__assert'):
        sections = [s for s in native.sections if s['name'] == name]
        require(len(sections) == 1 and sections[0]['segment'] == '__TEXT' and sections[0]['size'],
                f'Wrong D94AP section placement for {name}')
    print(f'Native SHA256 {sha256(native.data).hexdigest()}, 0 undefined, {len(required)} providers')
    print(f'D94AP ABI OK, {len(closure)} selected dependencies, {len(native.fixups())} native fixups')
    layout = Layout(kc, native, closure, page_size=16384)
    print(f"Layout OK, __DATA_CONST span {layout.span('__DATA_CONST'):#x}")

    if options.fileset_dir:
        audit_fileset(options.fileset_dir, closure, native, plan, kc)


def audit_fileset(directory, closure, native, plan, kc):
    from fileset_emit import prelink_info
    from kc_image import Image
    info = json.loads((directory / 'kernel.json').read_text())
    raw = (directory / 'kernel.macho').read_bytes()
    require(info['candidate_written'] is True and info['candidate_bytes'] == len(raw)
            and info['candidate_sha256'] == sha256(raw).hexdigest(), 'Wrong Fileset bytes')
    require(info['inputs']['native_sha256'] == sha256(native.data).hexdigest()
            and info['inputs']['kernelcache_sha256'] == plan['kernelcache_sha256'],
            'Fileset input mismatch')
    require(info['page_size'] == 16384 and info['mapping_complete'] is True
            and info['allow_missing'] is False and info['missing'] == {} and info['stubbed'] == {},
            'Incomplete Fileset mapping')
    require(struct.unpack_from('<4I', raw) == (0xfeedfacf, 0x100000c, 0xc0000002, 12),
            'Expected arm64e MH_FILESET')
    image = Image(raw)
    entries = image.entries
    records = prelink_info(image)[1]['_PrelinkInfoDictionary']
    metadata = {row['CFBundleIdentifier']: row for row in records}
    require(len(records) == len(closure) and set(metadata) == closure, 'Wrong prelink metadata')
    codeless = closure - kc.entries.keys()
    kpis = {name for name in closure if name.startswith('com.apple.kpi.')}
    properties = 'com.apple.driver.usb.AppleUSBHostPlatformProperties'
    require(codeless == kpis | {properties} and metadata[properties].get('_CodelessKextBundlePath'),
            'Unexpected metadata-only bundle')
    require(set(info['closure']) == closure and set(entries) == (closure & kc.entries.keys()) | {'com.apple.kernel'},
            'Unexpected Fileset entries')
    for name, (_, offset) in entries.items():
        require(raw[offset:offset+4] == b'\xcf\xfa\xed\xfe', f'Invalid Mach-O entry {name}')
    stats = info['statistics']
    require(stats['native_chain_sites'] == len(native.fixups())
            and stats['native_original_branches_rebound'] == len(info['native_original_branches']),
            'Incomplete native relocations')
    print(f"Fileset {len(entries)-1} modules, {len(kpis)} KPIs, 1 properties bundle, 0 missing, 0 stubs, "
          f"runtime qualified={info['runtime_qualified']}")


if __name__ == '__main__':
    main()
