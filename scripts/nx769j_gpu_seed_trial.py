#!/usr/bin/env python3
"""Stage an isolated R272 NativeMetal control or one optional source trial."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT/'patches/nativemetal/ios27'
TRIAL = PATCHES/'experiments/0010-nx769j-compact-seeds.patch'
WRITER = PATCHES/'experiments/0010-nx769j-defer-writer.patch'
PIN = '24d15979cf470f90b312c2c5db42f41a80638e0b'
SERIES_SHA = '927133a91cc82d126fa1f53e93984367c3aa8f53accb762a490c38e9995c3ad9'
FILES = {'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm', 'rust/native-metal-v2-ffi/src/lib.rs'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stage(repo, out, compact, defer_writer=False):
    if compact and defer_writer:
        raise ValueError('Choose one NativeMetal experiment per source tree')
    pins = json.loads((ROOT/'scripts/data/nx769j-nativemetal.json').read_bytes())
    fetch = runpy.run_path(str(ROOT/'scripts/fetch-nx769j-nativemetal.py'))
    patches = fetch['read_series'](PATCHES)
    series = [(p.name, digest(p.read_bytes().replace(b'\r\n', b'\n'))) for p in patches]
    if pins['nativemetal']['commit'] != PIN or digest(json.dumps(series).encode()) != SERIES_SHA:
        raise ValueError('Review the NativeMetal pin and the R272 series before staging a trial')
    if out.exists():
        raise FileExistsError(f'Choose a fresh source directory for {out}')
    # Use committed blobs only. Never update a checkout, an existing bundle or a cached output.
    raw = subprocess.check_output(['git', '-c', 'core.autocrlf=false', '-C', str(repo),
                                   'archive', '--format=tar', PIN])
    out.mkdir(parents=True, exist_ok=False)
    source = out/'NativeMetal'
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(source, filter='data')
    if compact:
        patches.append(TRIAL)
    if defer_writer:
        patches.append(WRITER)
    names, applied = set(), {}
    for path in patches:
        diff = path.read_bytes().replace(b'\r\n', b'\n')
        changed = set(re.findall(r'^\+\+\+ b/(.+)$', diff.decode(), re.M))
        if path == TRIAL and changed != FILES:
            raise ValueError('Unexpected file in compact seed trial')
        if path == WRITER and changed != {'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm'}:
            raise ValueError('Unexpected file in deferred writer trial')
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index',
                        '--whitespace=error' if path in (TRIAL, WRITER) else '--whitespace=nowarn', '-'],
                       input=diff, cwd=source, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(out)))
        names.update(changed)
        applied[path.name] = digest(diff)
    outputs = {name: digest((source/name).read_bytes()) for name in sorted(names)}
    state = dict(series=applied, outputs=outputs)
    (source/'.unixnu-ios27-patches.json').write_text(json.dumps(state, indent=2)+'\n', encoding='utf-8')
    packed = out/'sources.tar.gz'
    with tarfile.open(packed, 'x:gz') as archive:
        archive.add(source, arcname='NativeMetal')
    state.update(pin=PIN, compact_seeds=compact, sha256=digest(packed.read_bytes()))
    if defer_writer:
        state['defer_direct_writer'] = True
    (out/'sources.json').write_text(json.dumps(state, indent=2)+'\n', encoding='utf-8')
    return state


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True, help='local NativeMetal git repository')
    parser.add_argument('--out', type=Path, required=True, help='new directory for one source package')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compact-seeds', action='store_true', help='apply the compact Method 19 seed trial')
    mode.add_argument('--defer-direct-writer', action='store_true',
                      help='defer eligible queued IOSurface writer retirement after submission')
    args = parser.parse_args()
    try:
        result = stage(args.repo.resolve(), args.out.resolve(), args.compact_seeds, args.defer_direct_writer)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(f"{args.out/'sources.tar.gz'}  {result['sha256']}")
