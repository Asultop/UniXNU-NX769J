#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""D94AP graphics stage adapted from UniXNU-fuxi build-fuxi-runtime.py."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

def run(*command, **kwargs):
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def script(name, *args, **kwargs):
    run(sys.executable, ROOT / 'scripts' / name, *args, **kwargs)


def bundle_cdhash(path, options=()):
    detail = subprocess.run(
        ['codesign', '--display', '--verbose=4', *options, str(path)],
        check=True, capture_output=True, text=True,
    ).stderr
    match = re.search(r'^CDHash=([0-9a-f]{40})$', detail, re.M)
    if not match:
        raise SystemExit(f'no CDHash for {path}')
    return match[1]


def verified_cdhash(path, detached=None):
    options = ['--detached', str(detached)] if detached else []
    run('codesign', '--verify', '--strict', *options, path)
    return bundle_cdhash(path, options)


def addon_hashes(path, work, system_executables=None):
    data = path.read_bytes()
    if data[:8] != b'NGPUADD2' or len(data) < 24 or struct.unpack_from('<Q', data, 16)[0] != len(data):
        raise SystemExit('invalid NGPUADD2 addon')
    at, executables, system = 24, [], []
    for _ in range(struct.unpack_from('<I', data, 8)[0]):
        length, mode, size, packed = struct.unpack_from('<IIQQ', data, at)
        at += 24
        name = data[at:at + length - 1].decode()
        if not 1 < length <= 160 or name.startswith('/') or '..' in Path(name).parts:
            raise SystemExit(f'invalid addon path: {name}')
        at += (length + 7) & ~7
        body = zlib.decompress(data[at:at + packed])
        at += (packed + 7) & ~7
        if len(body) != size:
            raise SystemExit(f'invalid addon entry size: {name}')
        output = work / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(body)
        output.chmod(mode & 0o777)
        if body[:4] in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'):
            unchanged = (system_executables or {}).get(name)
            if unchanged and hashlib.sha256(body).hexdigest() != unchanged:
                raise ValueError('original system executable changed in addon: ' + name)
            (system if unchanged else executables).append(output)
    if at != len(data) or not executables:
        raise SystemExit('invalid addon length or no executables')
    hashes = [verified_cdhash(executable) for executable in executables]
    hashes += [bundle_cdhash(executable) for executable in system]
    cache = work / 'xpc/launchd.plist'
    if cache.is_file():
        signature = cache.with_suffix('.plist.sig')
        if not signature.is_file():
            raise SystemExit('owner launchd cache requires its detached signature')
        hashes.append(verified_cdhash(cache, signature))
    return sorted(set(hashes))


def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    parser.add_argument('--graphics-only', action='store_true',
                        help='Build an isolated GPU test artifact without a Data seed')
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    ROOT = Path(request['tree']).resolve()
    device = Path(request['device']).resolve()
    out = Path(request['output']).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (request['target'], request['build'], request['gpu_backend'], request['page_size']) != (
            'ios27', '24A446', 'native', 16384):
        raise SystemExit('Requires the 16K D94AP 24A446 NativeMetal profile')
    if request.get('gpu_addon') or request.get('trust_cache') or not request.get('gpu_addon_enabled', True):
        raise SystemExit('External or disabled GPU artifacts are unsupported')
    if not args.graphics_only:
        seed = Path(request['data_ramdisk']).resolve()
        with seed.open('rb') as f:
            if f.read(8) != b'DBRDISK1':
                raise SystemExit('A verified NX769J Data seed is required')
    modules = [Path(path).resolve() for path in request['trust_modules']]
    if [hashlib.sha256(p.read_bytes()).hexdigest() for p in modules] != [
        'fae85d2ca3acc67697115bb68fe7a183da3a24c2f7740c03e19f70b181f246f0',
        '8469ea9ef4e1d316bea2dd52e48f46873ad4d8a3d44b7894af0df00728edbcc6',
    ]:
        raise SystemExit('D94AP StaticTrustCache and SystemTrustCache mismatch')
    os.environ['UNIXNU_PAGE_SIZE'] = '16384'
    if os.environ.get('UNIXNU_IOS_AIR_CACHE', '0') != '0':
        raise SystemExit('D94AP AIR cache needs a mounted OS image')
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        plugin = work / 'native'
        bundle = plugin / 'NativeAdrenoMetal.bundle'
        script('build-native-metal-plugin.py', '--source', device / 'drivers/NativeMetal',
               '--target', 'ios27', '--pagesize', '16384', '--out', bundle,
               '--work', work / 'build', '--no-seed-cache')
        cdhash = verified_cdhash(bundle)
        addon = work / 'gpuaddon.bin'
        script('make-gpu-addon.py', '--publish', '--no-daemon', addon,
               env=dict(os.environ, ADRENO_PLUGIN_DIR=str(plugin)))
        hashes = addon_hashes(addon, work / 'verify')
        if cdhash not in hashes:
            raise SystemExit('Plugin CDHash absent from the published addon')
        original = work / 'stock.cache'
        trust = work / 'owner.cache'
        script('bundle-ipsw-trust.py', original, *modules)
        script('trust-append-module.py', original, trust, *hashes)
        summary = dict(page_size=16384, build='24A446', owner_cdhashes=hashes,
                       addon_sha256=hashlib.sha256(addon.read_bytes()).hexdigest(),
                       trust_sha256=hashlib.sha256(trust.read_bytes()).hexdigest())
        for item in (addon, trust):
            item.replace(out / item.name)
        (out / 'gpuaddon.json').write_text(json.dumps(summary, indent=2) + '\n')
        if args.graphics_only:
            shutil.copytree(bundle, out / bundle.name, dirs_exist_ok=False)
        else:
            report = dict(data_ramdisk=str(seed), gpu_addon=str(out / addon.name),
                          trust_cache=str(out / trust.name))
            (out / 'generated.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
