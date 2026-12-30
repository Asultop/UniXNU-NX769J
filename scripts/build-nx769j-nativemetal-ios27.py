#!/usr/bin/env python3
"""Build NativeMetal V2 and the nm-gpubench probe for iOS 27.

Inputs:
  --nativemetal DIR   checked-out NativeMetal V2 source with patches/nativemetal applied
  --mesa-source DIR   Mesa source checkout at the pin in scripts/data/nx769j-nativemetal.json
  --mesa-build DIR    Mesa compiler static archives built for the selected Apple iOS architecture

The plugin bundle links the flat Mesa compiler archives listed in the pin JSON;
it does not build or copy a Vulkan runtime. Outputs go to --out:
  obj/libpm4_a740.a, obj/libair_to_nir.a
  unsigned/NativeAdrenoMetal.bundle and unsigned/nm-gpubench
  signed/NativeAdrenoMetal.bundle and signed/{nm-gpubench,vktest}
  manifest.json
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEVICE = Path(__file__).resolve().parents[1]
DEFAULT_PINS = DEVICE / 'scripts/data/nx769j-nativemetal.json'
DEFAULT_NM = DEVICE / '.cache/nativemetal-ios27/nativemetal'
DEFAULT_MESA = DEVICE / '.cache/nativemetal-ios27/mesa'
DEFAULT_ENTITLEMENTS = DEVICE / 'patches/nativemetal/ios27/nmgpubench.entitlements'
IOS_INCLUDE = DEVICE / 'patches/nativemetal/ios27/include'
BUNDLE_ID = 'com.unixnu.nx769j.NativeAdrenoMetal'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(command, cwd=None, env=None, dry_run=False):
    print('+', ' '.join(str(part) for part in command), flush=True)
    if dry_run:
        return
    subprocess.run(command, cwd=cwd, env=env, check=True)


def sdk_path(explicit):
    if explicit:
        return str(Path(explicit))
    return subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()


def check_build_inputs(sdk, archives, signing):
    """Catch kernel-only SDKs and no-op host tools before compiling the plugin."""
    problems = []
    frameworks = Path(sdk) / 'System/Library/Frameworks'
    for name in ('Foundation', 'Metal', 'IOSurface'):
        header = frameworks / f'{name}.framework/Headers/{name}.h'
        if name == 'IOSurface' and all((header.parent / h).is_file()
                                       for h in ('IOSurfaceRef.h', 'IOSurfaceObjC.h')):
            continue
        if not header.is_file():
            problems.append(f'missing iOS SDK header {header}')
    for archive in archives:
        if not archive.is_file() or not archive.stat().st_size:
            problems.append(f'missing or empty Mesa archive {archive}')
    if signing:
        tool = shutil.which('codesign')
        if not tool:
            problems.append('missing codesign')
        else:
            # A real verifier must reject this unsigned Python source.
            result = subprocess.run([tool, '--verify', '--strict', str(Path(__file__).resolve())],
                                    capture_output=True)
            if result.returncode == 0:
                problems.append(f'{tool} accepted unsigned source during verification')
    if problems:
        raise SystemExit('NativeMetal build prerequisites failed\n' + '\n'.join(problems))


def clang_path(explicit_sdk):
    if explicit_sdk:
        return 'clang++'
    return subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '-f', 'clang++'], text=True).strip()


def target_triple(target):
    return f"{target['architecture']}-apple-ios{target['deployment_target']}"


def rust_target_triple(target):
    if target['architecture'] not in ('arm64', 'arm64e') or target['platform'] != 'iphoneos':
        raise SystemExit('NativeMetal requires an arm64 or arm64e iphoneos Rust target')
    return 'arm64e-apple-ios' if target['architecture'] == 'arm64e' else 'aarch64-apple-ios'


PAC_RENAMES = {
    '_pthread_create': '_nmb_pac_pthread_create',
    '__tlv_atexit': '_nmb_pac_tlv_atexit',
    '_atexit': '_nmb_pac_atexit',
    '___cxa_atexit': '_nmb_pac_cxa_atexit',
    '__dyld_register_func_for_add_image': '_nmb_pac_dyld_register_func_for_add_image',
    '__Unwind_Backtrace': '_nmb_pac_Unwind_Backtrace',
    '_dlsym': '_nmb_pac_dlsym',
}


def audit_architecture(path, target):
    archs = subprocess.check_output(['xcrun', 'lipo', '-archs', str(path)], text=True).split()
    if archs != [target['architecture']]:
        raise SystemExit(f'{path}: expected {target["architecture"]}, got {archs!r}')


def audit_plugin_binary(plugin):
    """Reject the earlier mock-only iOS build before it can be signed or packed."""
    imports = subprocess.check_output(['xcrun', 'nm', '-u', str(plugin)], text=True)
    exports = subprocess.check_output(['xcrun', 'nm', '-gU', str(plugin)], text=True)
    required_imports = ['_IOServiceOpen', '_IOConnectCallStructMethod']
    required_exports = ['_nm_v2_device_create', '_nm_pm4_a740_emit_batch_inprocess_borrowed']
    for symbols, required in [(imports, required_imports), (exports, required_exports)]:
        names = {line.split()[-1] for line in symbols.splitlines() if line.split()}
        missing = set(required) - names
        if missing:
            raise SystemExit(f'{plugin}: missing hardware backend symbols {sorted(missing)}; rebuild Rust with the iOS backend patch')
    return {'iokit_imports': required_imports, 'native_exports': required_exports}


def common_flags(clangxx, sdk, target):
    return [clangxx, '-target', target_triple(target), '-isysroot', str(sdk), '-O2', '-DNDEBUG']


def pm4_compile_command(clangxx, sdk, target, nativemetal, mesa_source, mesa_build, source, output):
    flags = common_flags(clangxx, sdk, target) + [
        '-std=c++20',
        '-I', str(Path(nativemetal) / 'schema/include'),
        '-I', str(Path(nativemetal) / 'cpp/pm4-a740/include'),
        '-I', str(Path(mesa_build) / 'src/freedreno/registers/adreno'),
        '-I', str(Path(mesa_source) / 'src/freedreno/common'),
        '-c', str(source), '-o', str(output),
    ]
    return flags


def air_compile_command(clangxx, sdk, target, nativemetal, mesa_source, mesa_build, source, output):
    nm = Path(nativemetal)
    mb = Path(mesa_build)
    ms = Path(mesa_source)
    flags = common_flags(clangxx, sdk, target) + [
        '-std=c++20', '-DNM_AIR_HAS_MESA=1', '-DHAVE_FUNC_ATTRIBUTE_PACKED=1',
        '-I', str(nm / 'cpp/air-to-nir/include'),
        '-I', str(mb / 'include'), '-I', str(ms / 'include'),
        '-I', str(mb / 'src'), '-I', str(ms / 'src'),
        '-I', str(mb / 'src/compiler'), '-I', str(ms / 'src/compiler'),
        '-I', str(mb / 'src/compiler/nir'), '-I', str(ms / 'src/compiler/nir'),
        '-I', str(mb / 'src/util'), '-I', str(ms / 'src/util'), '-I', str(mb / 'src/util/format'),
        '-I', str(mb / 'src/freedreno/common'), '-I', str(ms / 'src/freedreno/common'),
        '-I', str(mb / 'src/freedreno/ir3'), '-I', str(ms / 'src/freedreno/ir3'),
        '-c', str(source), '-o', str(output),
    ]
    return flags


def objc_compile_command(clangxx, sdk, target, nativemetal, source, output):
    nm = Path(nativemetal)
    flags = common_flags(clangxx, sdk, target) + [
        '-std=c++20', '-fobjc-arc',
        '-I', str(Path(output).parent),
        '-I', str(IOS_INCLUDE),
        '-I', str(nm / 'objc/NativeAdrenoMetalV2'),
        '-I', str(nm / 'schema/include'),
        '-I', str(nm / 'cpp/air-to-nir/include'),
        '-I', str(nm / 'cpp/pm4-a740/include'),
        '-c', str(source), '-o', str(output),
    ]
    return flags


def build_tb710fu_ycbcr(source, obj, sdk, dry_run):
    """Build the matching TB710FU shader and expose the header through -I obj."""
    shader = source.with_name('ycbcr_convert.metal')
    generator = source.with_name('make_ycbcr_blob.py')
    if not shader.is_file() or not generator.is_file():
        raise SystemExit('Incomplete TB710FU YCbCr compiler inputs')
    air = obj / 'ycbcr_convert.air'
    library = obj / 'ycbcr_convert.metallib'
    header = obj / 'ycbcr_convert_blob.h'
    run(['xcrun', '--sdk', sdk, 'metal', '-c', shader, '-o', air,
         '-mios-version-min=17.0'], dry_run=dry_run)
    run(['xcrun', '--sdk', sdk, 'metallib', air, '-o', library], dry_run=dry_run)
    run([sys.executable, '-B', generator, library, header], dry_run=dry_run)
    if dry_run:
        return None
    data = library.read_bytes()
    if data[:4] != b'MTLB' or b'nm_v2_ycbcr420_to_rgba' not in data:
        raise SystemExit('Invalid TB710FU YCbCr metallib')
    if (','.join(str(b) for b in data)) not in header.read_text(encoding='ascii'):
        raise SystemExit('TB710FU shader embedding mismatch')
    return {'source_sha256': sha256(shader), 'metallib_sha256': sha256(library),
            'header_sha256': sha256(header)}


def build_scanout_shader(source, obj, sdk, dry_run):
    """Embed the presenter without invoking the on-device Metal compiler."""
    air = obj / 'NxNativeScanout.air'
    library = obj / 'NxNativeScanout.metallib'
    header = obj / 'NxNativeScanoutMetallib.inc'
    run(['xcrun', '--sdk', sdk, 'metal', '-std=metal3.0', '-c', source, '-o', air],
        dry_run=dry_run)
    run(['xcrun', '--sdk', sdk, 'metallib', air, '-o', library], dry_run=dry_run)
    # A relative basename keeps the generated C identifiers stable across builds.
    run(['xxd', '-i', library.name, header.name], cwd=obj, dry_run=dry_run)
    if dry_run:
        return None
    if library.read_bytes()[:4] != b'MTLB':
        raise SystemExit('invalid scanout metallib')
    return {'source_sha256': sha256(source), 'metallib_sha256': sha256(library)}


def link_command(clangxx, sdk, target, objc_object, rust_library, pm4_library, air_library,
                 mesa_libraries, output, pac_object=None, link_map=None):
    command = common_flags(clangxx, sdk, target) + [
        '-bundle', '-o', str(output), str(objc_object), str(rust_library),
        str(pm4_library), str(air_library),
    ]
    command += [str(path) for path in mesa_libraries]
    if pac_object is not None:
        command += [str(pac_object)]
    if link_map is not None:
        command += [f'-Wl,-map,{link_map}']
    command += ['-lz', '-framework', 'Foundation', '-framework', 'CoreFoundation',
                '-framework', 'Metal', '-framework', 'IOSurface', '-framework', 'IOKit']
    return command


def probe_command(clangxx, sdk, target, source, output):
    return common_flags(clangxx, sdk, target) + [
        '-std=c++20', '-fobjc-arc', '-framework', 'Foundation', '-framework', 'Metal',
        '-framework', 'IOSurface',
        str(source), '-o', str(output),
    ]


def compile_all(commands, jobs=1, dry_run=False):
    if dry_run or jobs <= 1:
        for command in commands:
            run(command, dry_run=dry_run)
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(subprocess.run, command, check=True) for command in commands]
        for future in futures:
            future.result()


def build_archive(clangxx, sdk, target, nativemetal, mesa_source, mesa_build, sources, objects,
                  archive, builder, jobs, dry_run):
    commands = []
    for source in sources:
        destination = Path(objects) / (source.stem + '.o')
        destination.parent.mkdir(parents=True, exist_ok=True)
        commands.append(builder(clangxx, sdk, target, nativemetal, mesa_source, mesa_build,
                                source, destination))
    compile_all(commands, jobs, dry_run)
    run(['ar', 'rcs', str(archive), *[str(Path(objects) / (s.stem + '.o')) for s in sources]],
        dry_run=dry_run)


def write_bundle_plist(bundle, target):
    plist = {
        'CFBundleExecutable': 'NativeAdrenoMetal',
        'CFBundleIdentifier': BUNDLE_ID,
        'CFBundleName': 'NativeAdrenoMetal',
        'CFBundlePackageType': 'BNDL',
        'CFBundleShortVersionString': '1',
        'CFBundleVersion': '1',
        'MetalPluginClassName': 'NativeAdrenoMetalDevice',
        'MinimumOSVersion': target['minimum_os'],
        'NSPrincipalClass': 'NativeAdrenoMetalDevice',
    }
    (Path(bundle) / 'Info.plist').write_bytes(plistlib.dumps(plist, fmt=plistlib.FMT_XML))


def cdhash(path):
    detail = subprocess.run(['codesign', '--display', '--verbose=4', str(path)],
                            capture_output=True, text=True, check=True).stderr
    match = re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M)
    if not match:
        raise SystemExit(f'{path}: codesign did not report a cdhash')
    return match.group(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pins', type=Path, default=DEFAULT_PINS)
    parser.add_argument('--nativemetal', type=Path, default=DEFAULT_NM)
    parser.add_argument('--mesa-source', type=Path, default=DEFAULT_MESA)
    parser.add_argument('--mesa-build', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--sdk')
    parser.add_argument('--sign-identity', default='-')
    parser.add_argument('--entitlements', type=Path, default=DEFAULT_ENTITLEMENTS)
    parser.add_argument('--rust-library', type=Path)
    parser.add_argument('--pac-rewriter', type=Path,
                        help='UniXNU scripts/rust-pac-rewrite.py at the pinned SHA-256')
    parser.add_argument('--skip-rust', action='store_true')
    parser.add_argument('--skip-sign', action='store_true')
    parser.add_argument('--probe-only', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()

    profile = os.environ.get('NX769J_METAL_PROFILE', '')
    mainline = None
    if profile == 'mainline':
        import nx769j_nativemetal_mainline as upstream
        if args.pins == DEFAULT_PINS:
            args.pins = upstream.PINS
        if (args.skip_rust or args.rust_library or args.skip_sign or args.probe_only or
                args.entitlements != DEFAULT_ENTITLEMENTS):
            raise SystemExit('Mainline requires a fresh complete signed arm64e build')
        if (not args.mesa_build or args.out.exists() or args.out.is_symlink() or
                args.out.resolve().is_relative_to(args.nativemetal.resolve())):
            raise SystemExit('Mainline requires Mesa and a fresh output separate from the source')
    pins = json.loads(args.pins.read_text(encoding='utf-8'))
    if profile == 'mainline':
        mainline = upstream.verify_inputs(args.nativemetal, pins, args.mesa_build)
    elif pins.get('metal_profile') == 'mainline' or (args.nativemetal / '.unixnu-ios27-mainline.json').exists():
        raise SystemExit('Use NX769J_METAL_PROFILE=mainline with the mainline sources')
    target = pins['target']
    backend_audit = None
    pac_audit = None
    out = args.out.resolve()
    sdk = sdk_path(args.sdk)
    clangxx = clang_path(args.sdk)

    if not args.probe_only and not args.mesa_build:
        raise SystemExit('--mesa-build is required unless --probe-only is used')
    arm64e = target['architecture'] == 'arm64e'
    if arm64e and not args.probe_only:
        if not args.pac_rewriter or not args.pac_rewriter.is_file():
            raise SystemExit('--pac-rewriter must name the existing UniXNU PAC rewriter for arm64e')
        expected = pins['pac_rewriter']['sha256']
        if sha256(args.pac_rewriter) != expected:
            raise SystemExit('PAC rewriter differs from the reviewed UniXNU implementation')
    if not args.dry_run:
        archives = [] if args.probe_only else [args.mesa_build / name for name in pins['mesa_archives']]
        check_build_inputs(sdk, archives, not args.skip_sign)
        if not Path(args.nativemetal).is_dir():
            raise SystemExit(f'missing NativeMetal checkout: {args.nativemetal}')
        if args.mesa_build and not Path(args.mesa_build).is_dir():
            raise SystemExit(f'missing Mesa build directory: {args.mesa_build}')
        if not args.probe_only and not args.mesa_source.is_dir():
            raise SystemExit(f'missing Mesa source checkout: {args.mesa_source}')
        if not args.skip_sign and not args.entitlements.is_file():
            raise SystemExit(f'missing probe entitlements: {args.entitlements}')
    out.mkdir(parents=True, exist_ok=True)
    identity_flags = []
    if mainline:
        identity_header = out / 'NxNativeMetalIdentity.h'
        identity_flags = ['-include', str(identity_header)]
        if mainline['ca_note'] is not True:
            raise SystemExit('Expected mainline CA readback configuration')
        if not args.dry_run:
            tag = upstream.marker(mainline).decode('ascii')
            identity_header.write_text(
                f'__attribute__((used)) static const char nxNativeMetalIdentity[] = "{tag}";\n',
                encoding='ascii')

    scanout_shader = None
    tb710fu_ycbcr = None
    if not args.probe_only:
        required = [args.nativemetal / 'cpp/pm4-a740/src', args.nativemetal / 'cpp/air-to-nir/src',
                    args.nativemetal / 'objc/NativeAdrenoMetalV2']
        if not args.dry_run:
            for directory in required:
                if not directory.is_dir():
                    raise SystemExit(f'missing NativeMetal source directory: {directory}')
        mesa_libraries = [Path(args.mesa_build) / name for name in pins['mesa_archives']]
        pm4_sources = sorted((args.nativemetal / 'cpp/pm4-a740/src').glob('*.cpp'))
        air_sources = sorted((args.nativemetal / 'cpp/air-to-nir/src').glob('*.cpp'))
        if not args.dry_run and (not pm4_sources or not air_sources):
            raise SystemExit('NativeMetal source tree has no PM4 or AIR translation units')
        obj = out / 'obj'
        obj.mkdir(parents=True, exist_ok=True)
        pm4_archive = obj / 'libpm4_a740.a'
        air_archive = obj / 'libair_to_nir.a'
        build_archive(clangxx, sdk, target, args.nativemetal, args.mesa_source, args.mesa_build,
                      pm4_sources, obj / 'pm4', pm4_archive, pm4_compile_command, args.jobs, args.dry_run)
        build_archive(clangxx, sdk, target, args.nativemetal, args.mesa_source, args.mesa_build,
                      air_sources, obj / 'air', air_archive, air_compile_command, args.jobs, args.dry_run)

        rust_library = args.rust_library
        if rust_library is None:
            cargo_target = out / 'cargo-target'
            rust_library = cargo_target / rust_target_triple(target) / 'release/libnative_metal_v2_ffi.a'
            if not args.skip_rust:
                env = os.environ.copy()
                env['IPHONEOS_DEPLOYMENT_TARGET'] = target['deployment_target']
                env['SDKROOT'] = sdk
                env['CC_' + rust_target_triple(target).replace('-', '_')] = clangxx
                # Rust LLVM 22 bitcode is newer than the installed Xcode LLVM 21.
                # Link native object code with the Apple linker.
                env['CARGO_PROFILE_RELEASE_LTO'] = 'false'
                if arm64e:
                    env['RUSTC_BOOTSTRAP'] = '1'
                run(['cargo', *(['-Z', 'build-std=std,panic_abort'] if arm64e else []),
                     'build', '--locked', '--release', '-p', 'native-metal-v2-ffi',
                     '--target', rust_target_triple(target), '--target-dir', str(cargo_target)],
                    cwd=args.nativemetal, env=env, dry_run=args.dry_run)
        if not args.dry_run:
            if not rust_library.is_file():
                raise SystemExit(f'missing Rust static library: {rust_library}')
            for library in mesa_libraries:
                if not library.is_file():
                    raise SystemExit(f'missing Mesa archive: {library}')
                audit_architecture(library, target)
            audit_architecture(rust_library, target)

        pac_object = link_map = None
        if arm64e:
            pac_object = obj / 'RustPacBoundary.o'
            run(common_flags(clangxx, sdk, target) + ['-x', 'c', '-std=c11', '-c',
                str(args.nativemetal / 'objc/NativeAdrenoMetalV2/RustPacBoundary.c'),
                '-o', str(pac_object)], dry_run=args.dry_run)
            renamed = obj / 'libnative_metal_v2_ffi_pac.a'
            run(['llvm-objcopy', *[f'--redefine-sym={a}={b}' for a, b in PAC_RENAMES.items()],
                 str(rust_library), str(renamed)], dry_run=args.dry_run)
            rust_library = renamed
            link_map = obj / 'NativeAdrenoMetal.map'

        unsigned_bundle = out / 'unsigned/NativeAdrenoMetal.bundle'
        if not args.dry_run:
            shutil.rmtree(unsigned_bundle, ignore_errors=True)
        unsigned_bundle.mkdir(parents=True, exist_ok=True)
        objc_source = args.nativemetal / 'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm'
        shader = objc_source.with_name('NxNativeScanout.metal')
        presenter = objc_source.with_name('NativeGopScanout.h')
        if shader.is_file() != presenter.is_file():
            raise SystemExit('incomplete NX769J presenter source pair')
        if shader.is_file():
            scanout_shader = build_scanout_shader(shader.resolve(), obj, sdk, args.dry_run)
        if mainline and mainline['nativemetal_revision'] == '7b8620cbd28a257d87d67d1ce3298dd4ad7f8911':
            tb710fu_ycbcr = build_tb710fu_ycbcr(objc_source, obj, sdk, args.dry_run)
        objc_object = obj / 'NativeAdrenoMetalV2.o'
        objc_options = ['-DNX769J_CA_NOTE=1'] if mainline else []
        run(objc_compile_command(clangxx, sdk, target, args.nativemetal, objc_source, objc_object) + identity_flags + objc_options,
            dry_run=args.dry_run)
        plugin = unsigned_bundle / 'NativeAdrenoMetal'
        run(link_command(clangxx, sdk, target, objc_object, rust_library, pm4_archive, air_archive,
                         mesa_libraries, plugin, pac_object, link_map), dry_run=args.dry_run)
        if arm64e:
            command = [sys.executable, str(args.pac_rewriter), str(plugin), str(link_map), rust_library.name]
            run(command, dry_run=args.dry_run)
            run(command[:2] + ['--audit-only'] + command[2:], dry_run=args.dry_run)
            pac_audit = {'rewriter_sha256': pins['pac_rewriter']['sha256'],
                         'link_map': str(link_map), 'archive': rust_library.name}
        if not args.dry_run:
            audit_architecture(plugin, target)
            backend_audit = audit_plugin_binary(plugin)
            write_bundle_plist(unsigned_bundle, target)

    probe_source = args.nativemetal / 'tools/nm-gpubench/nm_gpubench.mm'
    unsigned_probe = out / 'unsigned/nm-gpubench'
    unsigned_probe.parent.mkdir(parents=True, exist_ok=True)
    run(probe_command(clangxx, sdk, target, probe_source, unsigned_probe) + identity_flags, dry_run=args.dry_run)
    if not args.dry_run:
        audit_architecture(unsigned_probe, target)

    if args.skip_sign or args.dry_run:
        if args.dry_run:
            print(f'dry run complete: {out}')
        else:
            print(f'built unsigned artifacts: {unsigned_probe}, {out / "unsigned/NativeAdrenoMetal.bundle"}')
        return 0

    signed = out / 'signed'
    if signed.exists():
        shutil.rmtree(signed)
    signed.mkdir(parents=True)
    if not args.probe_only:
        shutil.copytree(out / 'unsigned/NativeAdrenoMetal.bundle', signed / 'NativeAdrenoMetal.bundle')
        run(['codesign', '--force', '--sign', args.sign_identity, '--pagesize', '4096', '--timestamp=none',
             str(signed / 'NativeAdrenoMetal.bundle')])
    probe = signed / 'nm-gpubench'
    shutil.copy2(unsigned_probe, probe)
    shutil.copy2(probe, signed / 'vktest')
    run(['codesign', '--force', '--sign', args.sign_identity, '--pagesize', '4096', '--entitlements', str(args.entitlements),
         '--timestamp=none', str(probe)])
    shutil.copy2(probe, signed / 'vktest')
    run(['codesign', '--verify', '--strict', str(signed / 'vktest')])
    if not args.probe_only:
        run(['codesign', '--verify', '--strict', str(signed / 'NativeAdrenoMetal.bundle')])

    manifest = {
        'scanout_shader': scanout_shader,
        **({'tb710fu_ycbcr': tb710fu_ycbcr} if tb710fu_ycbcr else {}),
        'pins': pins,
        'sdk': sdk,
        'hardware_backend': backend_audit,
        'pac_boundary': pac_audit,
        'outputs': {},
    }
    if mainline:
        manifest['mainline'] = upstream.verify_inputs(args.nativemetal, pins, args.mesa_build)
        if manifest['mainline'] != mainline:
            raise SystemExit('Mainline sources changed during compilation')
    for relative in ([] if args.probe_only else ['signed/NativeAdrenoMetal.bundle/NativeAdrenoMetal',
                                                  'signed/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources',
                                                  'signed/NativeAdrenoMetal.bundle/Info.plist']) + [
            'signed/nm-gpubench', 'signed/vktest']:
        path = out / relative
        entry = {'bytes': path.stat().st_size, 'sha256': sha256(path)}
        if relative.endswith(('nm-gpubench', 'vktest')) or relative.endswith('/NativeAdrenoMetal'):
            if mainline and path.read_bytes().count(upstream.marker(mainline)) != 1:
                raise SystemExit('Missing mainline source identity in ' + relative)
            entry['cdhash'] = cdhash(path)
        manifest['outputs'][relative] = entry
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'built NativeMetal V2: {signed}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
