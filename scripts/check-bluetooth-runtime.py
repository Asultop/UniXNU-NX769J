#!/usr/bin/env python3
"""Run NX769J Bluetooth FIFO tests and optionally compile isolated iOS 27 driver objects."""
from nx769j_soc import soc_root
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BOARD = Path(__file__).resolve().parents[1]
PACKAGE = BOARD / 'package'
QBT = BOARD / 'drivers/QcaBluetooth'
KIT = soc_root(BOARD) / 'kits/Sm8650Platform'


def compile_driver(tree, out):
    if 'ios-27.0.1-24A446' not in tree.parts:
        raise SystemExit('Expected an assembled ios-27.0.1-24A446 tree')
    os.environ.update(UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0')
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import check_object
    records = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    lock = json.loads((QBT / 'tools/source-lock.json').read_text())
    for name, digest in lock['files'].items():
        path = QBT / 'out/linux' / Path(name).name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f'Run QcaBluetooth/tools/prepare-linux.py to stage {name}')
    out.mkdir(parents=True, exist_ok=True)
    import runpy
    gcc, uart14 = runpy.run_path(str(BOARD/'scripts/nx769j_bluetooth_gcc.py'))['stage'](BOARD, out)
    sources = [PACKAGE / 'BluetoothRuntime.cpp', PACKAGE / 'BluetoothFirmware.c',
               PACKAGE / 'Nx769jWcnPower.cpp', PACKAGE / 'QcomRpmh.c',
               KIT / 'Sm8650GeniUart.c', gcc,
               QBT / 'src/qbt_core.c', QBT / 'src/qbt_linux.c',
               QBT / 'src/qbt_transport.c', QBT / 'out/linux/btqca.c']
    for src in sources:
        cpp = src.suffix == '.cpp'
        record = records / ('iokit/DEVELOPMENT/IOPlatformExpert.cpo.json' if cpp
                            else 'bsd/DEVELOPMENT/kern_exec.o.json')
        r = json.loads(record.read_text().strip().rstrip(','))
        obj = out / (src.stem + '.o')
        command = []
        args = iter(r['arguments'])
        for arg in args:
            if arg == r['file']:
                command.append(str(src))
            elif arg == '-o':
                next(args)
                command.extend(['-o', str(obj)])
            elif arg in ('-MF', '-MT', '-MJ', '-MQ', '--serialize-diagnostics'):
                next(args)
            elif arg == '-Xclang':
                value = next(args)
                if not value.startswith('-W'):
                    command.extend([arg, value])
            elif arg not in ('-MD', '-MMD', '-MP') and not arg.startswith('-W'):
                command.append(arg)
        if str(src) not in command or str(obj) not in command:
            raise SystemExit(f'Unrecognized XNU command in {record}')
        command += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter']
        if cpp:
            command += ['-Wno-unnecessary-virtual-specifier', '-Wno-c99-designator',
                        '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
                        '-Wno-missing-designated-field-initializers']
        else:
            command += ['-Wno-sign-compare']
        if src.name == 'qbt_transport.c':
            # The pinned adapter counts TX/RX kicks without reading the counters.
            command += ['-Wno-error=unused-but-set-global']
        includes = [QBT / 'include', QBT / 'src', QBT / 'out/linux', KIT,
                    tree / '.cache/xnu-work/osfmk', tree / '.cache/fakeroot/usr/include']
        if src.is_relative_to(QBT):
            includes.append(QBT / 'shim')
        command += ['-I' + str(d) for d in includes]
        result = subprocess.run(command, cwd=r['directory'])
        if result.returncode:
            raise SystemExit(f'Compilation failed for {src.name}')
        check_object(obj.read_bytes(), src.stem)
        print('arm64e iOS 27.0 PASS', obj.name, flush=True)
    def symbols(name, flag):
        return set(subprocess.check_output(
            [os.getenv('LLVM_NM', 'llvm-nm'), '-g', '-j', flag, out / (name + '.o')],
            text=True).splitlines())

    calls = {'_sheng_wcn_power_get', '_sheng_wcn_power_put'}
    exports = calls | {'_sheng_wcn_power_owners'}
    if (not calls <= symbols('BluetoothRuntime', '--undefined-only') or
            not exports <= symbols('Nx769jWcnPower', '--defined-only') or
            '_qcom_cmd_db_find' not in symbols('Nx769jWcnPower', '--undefined-only') or
            '_qcom_cmd_db_find' not in symbols('QcomRpmh', '--defined-only')):
        raise SystemExit('Missing WCN power or command database symbol')
    uart14['object_sha256'] = hashlib.sha256((out/'Sm8650Gcc.o').read_bytes()).hexdigest()
    (out/'uart14.json').write_text(json.dumps(uart14, indent=2) + '\n')
    print('WCN power and command database object symbols PASS')
    print('Driver objects only. No hardware regulator provider, kernel link or device test.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, help='Built 24A446 XNU tree in WSL')
    parser.add_argument('--out', type=Path, default=BOARD / 'out/bluetooth-runtime')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'bt-test'
        subprocess.run([os.getenv('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        PACKAGE / 'tests/BluetoothRuntime.cpp', '-o', binary], check=True)
        subprocess.run([binary], check=True)
    print('Bluetooth runtime host checks PASS', flush=True)
    if args.tree:
        compile_driver(args.tree.resolve(), args.out.resolve())


if __name__ == '__main__':
    main()
