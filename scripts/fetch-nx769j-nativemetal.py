#!/usr/bin/env python3
"""Fetch the pinned NativeMetal V2 source and optionally the Mesa compiler source.

The checkout lives in a caller-selected cache directory. NativeMetal patches from
patches/nativemetal/ios27/series are applied in order and are idempotent.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

DEVICE = Path(__file__).resolve().parents[1]
DEFAULT_PINS = DEVICE / 'scripts/data/nx769j-nativemetal.json'
DEFAULT_OUT = DEVICE / '.cache/nativemetal-ios27'


def run(command, cwd=None):
    print('+', ' '.join(str(part) for part in command), flush=True)
    return subprocess.run(command, cwd=cwd, check=True)


def load_pins(path):
    pins = json.loads(Path(path).read_text(encoding='utf-8'))
    for name in ('nativemetal', 'mesa'):
        entry = pins.get(name, {})
        if not entry.get('repository') or not entry.get('commit'):
            raise SystemExit(f'{path}: missing {name} repository or commit')
    return pins


def checkout(repository, commit, directory, reset=False):
    directory = Path(directory)
    if not (directory / '.git').is_dir():
        if directory.exists() and any(directory.iterdir()):
            raise SystemExit(f'{directory} exists without .git; choose an empty --out directory')
        directory.parent.mkdir(parents=True, exist_ok=True)
        run(['git', 'clone', '--no-checkout', repository, str(directory)])
    remote = subprocess.run(['git', '-C', str(directory), 'remote', 'get-url', 'origin'],
                            capture_output=True, text=True)
    if remote.returncode == 0:
        if remote.stdout.strip() != repository:
            raise SystemExit(f'{directory}: origin is {remote.stdout.strip()!r}, expected {repository!r}')
    else:
        run(['git', '-C', str(directory), 'remote', 'add', 'origin', repository])
    run(['git', '-C', str(directory), 'fetch', '--tags', 'origin'])
    if reset:
        run(['git', '-C', str(directory), 'reset', '--hard', commit])
        run(['git', '-C', str(directory), 'clean', '-fd'])
    else:
        run(['git', '-C', str(directory), 'checkout', '--detach', commit])
    head = subprocess.check_output(['git', '-C', str(directory), 'rev-parse', 'HEAD'], text=True).strip()
    if head != commit:
        raise SystemExit(f'{directory}: HEAD is {head}, expected {commit}')
    return directory


def read_series(patch_dir):
    series = Path(patch_dir) / 'series'
    if not series.is_file():
        raise SystemExit(f'missing patch series: {series}')
    patches = []
    for raw in series.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        patch = Path(patch_dir) / line
        if not patch.is_file():
            raise SystemExit(f'missing patch listed in {series}: {patch}')
        patches.append(patch)
    return patches


def apply_series(directory, patch_dir):
    directory = Path(directory)
    patches = read_series(patch_dir)
    # Later patches can modify an earlier patch's reverse context. Record the
    # complete series and resulting source bytes to recognize the composed state.
    fingerprint = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in patches}
    stamp_path = directory / '.unixnu-ios27-patches.json'
    if stamp_path.is_file():
        stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
        if stamp.get('series') == fingerprint and all(
                (directory / name).is_file() and
                hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
                for name, digest in stamp.get('outputs', {}).items()) and stamp.get('outputs'):
            return [], [p.name for p in patches]
    applied = []
    skipped = []
    for patch in patches:
        reverse = subprocess.run(['git', '-C', str(directory), 'apply', '--reverse', '--check', str(patch)],
                                 capture_output=True)
        if reverse.returncode == 0:
            skipped.append(patch.name)
            continue
        subprocess.run(['git', '-C', str(directory), 'apply', '--check', str(patch)], check=True)
        subprocess.run(['git', '-C', str(directory), 'apply', str(patch)], check=True)
        applied.append(patch.name)
    names = set()
    import re
    for patch in patches:
        names.update(re.findall(r'^\+\+\+ b/(.+)$', patch.read_text(encoding='utf-8'), re.M))
    stamp = {'series': fingerprint, 'outputs': {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in sorted(names) if (directory / name).is_file()
    }}
    stamp_path.write_text(json.dumps(stamp, indent=2) + '\n', encoding='utf-8')
    return applied, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pins', type=Path, default=DEFAULT_PINS)
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    parser.add_argument('--mesa', action='store_true', help='also fetch the pinned Mesa source')
    parser.add_argument('--no-patches', action='store_true')
    parser.add_argument('--reset', action='store_true', help='discard local checkout changes before checkout')
    args = parser.parse_args()

    pins = load_pins(args.pins)
    args.out.mkdir(parents=True, exist_ok=True)
    nm_pin = pins['nativemetal']
    nm_dir = checkout(nm_pin['repository'], nm_pin['commit'], args.out / 'nativemetal', args.reset)
    if not args.no_patches:
        patch_dir = Path(nm_pin.get('patches', 'patches/nativemetal/ios27'))
        if not patch_dir.is_absolute():
            patch_dir = DEVICE / patch_dir
        applied, skipped = apply_series(nm_dir, patch_dir)
        print(f'patches: applied={applied} already-applied={skipped}')
    print(f'nativemetal {nm_pin["commit"]} -> {nm_dir}')
    if args.mesa:
        mesa_pin = pins['mesa']
        mesa_dir = checkout(mesa_pin['repository'], mesa_pin['commit'], args.out / 'mesa', args.reset)
        print(f'mesa {mesa_pin["commit"]} -> {mesa_dir}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
