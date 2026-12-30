#!/usr/bin/env python3
"""Stage and verify the pinned NX769J NativeMetal mainline sources."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
if os.environ.get('NX769J_TB_STACK','0') not in ('0','1'):
    raise ValueError('Invalid TB710FU stack choice')
TB_STACK = os.environ.get('NX769J_TB_STACK') == '1'
PINS = ROOT / 'scripts/data' / ('nx769j-nativemetal-tb710fu.json' if TB_STACK else 'nx769j-nativemetal-mainline.json')
TB_REVISIONS = {'NativeMetal':'7b8620cbd28a257d87d67d1ce3298dd4ad7f8911',
                'Adreno740':'0bd6c5e4528833401bd635224862c3f111587866'}
STAMP = '.unixnu-ios27-mainline.json'
BOARD = ROOT / 'patches/nativemetal/ios27'
# The signed R357 marker records the commit supplying the PAC tool. Keep
# that identity immutable across this specific catalog-only graphics update.
REVIEWED_CORE = '44ed3bf26dbbb74b9711cd4b975dabee67ca78bf'
SIGNED_CORE = 'fed8ee0afac76b60b02ef549c244bc39ec4dc63c'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(',', ':')).encode())


def pins():
    return json.loads(PINS.read_bytes())


def identity(spec):
    return dict(metal_profile='mainline', backend='NativeMetalV2', architecture='arm64e',
                build='24A446', target='ios-27.0.1-24A446',
                core_revision=spec['pac_rewriter']['commit'],
                nativemetal_revision=spec['nativemetal']['commit'],
                source_tree_sha256=spec['source_tree_sha256'],
                patch_series_sha256=spec['patch_series_sha256'], ca_note=spec['ca_note'],
                **spec['kernel'])


def matches_core(checkout, signed):
    return signed == SIGNED_CORE and checkout in (SIGNED_CORE, REVIEWED_CORE)


def marker(record):
    return ('NX769J.NativeMetal.mainline.' + fingerprint(record)).encode('ascii')


def tree(root):
    files = {}
    for file in root.rglob('*'):
        require(not file.is_symlink(), 'Unexpected link in NativeMetal source')
        if file.is_dir() or file == root / STAMP:
            continue
        require(file.is_file(), 'Unexpected special file in NativeMetal source')
        files[file.relative_to(root).as_posix()] = digest(file.read_bytes())
    return files


def series(spec):
    folder = ROOT / spec['nativemetal']['patches']
    names = (folder / 'series').read_text().splitlines()
    require(names and len(set(names)) == len(names) and
            all(Path(name).name == name and name.endswith('.patch') for name in names), 'Bad patch list')
    patches = [folder / name for name in names]
    actual = [[p.name, digest(p.read_bytes())] for p in patches]
    require(fingerprint(actual) == spec['patch_series_sha256'], 'NativeMetal patch series mismatch')
    return patches


def verify_source(root, spec):
    source = Path(root)
    require(spec == pins(), 'Unexpected mainline pins')
    series(spec)
    files = tree(source)
    require(len(files) == spec['source_count'] and fingerprint(files) == spec['source_tree_sha256'],
            'NativeMetal effective source tree mismatch')
    for name, sha in spec['board_inputs'].items():
        require(digest((BOARD / name).read_bytes()) == sha, 'NativeMetal board include or entitlement mismatch')
    record = identity(spec)
    require(json.loads((source / STAMP).read_bytes()) == record, 'NativeMetal source manifest mismatch')
    return record


def stage(core, abi, out):
    """Apply the series to a fresh archive. Never modify a submodule."""
    core, out = Path(core).resolve(), Path(out)
    spec = pins()
    record = identity(spec)
    def git(repo, *args):
        return subprocess.check_output(['git', '-C', repo, *args])
    checkout = git(core, 'rev-parse', 'HEAD').decode().strip()
    require(matches_core(checkout, record['core_revision']),
            'UniXNU mainline revision mismatch')
    require(digest(git(core, 'show', checkout + ':' + spec['pac_rewriter']['path'])) ==
            spec['pac_rewriter']['sha256'], 'Unexpected committed PAC tool')
    for name, field in [('NativeMetal', 'nativemetal_revision'), ('Adreno740', 'adreno740_revision')]:
        path = 'drivers/' + name
        if TB_STACK:
            # The ipados-27 workflow pins its driver and plugin independently
            # of the core gitlinks. Never change the active submodule HEADs.
            rev = TB_REVISIONS[name]
            require(record[field] == rev and
                    git(core/path, 'rev-parse', rev+'^{commit}').decode().strip()==rev,
                    'Wrong TB710FU workflow revision for '+name)
            continue
        row = git(core, 'ls-tree', checkout, path).decode().split()
        require(row == ['160000', 'commit', record[field], path] and
                git(core / path, 'rev-parse', 'HEAD').decode().strip() == record[field],
                'Unexpected mainline gitlink or checkout for ' + name)
    require(digest(Path(abi).read_bytes()) == record['kernel_abi_sha256'], 'Kernel driver ABI mismatch')
    require(digest((core / spec['pac_rewriter']['path']).read_bytes()) == spec['pac_rewriter']['sha256'],
            'Mainline PAC tool mismatch')
    require(not out.resolve().is_relative_to(core), 'Stage mainline sources outside the core checkout')
    patches = series(spec)
    raw = git(core / 'drivers/NativeMetal', 'archive', '--format=tar', record['nativemetal_revision'])
    out.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(out, filter='data')
    require(fingerprint(tree(out)) == spec['upstream_tree_sha256'], 'Unexpected upstream tree')
    # Do not discover a parent repository around the staging area.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(out.resolve().parent))
    for patch in patches:
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error', patch],
                       cwd=out, env=env, check=True)
    (out / STAMP).write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    return verify_source(out, spec)


def verify_inputs(source, spec, archives):
    record = verify_source(source, spec)
    require(set(spec['mesa_archives']) == set(spec['mesa_archive_sha256']), 'Mesa archive inventory')
    for name in spec['mesa_archives']:
        require(digest((archives / name).read_bytes()) == spec['mesa_archive_sha256'][name],
                'Unexpected arm64e Mesa archive ' + name)
    return record


def verify_build(manifest, files):
    """Bind both new signed Mach-O files to the same source and driver ABI."""
    import nx769j_metal_pair as pair
    spec = pins()
    series(spec)
    expected = identity(spec)
    require(manifest.get('mainline') == expected and manifest['pins'] == spec,
            'Wrong mainline build identity')
    require(Path(manifest['sdk']).name == 'iPhoneOS26.5.sdk', 'Wrong iOS SDK')
    pac = manifest['pac_boundary']
    require(pac['rewriter_sha256'] == spec['pac_rewriter']['sha256'] and
            pac['archive'] == 'libnative_metal_v2_ffi_pac.a' and
            Path(pac['link_map']).name == 'NativeAdrenoMetal.map', 'Wrong PAC build boundary')
    require(manifest['hardware_backend'] == {
        'iokit_imports': ['_IOServiceOpen', '_IOConnectCallStructMethod'],
        'native_exports': ['_nm_v2_device_create', '_nm_pm4_a740_emit_batch_inprocess_borrowed'],
    }, 'Wrong hardware backend')
    for name in (pair.PLUGIN, 'vktest'):
        require(files[name].count(marker(expected)) == 1, 'Missing mainline marker in ' + name)
    require(b'NX769J NATIVEPRESENT ready' in files[pair.PLUGIN], 'Missing board presenter')
    if TB_STACK:
        require(manifest.get('tb710fu_ycbcr') and b'nx_ub_stage' in files[pair.PLUGIN] and
                b'nx-ub=1\0' in files[pair.PLUGIN] and b'nx-writer=1\0' in files[pair.PLUGIN],
                'Missing TB710FU or D94AP presenter inputs')
    require(expected['ca_note'] is True and b'CAGetDebugOption\0' in files[pair.PLUGIN],
            'Missing CoreAnimation option query')
    return pair.validate(files, manifest)


def assemble(base, build):
    """Keep the pinned carrier's auxiliary payloads. Replace both GPU executables."""
    import nx769j_metal_pair as pair
    base, build = Path(base), Path(build)
    raw = pair.read_file(base, 'gpuaddon')
    trust = pair.read_file(base, 'trustcache')
    prior_json = pair.read_file(base, 'mac-build/build/manifest.json', 1 << 20)
    require((digest(raw), digest(trust), digest(prior_json)) ==
            (pair.BASE_ADDON, pair.BASE_TRUST, pair.BASE_MANIFEST), 'Wrong immutable carrier')
    entries = pair.decode_addon(raw)
    old_files = {k: entries['addons/' + k][1] for k in (pair.PLUGIN, pair.INFO, pair.SEAL)}
    old_files['nm-gpubench'] = old_files['vktest'] = entries['bin/vktest'][1]
    old = pair.validate(old_files, json.loads(prior_json, object_pairs_hook=pair.unique_object))
    build_json = pair.read_file(build, 'manifest.json', 1 << 20)
    manifest = json.loads(build_json, object_pairs_hook=pair.unique_object)
    files = {k: pair.read_file(build, 'signed/' + k) for k in pair.FILES}
    signed = verify_build(manifest, files)
    require(all(signed[k][2] == old[k][2] for k in signed),
            'Changed dependencies, requirements or entitlements')
    require(files[pair.INFO] == old_files[pair.INFO], 'Unexpected bundle properties')
    fresh = {'addons/' + k: files[k] for k in (pair.PLUGIN, pair.INFO, pair.SEAL)}
    fresh['bin/vktest'] = files['vktest']
    body = b''.join(pair.INLINE(k, v[0], fresh[k]) if k in fresh else v[2]
                    for k, v in entries.items())
    addon = raw[:16] + struct.pack('<Q', 24 + len(body)) + body
    packed = pair.decode_addon(addon)
    require(list(packed) == list(entries) and
            all(packed[k][:2] == (entries[k][0], data) for k, data in fresh.items()) and
            all(packed[k] == entries[k] for k in entries if k not in fresh),
            'Mainline addon round-trip failed')
    start, end = pair.OFFSETS[2:4]
    require(len(trust) == pair.OFFSETS[-1] and
            struct.unpack_from('<5I', trust) == (4, *pair.OFFSETS[:-1]) and
            trust[start:end] == pair.gpu_module(old[pair.PLUGIN][0], old['vktest'][0]),
            'Unexpected carrier trust layout')
    plugin_cd, probe_cd = signed[pair.PLUGIN][0], signed['vktest'][0]
    require(all(bytes.fromhex(cd) not in trust for cd in (plugin_cd, probe_cd)),
            'GPU identity already present in original trust cache')
    cache = trust[:start] + pair.gpu_module(plugin_cd, probe_cd) + trust[end:]
    report = dict(manifest['mainline'], build_manifest_sha256=digest(build_json),
                  gpuaddon_sha256=digest(addon), trustcache_sha256=digest(cache),
                  plugin_sha256=digest(files[pair.PLUGIN]), plugin_cdhash=plugin_cd,
                  plugin_pages=signed[pair.PLUGIN][1], vktest_sha256=digest(files['vktest']),
                  vktest_cdhash=probe_cd, entries=len(packed), gpuaddon_bytes=len(addon),
                  trustcache_bytes=len(cache), hardware_tested=False)
    return addon, cache, report


def verify_pair(base, build, out):
    import nx769j_metal_pair as pair
    addon, cache, report = assemble(base, build)
    out = Path(out)
    require(pair.read_file(out, 'gpuaddon') == addon and pair.read_file(out, 'trustcache') == cache and
            json.loads(pair.read_file(out, 'pair.json', 1 << 20),
                       object_pairs_hook=pair.unique_object) == report, 'Mainline pair mismatch')
    return report


def create_pair(base, build, out):
    out = Path(out)
    require(not out.exists() and not out.is_symlink() and
            not any(out.resolve().is_relative_to(Path(p).resolve()) for p in (base, build)),
            'Use a fresh pair output outside both inputs')
    addon, cache, report = assemble(base, build)
    out.mkdir()
    for name, data in (('gpuaddon', addon), ('trustcache', cache),
                       ('pair.json', (json.dumps(report, indent=2) + '\n').encode())):
        with (out / name).open('xb') as stream:
            stream.write(data)
    return verify_pair(base, build, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    source = commands.add_parser('source')
    source.add_argument('--core', type=Path, required=True)
    source.add_argument('--kernel-abi', type=Path, required=True)
    source.add_argument('--out', type=Path, required=True)
    for action in ('pair', 'verify'):
        sub = commands.add_parser(action)
        sub.add_argument('--base', type=Path, required=True)
        sub.add_argument('--build', type=Path, required=True)
        sub.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'source':
        result = stage(args.core, args.kernel_abi, args.out)
    else:
        action = create_pair if args.command == 'pair' else verify_pair
        result = action(args.base, args.build, args.out)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
