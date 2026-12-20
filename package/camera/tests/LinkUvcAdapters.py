#!/usr/bin/env python3
"""Relink all packet layout consumers and RTBuddy adapters in a private D94AP image."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib

from CheckUvcKernel import ROOT, OUT, WORK, HOST, KC_HASH, digest, require, check_branches, check_native
from RecoverUvcImports import FIXTURE, verify_map

HERE = Path(__file__).resolve().parent
PATCHES = ('Skywalk.patch', 'LogCoprocessor.patch', 'Metric.patch')
FILES = ('bsd/skywalk/packet/packet_kern.c', 'bsd/skywalk/packet/packet_var.h',
         'bsd/net/kpi_interface.c', 'libkern/os/log.c')
RESOLUTION = {
    'com.apple.iokit.IOSkywalkFamily': {
        '0xfffffff00b2400dc': '_kern_packet_set_fpd_sequence_number',
        '0xfffffff00b2400f8': '_kern_packet_set_fpd_context_id',
        '0xfffffff00b240118': '_kern_packet_set_fpd_command',
        '0xfffffff00ae7bec8': '_nx769j_ifnet_set_xflag29',
    },
    'com.apple.driver.RTBuddy': {
        '0xfffffff00b2968f4': '_nx769j_os_log_coprocessor_with_log',
        '0xfffffff00b298e34': '_nx769j_log_rtb_metric',
    },
}
SITES = {
    '0xfffffff00b2400dc': 0xfffffff0083117c0,
    '0xfffffff00b2400f8': 0xfffffff0083117b8,
    '0xfffffff00b240118': 0xfffffff0083117b0,
    '0xfffffff00ae7bec8': 0xfffffff0083113d0,
    '0xfffffff00b2968f4': 0xfffffff0083bd090,
    '0xfffffff00b298e34': 0xfffffff0083bd0a0,
}


def stable_compile_paths(command, tree):
    """Keep source paths and cstrings independent of the private build root."""
    root = Path(tree)
    if not root.is_absolute():
        raise ValueError('private build root must be absolute')
    return [*command, f'-ffile-prefix-map={root}=/unixnu']


def check_output(tree, dest, audit, bindings):
    """Read actual chained pointers from the emitted file, including authentication fields."""
    sys.path.insert(0, str(tree / 'kits/XnuPrelink'))
    from kc_image import Image
    from fileset_names import external_definitions
    output = dest / 'adapters.macho'
    report = json.loads(output.with_suffix('.json').read_bytes())
    pairing = json.loads(output.with_suffix('.map.json').read_bytes())
    compiled = json.loads((dest / 'compile.json').read_bytes())
    donor = Path(report['kernelcache'])
    linked = dest / 'adapters.native'
    require(report['inputs'] == pairing['inputs'] and digest(donor) == KC_HASH ==
            report['inputs']['kernelcache_sha256'] and digest(linked) == compiled['native'] ==
            report['inputs']['native_sha256'], 'Mismatched link inputs')
    require(compiled['patches'] == {n: digest(HERE / n) for n in PATCHES}, 'Source patch drift')
    require(audit['closure'] == report['closure'] and not report['stubbed'] and
            not report['allow_missing'] and not report['missing'] and report['mapping_complete'] and
            report['candidate_written'] and digest(output) == report['candidate_sha256'], 'Incomplete camera link')
    require(int(report['collection_slide'], 0) == 0, 'Unexpected collection slide')
    check_branches(report, bindings)
    original, emitted, native = Image(donor.read_bytes()), Image(output.read_bytes()), Image(linked.read_bytes())
    kernel = Image(emitted.data, emitted.entries['com.apple.kernel'][1])
    before, after = original.fixups(), emitted.fixups()
    names = {k: v for group in RESOLUTION.values() for k, v in group.items()}
    symbols = external_definitions(native)
    verify_map(pairing, {**audit['recovered'], **names}, symbols)
    if 'wifi_archive' in compiled:
        require({'_nw_wifi_start', '_nw_wifi_control_attach', '_nw_wifi_irq_pending',
                 '_sheng_wcn_power_get', '_sheng_wcn_power_put'} <= symbols.keys(),
                'Wireless providers missing from the native kernel')

    def placed_address(va):
        segment, = (s for s in native.segments if s['va'] <= va < s['va'] + s['size'])
        placed, = (s for s in kernel.segments if s['name'] == segment['name'])
        offset = va - segment['va']
        require(offset < placed['size'], f'Section truncated at {va:#x}')
        return placed['va'] + offset

    late_auth = (1, 0, 0x4a27, 0)  # arm64e kernel void (*)(void)
    if '_nx769j_camera_late' in symbols:
        slot = symbols['_nx769j_camera_late']
        handler = symbols['_opd2404_camera_start']
        require(native.fixups().get(slot) == (handler, *late_auth) and
                after.get(placed_address(slot)) == (placed_address(handler), *late_auth),
                'Missing, redirected or unauthenticated late camera callback')
        print('Camera callback', hex(placed_address(slot)), '->', hex(placed_address(handler)))
    if 'wifi_archive' in compiled:
        # Prove that the move preserved data, permissions, target addresses
        # and the complete pointer authentication fields in the emitted image.
        fixups = native.fixups()
        slot, handler = symbols['_nx769j_wifi_late'], symbols['_nx769j_wifi_start']
        require(fixups.get(slot) == (handler, *late_auth) and
                after.get(placed_address(slot)) == (placed_address(handler), *late_auth),
                'Missing, redirected or unauthenticated wireless callback')
        print('Wi-Fi callback', hex(placed_address(slot)), '->', hex(placed_address(handler)))
        # OSRuntimeInitializeCPP walks __mod_init_func in every native
        # segment. Require the network classes to be registered exactly once.
        table = subprocess.check_output(['llvm-nm', linked], text=True)
        ctor, = (int(row.split()[0], 16) for row in table.splitlines()
                 if row.endswith(' __GLOBAL__sub_I_WifiNet.cpp'))
        entry, = (at for at, (target, *_) in fixups.items() if target == ctor)
        for im, va in ((native, entry), (kernel, placed_address(entry))):
            section, = (s for s in im.sections if s['name'] == '__mod_init_func'
                        and s['va'] <= va and va + 8 <= s['va'] + s['size'])
            require(not (va - section['va']) % 8, 'Misaligned network constructor')
        require(after[placed_address(entry)] == (placed_address(ctor), *fixups[entry][1:]),
                'Network class initializer changed in the fileset')
        print('Network initializer', hex(placed_address(entry)), '->', hex(placed_address(ctor)))
        for name, container, prot in (('__NXWIFI_RO', '__PRELINK_TEXT', 1), ('__NXWIFI_RW', '__DATA', 3)):
            source, = (s for s in native.segments if s['name'] == name)
            placed, = (s for s in kernel.segments if s['name'] == name)
            root, = (s for s in emitted.segments if s['name'] == container)
            require(root['va'] <= placed['va'] and placed['va'] + placed['size'] <= root['va'] + root['size']
                    and source['size'] == placed['size'] and placed_address(source['va']) == placed['va'],
                    f'Missing wireless range {name}')
            for im, seg in ((native, source), (kernel, placed), (emitted, root)):
                require(struct.unpack_from('<II', im.data, seg['command_offset'] + 56) == (prot, prot),
                        f'Wireless mapping protection changed in {name}')
            raw = bytearray(native.read(source['va'], source['filesize'])).ljust(source['size'], b'\0')
            final = bytearray(emitted.read(placed['va'], placed['size']))
            expected = set()
            for site, (target, *auth) in fixups.items():
                off = site - source['va']
                if not 0 <= off < source['size']:
                    continue
                at = placed['va'] + off
                require(off + 8 <= source['size'] and after[at] == (placed_address(target), *auth),
                        f'Wrong wireless relocation {at:#x}')
                expected.add(at)
                raw[off:off+8] = final[off:off+8] = bytes(8)
            require(final == raw and expected == {a for a in after if placed['va'] <= a < placed['va'] + placed['size']},
                    f'Wireless bytes or fixups differ in {name}')
            print(name, hex(placed['va']), 'bytes', len(raw), 'fixups', len(expected))
    slots = {int(site, 16): (item['original'], owner) for item in json.loads(FIXTURE.read_bytes())
             for site, owner in item['sites'].items()}
    slots.update({SITES[key]: (key, owner) for owner, group in RESOLUTION.items() for key in group})
    require(len(slots) == 61, 'Unexpected number of import slots')
    for site, (key, owner) in slots.items():
        entry = Image(emitted.data, emitted.entries[owner][1])
        require(any(lo <= site and site + 8 <= hi for lo, hi in entry.mapped()) and
                before[site][0] == int(key, 16), f'Wrong original slot {site:#x}')
        item = pairing['functions'].get(key) or pairing['data'][key]
        va = int(item['native'], 16)
        require(after[site] == (placed_address(va), *before[site][1:]),
                f'Wrong emitted address or authentication fields at {site:#x}')
    print('Verified 61 emitted imports, 215 USB branches and kernel', report['candidate_sha256'])


def rebuild(tree, obj, temp, jobs):
    source = tree / '.cache/xnu-work'
    roots = []
    for path in FILES:
        new = temp / path
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / path, new)
        roots.append({'type': 'file', 'name': str(source / path), 'external-contents': str(new)})
    for name in PATCHES:
        subprocess.run(['git', 'apply', HERE / name], cwd=temp, check=True,
                       env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(temp.parent)})
    # On upstream clang the IIG fallback aliases a signed C++ member
    # pointer as a C callback. Their arm64e discriminators differ. Emit a
    # handler-typed thunk and keep the original C++ dispatch semantics.
    iig_objects = set()
    for generated in (obj / 'iokit/DEVELOPMENT/DriverKit').glob('*.iig.cpp'):
        src = generated.read_text()
        if 'SimpleMemberFunctionCast(' not in src:
            continue
        anchor = '#if __has_builtin(__builtin_load_member_function_pointer)'
        require(src.count(anchor) == 1, f'Unexpected IIG dispatch macro in {generated}')
        thunk = '''#if defined(__arm64e__) && __has_feature(ptrauth_calls)
#define SimpleMemberFunctionCast(cfnty, self, func) static_cast<cfnty>([](auto *receiver, auto... args) { return (static_cast<__typeof__(self) *>(receiver)->*func)(args...); })
#elif __has_builtin(__builtin_load_member_function_pointer)'''
        new = temp / generated.name
        new.write_text(src.replace(anchor, thunk))
        roots.append({'type': 'file', 'name': str(generated), 'external-contents': str(new)})
        iig_objects.add(generated.with_suffix('.cpo').name)
    require('IOService.iig.cpo' in iig_objects, 'Missing IOService dispatch source')
    overlay = temp / 'overlay.json'
    overlay.write_text(json.dumps({'version': 0, 'use-external-names': False, 'roots': roots}))
    original = list(map(Path, (obj / 'link.filelist').read_text().splitlines()))
    require(len(set(original)) == len(original) and all(f.is_file() for f in original), 'Unexpected link list')
    replacements = {}
    block_objects = set()
    for path in original:
        dep = path.with_suffix('.cpd' if path.suffix == '.cpo' else '.d')
        require(dep.is_file(), f'Missing dependency record for {path}')
        # Apple 24A446 signs the descriptor at block+24, including the one
        # passed to OSAction::SetAbortedHandler. Recompile the block runtime,
        # its inline consumers and all native block literal producers together.
        dependencies = dep.read_text()
        raw = path.read_bytes()
        if ('Block_private.h' in dependencies or b'__NSConcreteStackBlock' in raw or
                b'__NSConcreteGlobalBlock' in raw or b'___block_descriptor_' in raw):
            block_objects.add(path)
        if path in block_objects or path.name in iig_objects or 'packet_var.h' in dependencies or path.name in ('kpi_interface.o', 'log.o'):
            replacements[path] = temp / 'objects' / path.relative_to(obj)
    require(any(p.name == 'runtime.cpo' for p in block_objects), 'Missing libclosure runtime')
    require({'packet_kern.o', 'dlil.o', 'kpi_interface.o', 'log.o', 'pbufpool_kern.o'} <=
            {p.name for p in replacements}, 'Incomplete packet header dependency graph')
    check_object = runpy.run_path(str(tree / 'scripts/kernel_target.py'))['check_object']

    def compile_one(path):
        recipe = json.loads(Path(str(path) + '.json').read_text().strip().rstrip(','))
        command = recipe['arguments']
        result = replacements[path]
        require('-c' in command and command.count('-o') == 1 and
                Path(recipe['directory']) / command[command.index('-o') + 1] == path and
                not any(a.startswith(('-M', '-serialize', '--serialize', '-save-temps')) for a in command),
                f'Unexpected side outputs for {path}')
        result.parent.mkdir(parents=True, exist_ok=True)
        command[command.index('-o') + 1] = str(result)
        if path in block_objects or path.name in iig_objects:
            command.extend(['-Xclang', '-fptrauth-block-descriptor-pointers'])
        command.extend(['-ivfsoverlay', str(overlay), '-MD', '-MF', str(result) + '.d'])
        completed = subprocess.run(stable_compile_paths(command, tree), cwd=recipe['directory'],
                                   capture_output=True, text=True)
        require(not completed.returncode, f'{path}\n{completed.stderr[-1600:]}')
        check_object(result.read_bytes(), result.name)
        if path.name in iig_objects:
            require('-fptrauth-function-pointer-type-discrimination' in command, 'Untyped IIG compile record')
        elif path not in block_objects and path.name not in ('log.o', 'kpi_interface.o'):
            require('packet_var.h' in Path(str(result) + '.d').read_text(), f'Lost packet dependency {path}')
        return str(path.relative_to(obj)), digest(result)

    print('Private recompilation', len(replacements), 'of', len(original), flush=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        hashes = dict(pool.map(compile_one, replacements))
    listing = temp / 'link.filelist'
    listing.write_text(''.join(str(replacements.get(path, path)) + '\n' for path in original))
    return listing, hashes


def link(tree, obj, listing, archive, dest, temp, wifi=None):
    flags = shlex.split((obj / '.LDFLAGS').read_text().rstrip('\0'))
    tool_bin = Path(flags[0]).parent
    require((tool_bin / 'ld').is_file(), 'Expected the Mach-O toolchain next to the link driver')
    os.environ['PATH'] = str(tool_bin) + os.pathsep + os.environ['PATH']
    libs = shlex.split(next(obj.glob('*.link/*.linkarchives')).read_text())
    require('-Wl,-kernel' in flags and '-miphoneos-version-min=27.0' in flags and
            '-o' not in flags + libs, 'Unexpected kernel command')
    control = temp / 'control.native'
    native = dest / 'adapters.native'
    if wifi:
        # Move only this archive's data. Both new mappings retain their
        # original access rights and live for the full kernel lifetime.
        combined = temp / 'wireless.o'
        command = [tool_bin / 'ld', '-r', '-arch', 'arm64e', '-platform_version', 'ios',
                   '27.0', '27.0', '-all_load']
        for seg, sections, target in (('__TEXT', ('__cstring', '__const'), '__NXWIFI_RO'),
                                      ('__DATA', ('__data', '__bss', '__common'), '__NXWIFI_RW')):
            for section in sections:
                command.extend(['-rename_section', seg, section, target, section])
        subprocess.run([*command, '-o', combined, wifi], check=True, cwd=temp)
        flags.extend(['-Wl,-segprot,__NXWIFI_RO,r--,r--', '-Wl,-segprot,__NXWIFI_RW,rw-,rw-'])
    for output in (control, native):
        command = flags.copy()
        if output == native:
            command.append('-Wl,-rename_section,__DATA_CONST,__assert,__TEXT,__assert')
        command.extend(['-filelist', listing, obj / 'version.o', obj / 'lastkerneldataconst.o',
                        obj / 'lastkernelconstructor.o', '-o', output, *libs, f'-Wl,-force_load,{archive}'])
        if wifi:
            command.append(combined)
        subprocess.run(command, cwd=temp, check=True)
        for tool in ('patch-macho-kernel-subtype.py', 'seal-source-crypto-kernel.py'):
            subprocess.run([sys.executable, tree / 'scripts' / tool, output], cwd=temp, check=True)
    return control, native


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--wifi', type=Path, help='private NX769J Wi-Fi archive directory')
    parser.add_argument('-j', type=int, default=8)
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    tree, dest = args.tree.resolve(), args.out.resolve()
    require('NX769J_CAMERA_WORKSPACE' in os.environ and not WORK.is_relative_to(tree) and
            not dest.is_relative_to(tree) and 1 <= args.j <= 16, 'Use separate camera directories')
    if not args.verify_only:
        dest.mkdir(parents=True, exist_ok=False)
    config = tomllib.loads((ROOT / 'os-profiles/ios-27.0.1-24A446/profile.toml').read_text())['kernel']['prelink']
    base = json.loads((tree.parent / 'kernel/kernel.json').read_text())
    bindings = json.loads((OUT / 'binding-audit.json').read_text())
    archive = OUT / 'libNX769JCamera.board.a'
    require(digest(archive) == bindings['board']['archive_sha256'] and bindings['board']['packed'] and
            digest(tree / config['kernel']) == bindings['board']['native_sha256'] == base['inputs']['native_sha256']
            and digest(Path(base['kernelcache'])) == KC_HASH, 'Kernel or camera inputs changed')
    subprocess.run([sys.executable, HERE / 'RecoverUvcImports.py', '--tree', tree, '--verify-only'], check=True)
    recovery = WORK / 'recovery'
    audit = json.loads((recovery / 'recovery-audit.json').read_text())
    require(audit['remaining'] == {owner: dict.fromkeys(names, 1) for owner, names in RESOLUTION.items()},
            'Unexpected unresolved import set')
    if args.verify_only:
        return check_output(tree, dest, audit, bindings)
    seed = json.loads((recovery / 'checked-seed.json').read_text())
    new = {k: v for records in RESOLUTION.values() for k, v in records.items()}
    require(not set(new).intersection(seed['functions']) and len(new) == 6, 'Seed collision')
    seed['functions'].update(new)
    extended = dest / 'seed.json'
    extended.write_text(json.dumps(seed, sort_keys=True, indent=1) + '\n')
    obj = (tree / config['kernel']).parent
    wifi = None
    if args.wifi:
        wifi = args.wifi.resolve() / 'libNX769JWifi.a'
        record = json.loads((wifi.parent / 'wifi-archive.json').read_text())
        board = {'Nx769jWcnPower.o', 'Nx769jWifiProvider.o', 'WifiRuntime.o', 'WifiPcieLink.o',
                 'WifiPlatform.o', 'WifiNet.o', 'WifiWorker.o', 'Sm8650AppsSmmu.o'}
        require(record['component_objects'] == 125 and len(record['members']) == 125 + len(board) and
                board <= record['members'].keys() and
                digest(wifi) == record['archive_sha256'] and
                record['kernel_sha256'] == digest(WORK / 'adapters/adapters.native'),
                'Wi-Fi archive was not audited against the camera kernel')
    os.environ.update(UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0', DARWIN_TRIPLE='arm64e-apple-ios27.0',
                      UNIXNU_SDKROOT=str(tree / '.cache/fakeroot'), PYTHONDONTWRITEBYTECODE='1')
    with tempfile.TemporaryDirectory(prefix='nx-camera-') as scratch:
        temp = Path(scratch)
        os.environ['TMPDIR'] = scratch
        listing, hashes = rebuild(tree, obj, temp, args.j)
        control, native = link(tree, obj, listing, archive, dest, temp, wifi)
        proof = check_native(tree, control, native, bindings)
        if wifi:
            proof['wifi_archive'] = digest(wifi)
        proof.update(compiled=hashes, patches={n: digest(HERE / n) for n in PATCHES}, native=digest(native))
        (dest / 'compile.json').write_text(json.dumps(proof, indent=2))
        (temp / 'build').mkdir()
        for part in ('kits', 'patches', 'scripts', 'build/xnu'):
            (temp / part).symlink_to(tree / part, target_is_directory=True)
        output = dest / 'adapters.macho'
        tool = runpy.run_path(str(ROOT / config['tool']))
        kit = temp / 'XnuPrelink'
        shutil.copytree(tree / 'kits/XnuPrelink', kit, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        tool['stage_layout'](kit)
        fixture = tool['FIXTURE']
        shutil.copyfile(tree / 'patches/xnuprelink' / fixture, kit / 'fixtures' / fixture)
        reference = tree / config['extra_args'][1]
        mapping = output.with_suffix('.map.json')
        pairing = tool['create_seeded_map'](kit, native, Path(base['kernelcache']), reference, extended, mapping)
        from kc_image import Image
        from fileset_names import external_definitions
        verify_map(pairing, {**audit['recovered'], **new}, external_definitions(Image(native.read_bytes())))
        options = ['--kernel', str(native), '--prelinked', base['kernelcache'], '--output', str(output),
                   '--slide=' + config['slide'], '--early-security-init', config['early_security_init'],
                   '--fileset-reference', str(reference), '--fileset-map', str(mapping)]
        for root in dict.fromkeys([*config['roots'], HOST]):
            options.extend(['--root', root])
        result = tool['run'](temp, options)
    require(not result, 'Strict prelink failed')
    check_output(tree, dest, audit, bindings)


if __name__ == '__main__':
    main()
