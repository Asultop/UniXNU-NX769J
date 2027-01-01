#!/usr/bin/env python3
"""Check the format 2 release inputs without requiring firmware or a handset."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tomllib

DEVICE = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, default=DEVICE.parent / 'UniXNU')
    core = parser.parse_args().core.resolve()
    for path in (core / 'examples/device').rglob('*'):
        if not path.is_file() or path.name == 'example_4k_defconfig':  # optional profile absent on Fuxi
            continue
        rel = str(path.relative_to(core / 'examples/device')).replace('example_defconfig', 'nx769j_defconfig')
        if rel.endswith('board.dts'):
            rel = rel.replace('board.dts', 'nx769j.dts')
        if path.name != '.gitkeep':
            require((DEVICE / rel).is_file(), f'Missing template file: {rel}')
    require((DEVICE / 'scripts/package.sh').read_bytes() == (core / 'templates/package.sh').read_bytes(),
            'Packaging script differs from the core template')
    board = tomllib.loads((DEVICE / 'board.toml').read_text())
    sources = tomllib.loads((DEVICE / 'unixnu.lock').read_text())['source']
    receipt = json.loads((DEVICE / 'evidence/dependencies.json').read_text())
    require(sources == receipt['sources'], 'Refresh the dependency audit after source changes')
    for source in tomllib.loads((DEVICE / 'feeds.toml').read_text())['source']:
        require('local' not in source and sources[source['name']]['commit'] == source['commit'],
                f"Local override or lock mismatch for {source['name']}")
    require(sources['sm8650'] == sources['Sm8550Platform'], 'SM8650 platform kit revision mismatch')
    require(receipt['plugin']['driver_rev'] == sources['NativeMetal']['commit'], 'Plugin source mismatch')
    for driver in ('NativeMetal', 'Adreno740', 'GopFramebuffer'):
        def git(*args):
            return subprocess.check_output(['git', '-C', DEVICE / 'drivers' / driver, *args])
        require(git('rev-parse', 'HEAD').decode().strip() == sources[driver]['commit'], f'Wrong {driver} revision')
        if driver == 'GopFramebuffer':
            for name in ('NativeGOPWire.h', 'NativeLegacyDisplay.cpp', 'NativeGOPPresenter.cpp'):
                expected = sha256(git('show', 'HEAD:' + name)).hexdigest()
                require(expected in (DEVICE / 'scripts/build-gop-legacy-display-27.py').read_text(), name)
        if driver == 'Adreno740':
            require(sha256(git('show', 'HEAD:NativeAdrenoABI.h')).hexdigest() == receipt['abi_sha256'],
                    'Kernel and user driver ABI mismatch')
    profile = board['board']['os_profile']
    require(board['kernel']['defconfig'] == board['package']['defconfig'][profile] == 'nx769j_defconfig',
            'Inconsistent release configuration')
    for command in board['kernel']['archives']:
        name = command.split()[0]
        if not name.startswith('component:'):
            path = name.removeprefix('device:scripts/')
            require((DEVICE / 'scripts' / path).is_file() or (core / 'scripts' / path).is_file(), name)
    for line in (DEVICE / 'patches/xnu/series').read_text().splitlines():
        path = line.partition('#')[0].strip()
        if path:
            require((DEVICE / 'patches/xnu' / path).is_file(), path)
    payload = board['payload']
    args = payload['kernel_args']
    size = len(' '.join(args).encode())
    require(size < 1000 and {'gpu-addon=1', 'gpu-metal=1', 'fb-gpu=1', 'nx769j-ufs-ro=1'} <= set(args),
            'Kernel arguments violate the NX769J release contract')
    require(board['arch']['page_size'] == 16384 and payload['runtime']['gpu_backend'] == 'native'
            and (DEVICE / payload['runtime']['tool']).is_file(), 'NativeMetal runtime mismatch')
    print(f'NX769J template, source pins and release inputs OK ({size} argument bytes)')


if __name__ == '__main__':
    main()
