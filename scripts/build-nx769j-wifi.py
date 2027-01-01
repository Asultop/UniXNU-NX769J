#!/usr/bin/env python3
"""Cross-compile the pinned Ath12kWifi core and NX769J board objects under WSL."""
from nx769j_soc import soc_root
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import runpy
import shutil
import subprocess
import sys

from nx769j_network_port import SOURCE_PINS
from nx769j_wifi_payload import firmware_header

ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / '3rds/UniXNU-sheng/scripts/build-ath12k-wifi.py'
RECIPE_SHA = '4edd78588e63222a5d3983d8c35f8b0a2bdb6937718e4b6bba14cf7044e9ffec'
DRIVER = ROOT / SOURCE_PINS['ath12k']['path']


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check_tree():
    # Match the path ordering used to pin this checkout on Windows.
    digest = hashlib.sha256()
    files = [p for p in DRIVER.rglob('*') if p.is_file()]
    for path in sorted(files, key=lambda p: PureWindowsPath(p.relative_to(DRIVER))):
        name = path.relative_to(DRIVER).as_posix().encode()
        for value, size in ((name, 4), (path.read_bytes(), 8)):
            digest.update(len(value).to_bytes(size, 'big'))
            digest.update(value)
    require(digest.hexdigest() == SOURCE_PINS['ath12k']['tree_sha256'], 'Ath12kWifi source drift')


def prepare(work, deps, dtb):
    # Keep the dependency worktrees private. The component prepares symlinks
    # and generated copies next to its source, never in the pinned checkout.
    module = work / 'Ath12kWifi'
    shutil.copytree(DRIVER, module, ignore=shutil.ignore_patterns('deps', 'out', '__pycache__'))
    (module / 'deps').symlink_to(deps, target_is_directory=True)
    tools = runpy.run_path(str(ROOT / 'scripts/prepare-nx769j-wifi-inputs.py'))
    profile, header = tools['build'](dtb)
    (work / 'Nx769jWifiProfile.inc').write_text(header)
    (work / 'Nx769jWifiFiles.inc').write_text(firmware_header())
    staged = tools['stage_pci'](work)
    shutil.copyfile(staged, module / 'src/nw_pci.c')
    return module, profile


def compile_core(module, dest, compiler):
    # Use sheng's complete production manifest, object identity checks and
    # symbol namespacing. Do not resolve moving branch heads in this step.
    source = RECIPE.read_text()
    require(hashlib.sha256(source.encode()).hexdigest() == RECIPE_SHA, 'Review the sheng recipe')
    llvm = Path(shutil.which('llvm-nm')).parent
    require((llvm / 'llvm-objcopy').is_file(), 'Missing LLVM object tools')
    edits = {
        "subprocess.run(['xcrun', '-f', 'clang'], check=True, capture_output=True, text=True).stdout.strip()":
            repr(str(compiler)),
        "Path(subprocess.run(['brew', '--prefix', 'llvm'], check=True, capture_output=True, text=True).stdout.strip()) / 'bin'":
            f'Path({str(llvm)!r})',
        "['bash', str(module / 'tools/fetch-sources.sh')]":
            "[sys.executable, str(module / 'tools/fetch-sources.py'), '--check']",
    }
    for old, new in edits.items():
        require(source.count(old) == 1, 'Unexpected build interface')
        source = source.replace(old, new)
    local = module.parent / 'build-board.py'
    local.write_text(source)
    with (module.parent / 'objects.log').open('w') as log:
        subprocess.run([sys.executable, '-B', local, module, dest], cwd=module, check=True, stdout=log)
    return dest / 'build-report.json'


def compile_board(tree, work, module):
    recipe = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    record = json.loads(recipe.read_text().strip().rstrip(','))
    helper = runpy.run_path(str(ROOT / 'scripts/build-nx769j-battery.py'))
    command = helper['compile_command']
    objects = []
    for name in ('Nx769jWcnPower', 'Nx769jWifiProvider', 'WifiRuntime', 'WifiPcieLink', 'WifiPlatform', 'WifiNet', 'WifiWorker'):
        source = ROOT / 'package' / (name + '.cpp')
        obj = work / (name + '.o')
        args = command(record, obj, source, tree) + ['-I', module / 'include', '-I', work, '-I', soc_root(ROOT) / 'kits/Sm8650Platform',
                                                   f'-fdebug-prefix-map={work}=NX769J-WCN',
                                                   f'-fmacro-prefix-map={work}=NX769J-WCN']
        subprocess.run(args, check=True, cwd=record['directory'])
        objects.append(obj)
    c = runpy.run_path(str(ROOT / 'scripts/build-nx769j-camera.py'))
    record = json.loads((tree / c['RECIPES'] / 'bsd/DEVELOPMENT/bsd_init.o.json').read_text().strip().rstrip(','))
    source = soc_root(ROOT) / 'kits/Sm8650Platform/Sm8650AppsSmmu.c'
    obj = work / 'Sm8650AppsSmmu.o'
    subprocess.run(c['compile_command'](record, source, obj, []), check=True, cwd=record['directory'])
    objects.append(obj)
    return objects


def symbols(objects):
    defs, imports = Counter(), set()
    for line in subprocess.check_output(['llvm-nm', '-g', *objects], text=True).splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[-2] == 'U':
            imports.add(fields[-1])
        elif len(fields) == 3 and len(fields[1]) == 1:
            defs[fields[-1]] += 1
    return defs, imports


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('tree', 'kernel', 'deps', 'dtb', 'out'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    tree, native, deps, out = (p.resolve() for p in (args.tree, args.kernel, args.deps, args.out))
    require(not out.is_relative_to(tree) and not out.is_relative_to(DRIVER) and
            deps.is_dir() and not deps.is_relative_to(DRIVER), 'Use private build and dependency trees')
    check_tree()
    require(native.is_file() and (tree / 'scripts/kernel_target.py').is_file(), 'Missing XNU inputs')
    out.mkdir(parents=True, exist_ok=False)
    compiler = Path(os.getenv('UNIXNU_TOOLCHAIN', '/opt/unixnu-linux')) / 'CommandLineTools/usr/bin/clang'
    os.environ.update(UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0', DARWIN_TRIPLE='arm64e-apple-ios27.0',
                      PYTHONPATH=str(tree / 'scripts'), TMPDIR=str(out), PYTHONDONTWRITEBYTECODE='1')
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import check_object
    module, profile = prepare(out, deps, args.dtb)
    report = compile_core(module, out / 'kernel', compiler)
    subprocess.run([sys.executable, '-B', module / 'tools/check-mainline-link.py',
                    '--build-report', report, '--kernel', native], check=True)
    records = json.loads(report.read_text())['objects']
    core = [Path(entry['path']) for entry in records]
    require(len(set(core)) == len(core) == 125 and
            any(Path(r['source']) == module / 'src/nw_pci.c' for r in records), 'Wrong component set')
    objects = core + compile_board(tree, out, module)
    for obj in objects:
        check_object(obj.read_bytes(), obj.name)
    names, imports = symbols(objects)
    exported, _ = symbols([native])
    pending = imports - names.keys()
    require(not (pending - exported.keys()), f'Undefined board imports {sorted(pending - exported.keys())}')
    weak = '_nx769j_wifi_late'
    duplicates = names.keys() & exported.keys()
    table = subprocess.check_output(['llvm-nm', '-m', native], text=True)
    require(duplicates == {weak} and any(line.endswith('weak external ' + weak) for line in table.splitlines())
            and max(names.values()) == 1, f'Unexpected duplicate definition {sorted(duplicates)}')
    archive = out / 'libNX769JWifi.a'
    subprocess.run(['llvm-ar', 'rcs', archive, *objects], check=True)
    members = subprocess.check_output(['llvm-ar', 't', archive], text=True).splitlines()
    require(members == [p.name for p in objects], 'Archive member mismatch')
    record = dict(archive_sha256=sha(archive), kernel_sha256=sha(native), dtb_sha256=sha(args.dtb),
                  recipe_sha256=RECIPE_SHA, transport=profile['transport'], imports=sorted(pending),
                  members={p.name: sha(p) for p in objects}, component_objects=len(core),
                  linked_into_kernel=False, hardware_verified=False)
    (out / 'wifi-archive.json').write_text(json.dumps(record, indent=2) + '\n')
    print('NX769J Wi-Fi archive', len(objects), 'objects,', len(pending), 'resolved kernel imports')


if __name__ == '__main__':
    main()
