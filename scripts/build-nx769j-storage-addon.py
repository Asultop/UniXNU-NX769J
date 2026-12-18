#!/usr/bin/env python3
"""Build the D94AP SpaceAttribution cache overlay on a Mac with UniXNU tools."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
patch_cache = runpy.run_path(str(HERE / 'patch-launchd-device-tree.py'))['patch']
LABEL = 'com.apple.spaceattributiond'
JOB = '/System/Library/LaunchDaemons/' + LABEL + '.plist'
GATE = '_LimitLoadToDeviceTree'
PREFIX = 'nx769j-xpc-24A446'
STOCK = '81561bec7c7caa78c9bb1764085786e298dd49d549ec465a3af39ec97f24880b'
BASE_ADDON = 'cf3fa6aaea9c8f1b0d74dded4880af4fad0c2aca3fce97780580001a37324787'
BASE_TRUST = '555e1fc2bb9b1d85412c11de2ad124349d22a6a230ee807f6898080cb4250c1b'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def patch_job(original):
    job = original.get('LaunchDaemons', {}).get(JOB, {})
    require(job.get('Label') == LABEL and job.get(GATE) == ['filesystems:e-apfs'],
            'Unexpected 24A446 SpaceAttribution requirement')
    patched, paths = patch_cache(original, [LABEL])
    require(paths == [JOB], 'Unexpected launchd job selection')
    return patched


def modules(data):
    require(len(data) >= 4, 'Truncated trust bundle')
    count, = struct.unpack_from('<I', data)
    start = 4 + 4 * count
    require(0 < count <= 128 and start <= len(data), 'Invalid module count')
    offsets = [*struct.unpack_from(f'<{count}I', data, 4), len(data)]
    require(offsets[0] == start, 'Invalid trust module table')
    result = []
    for begin, end in zip(offsets, offsets[1:]):
        require(begin % 4 == 0 and begin + 24 <= end <= len(data), 'Invalid module bounds')
        version, _, entries = struct.unpack_from('<I16sI', data, begin)
        require(version == 2 and 24 + entries * 24 == end - begin, 'Invalid trust module')
        result.append(data[begin:end])
    return result


def verify_append(before, after, cdhash):
    old, new = modules(before), modules(after)
    require(new[:-1] == old, 'A prior trust module was changed')
    require(len(cdhash) == 20 and new[-1][24:] == cdhash + bytes([2, 0, 0, 0]),
            'Expected exactly one SHA-256 cache entry')


def build(args):
    cache, addon, trust = (path.read_bytes() for path in (args.cache, args.addon, args.trust))
    require(sha(cache) == STOCK and sha(addon) == BASE_ADDON and sha(trust) == BASE_TRUST,
            'Use the 24A446 stock cache and the R24 addon and trust bundle')
    original = plistlib.loads(cache)
    patched = patch_job(original)
    require(platform.system() == 'Darwin', 'Apple plutil and codesign are required')
    require(not args.out.exists(), 'Choose a new output directory')
    tools = args.unixnu.resolve() / 'scripts'
    runtime = runpy.run_path(str(tools / 'build-boot-runtime.py'))
    read_addon = runpy.run_path(str(tools / 'addon-add-dir.py'))['read']
    prior = read_addon(args.addon)
    require(all(path.split('/')[0] != PREFIX for path, _, _ in prior), 'Cache overlay already present')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temporary:
        work = Path(temporary)
        directory = work / PREFIX
        directory.mkdir()
        target = directory / 'launchd.plist'
        target.write_bytes(plistlib.dumps(patched, fmt=plistlib.FMT_XML, sort_keys=False))
        subprocess.run(['/usr/bin/plutil', '-convert', 'binary1', str(target)], check=True)
        require(plistlib.loads(target.read_bytes()) == patched, 'Platform serialization changed job data')
        signing = runtime['sign_launchd_cache'](target)
        signature = directory / 'launchd.plist.sig'
        require(runtime['verified_cdhash'](target, signature) == signing['cdhash'], 'Cache signature mismatch')
        for item in (target, signature):
            item.chmod(0o644)
        output = work / 'result'
        output.mkdir()
        new_addon, new_trust = output / 'gpuaddon', output / 'owner-trust.bundle'
        subprocess.run([sys.executable, tools / 'addon-add-dir.py', args.addon, new_addon, PREFIX, directory],
                       check=True)
        require(read_addon(new_addon) == prior + [(PREFIX + '/' + f.name, 0o644, f.read_bytes())
                                                  for f in (target, signature)], 'Addon content mismatch')
        subprocess.run([sys.executable, tools / 'trust-append-module.py', args.trust, new_trust,
                        signing['cdhash']], check=True)
        verify_append(trust, new_trust.read_bytes(), bytes.fromhex(signing['cdhash']))
        report = dict(build='24A446', stock_sha256=STOCK, jobs=len(original['LaunchDaemons']),
                      changed_job=JOB, removed_key=GATE, cache_sha256=sha(target.read_bytes()),
                      cache_bytes=target.stat().st_size, signature_bytes=signature.stat().st_size,
                      addon_sha256=sha(new_addon.read_bytes()), trust_sha256=sha(new_trust.read_bytes()),
                      prior_modules=len(modules(trust)), signing=signing, hardware_tested=False)
        (output / 'storage-addon.json').write_text(json.dumps(report, indent=2) + '\n')
        output.rename(args.out)
        return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('cache', 'addon', 'trust', 'unixnu', 'out'):
        cli.add_argument('--' + name, type=Path, required=True)
    print(json.dumps(build(cli.parse_args()), indent=2))
