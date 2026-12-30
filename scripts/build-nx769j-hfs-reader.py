#!/usr/bin/env python3
"""Build matching BSD mount and bv41 objects for shadow or grown HFSX."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

DEVICE = Path(__file__).resolve().parents[1]
HFS = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-hfs.py'))
OBJECTS = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
AIR_INCLUDE = 'NX769jAirSeedData.inc'
AIR_R344 = 'd9eee7414d862a86588dd980cc096c10d9e884402afec80510150657a258c4ac'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def air_header(env):
    """Admit only the exact private R344 data include on an isolated shadow."""
    path = env.get('NX769J_AIR_SEED')
    if not path:
        return None
    if (env.get('NX769J_AIR_CAPTURE', '0') != '0' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('NX769J_METAL_PROFILE') != 'r272' or env.get('NX769J_ORDERLY_EDL') != '1' or
            env.get('NX769J_HFS_SHADOW_GROW') != '1' or widget_options(env) != (True, 1)):
        raise ValueError('R272 AIR seed requires the original grown registration shadow')
    src = Path(path)
    if (not src.is_absolute() or src.name != AIR_INCLUDE or src.is_symlink() or
            not src.is_file() or src.stat().st_size != 1093988):
        raise ValueError('Missing private R344 AIR include')
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != AIR_R344:
        raise ValueError('Unrecognized R344 AIR include')
    return data


def widget_options(env, probe=False):
    """Select either the RAM trial or the separately armed physical repair."""
    widget = env.get('NX769J_WIDGET_LS_SHADOW', '0')
    identity = env.get('NX769J_ROOT_IDENTITY', '0')
    refresh = env.get('NX769J_WIDGET_REFRESH', '0')
    repair = env.get('NX769J_WIDGET_LS_PERSIST', '0')
    if repair != '0':
        required = ('NX769J_HFS_16G', 'NX769J_ORDERLY_EDL', 'XNU_RESIDENT_DRIVERS')
        excluded = ('NX769J_HFS_SHADOW', 'NX769J_HFS_SHADOW_GROW', 'NX769J_HFS_SHADOW_PACK',
                    'NX769J_AIR_CAPTURE', 'NX769J_CALENDAR_CACHE', 'NX769J_HFS_BV4_PROBE')
        if (repair != '1' or probe or identity != '3' or widget != '0' or refresh != '0' or
                env.get('UNIXNU_IPSW_BUILD') != '24A446' or env.get('NX769J_AIR_SEED') or
                any(env.get(key) != '1' for key in required) or
                any(env.get(key, '0') != '0' for key in excluded)):
            raise ValueError('Widget repair requires the dedicated physical 16 GiB profile')
    if widget not in ('0', '1') or identity not in ('0', '1', '2', '3') or refresh not in ('0','1'):
        raise ValueError('Invalid LaunchServices or union identity selection')
    if refresh == '1' and (widget != '1' or env.get('NX769J_HFS_SHADOW_GROW') != '1'):
        raise ValueError('Combined widget refresh requires registration on the grown RAM disk')
    if widget == '1' and identity != '1':
        raise ValueError('Widget registration needs the verified root identity')
    if identity == '3':
        if (probe or not HFS['bv4_enabled'](env) or env.get('XNU_RESIDENT_IO') != '1' or
                env.get('NX769J_APFS_APP_ALIAS') != '1' or any(env.get(k, '0') != '0' for k in
                ('NX769J_HFS_BV4_PROBE', 'NX769J_CALENDAR_CACHE', 'NX769J_LS_R281_SLOT'))):
            raise ValueError('OS root projection requires an ordinary resident HFSX alias view')
    elif identity != '0':
        required = ('XNU_RESIDENT_IO', 'NX769J_HFS_SHADOW', 'NX769J_HFS_BV4', 'NX769J_APFS_APP_ALIAS')
        excluded = ('NX769J_HFS_16G', 'NX769J_HFS_BV4_PROBE', 'NX769J_CALENDAR_CACHE',
                    'NX769J_HFS_EXPLICIT_D', 'NX769J_HFS_SESSION_TRIAL', 'NX769J_HFS_LS_ARCHIVE',
                    'NX769J_HFS_LS_REBUILD', 'NX769J_HFS_PERSONA_ARCHIVE', 'NX769J_LS_R281_SLOT')
        if (probe or any(env.get(k) != '1' for k in required) or
                any(env.get(k, '0') != '0' for k in excluded)):
            raise ValueError('Widget and identity trials need an isolated 3 GiB shadow')
    return widget == '1', int(identity)


def samples(manifest):
    """Limit the diagnostic to one bounded file per encoding from this snapshot."""
    if manifest.get('source_sha256') != '2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e':
        raise ValueError('Expected the R291b HFSX snapshot')
    result = []
    for kind, inode, size in ((15, 26743, 16456), (16, 26704, 2793992)):
        row, = [r for r in manifest['files'] if r['inode'] == inode]
        digest_bytes = bytes.fromhex(row['logical_sha256'])
        if row['kind'] != kind or row['size'] != size or len(digest_bytes) != 32:
            raise ValueError('Unexpected HFSX sample')
        data = ','.join('0x%02x' % v for v in digest_bytes)
        result.append(f'    {{{inode}, {kind}, {size}, {{{data}}}}},')
    return '\n'.join(result) + '\n'


def compile_inputs(tree, xnu, baseline, out, probe_manifest=None):
    widget, identity = widget_options(os.environ, probe_manifest is not None)
    reader = HFS['bv4_enabled'](os.environ)
    grown = os.environ.get('NX769J_HFS_16G') == '1'
    shadow = os.environ.get('NX769J_HFS_SHADOW') == '1'
    cache = os.environ.get('NX769J_CALENDAR_CACHE', '0')
    if cache not in ('0', '1') or (cache == '1' and
            (not shadow or grown or not reader or probe_manifest or
             os.environ.get('NX769J_APFS_APP_ALIAS') != '1')):
        raise ValueError('Calendar cache recovery requires the isolated alias reader')
    if not (shadow or grown) or HFS['explicit_d_enabled'](os.environ):
        raise ValueError('Expected ordinary shadow or 16 GiB HFSX')
    storage = DEVICE / 'package/storage'
    entries = baseline.read_text().splitlines()
    sys.path.insert(0, str(tree / 'scripts'))
    check = runpy.run_path(str(tree / 'scripts/kernel_target.py'))['check_object']
    out.mkdir(parents=True, exist_ok=True)
    files = [storage / name for name in ('Nx769jBv41.inc', 'Nx769jHfsCompression.inc')]
    record = {'reader': reader, 'baseline_sha256': digest(baseline), 'objects': {},
              'headers': {p.name: digest(p) for p in files} if reader else {}}
    if grown:
        record['hfs_mode'] = 'shadow-16g' if shadow else 'persistent-16g'
    if os.environ.get('NX769J_HFS_SHADOW_GROW') == '1':
        if probe_manifest:
            raise ValueError('Shadow growth excludes the reader probe')
        record['shadow_grow'] = True
        if os.environ.get('NX769J_HFS_SHADOW_PACK') == '1':
            record['shadow_pack'] = True
            record['headers']['Nx769jHfsShadow.h'] = digest(storage / 'Nx769jHfsShadow.h')
        for name in ('Nx769jHfsShadowGrow.inc', 'Nx769jHfsWindow.h'):
            record['headers'][name] = digest(storage / name)
    if cache == '1':
        record['headers']['Nx769jCalendarCache.inc'] = digest(storage/'Nx769jCalendarCache.inc')
    repair = os.environ.get('NX769J_WIDGET_LS_PERSIST') == '1'
    if repair or widget:
        for name in ('Nx769jWidgetLsCommon.inc', 'Nx769jUfsShutdown.h'):
            record['headers'][name] = digest(storage/name)
    if repair:
        record['widget_ls_persist'] = True
        for name in ('Nx769jWidgetLsPersist.inc', 'Nx769jHfsWindow.h', 'Nx769jCalendarCache.inc'):
            record['headers'][name] = digest(storage/name)
    if widget:
        record['headers']['Nx769jWidgetLsShadow.inc'] = digest(storage/'Nx769jWidgetLsShadow.inc')
        if os.environ.get('NX769J_WIDGET_REFRESH') == '1':
            record['widget_refresh'] = True
            record['headers']['Nx769jCalendarCache.inc'] = digest(storage/'Nx769jCalendarCache.inc')
    if identity:
        record.update(widget_ls_shadow=widget, root_identity=identity)
    seed = air_header(os.environ)
    if seed is not None:
        if probe_manifest or not shadow or not reader or grown:
            raise ValueError('AIR seed requires the 3 GiB physical base')
        header = out / AIR_INCLUDE
        with header.open('xb') as f:
            f.write(seed)
        header.chmod(0o600)
        record['air_seed'] = True
        record['headers'][AIR_INCLUDE] = AIR_R344
        for name in ('Nx769jAirRecord.h', 'Nx769jAirSeed.inc'):
            record['headers'][name] = digest(storage / name)
    if probe_manifest:
        if grown or not reader or digest(probe_manifest) != '0c81d0941bf20423c4b696489f21c07b80159cac2f74e3f0bc66fb15c7f7bc8c':
            raise ValueError('Probe requires the shadow reader and pinned logical file manifest')
        header = out / 'Nx769jBv4Samples.inc'
        header.write_text(samples(json.loads(probe_manifest.read_bytes())))
        record['probe_manifest_sha256'] = digest(probe_manifest)
        for path in (header, storage / 'Nx769jHfsReadProbe.inc'):
            record['headers'][path.name] = digest(path)
    for name in ('kern_exec', 'decmpfs'):
        src = xnu / 'bsd/kern' / (name + '.c')
        if 'NX769J_HFS_BV4' not in src.read_text():
            raise ValueError(f'Missing HFSX reader patch in {src}')
        if grown and name == 'kern_exec' and 'NX769J HFSX bv41 geometry=16GiB' not in src.read_text():
            raise ValueError('Reapply the 16 GiB HFSX mount patch to the matching XNU tree')
        dest = out / (name + '.o')
        recipe = tree / OBJECTS / (name + '.o.json')
        rec = json.loads(recipe.read_text().strip().rstrip(','))
        HFS['validate_target'](rec)
        cmd = rec['arguments'].copy()
        defines = [v[2:] if v.startswith('-D') else v for i, v in enumerate(cmd)
                   if len(v) > 2 and (v.startswith('-D') or (i and cmd[i-1] == '-D'))]
        if (cmd.count(rec['file']) != 1 or cmd.count('-o') != 1 or
                'NX769J_RESIDENT_IO=1' not in defines or
                any(v.startswith(('NX769J_HFS_', 'NX769J_WIDGET_', 'NX769J_ORDERLY_EDL',
                                  'NX769J_ROOT_IDENTITY', 'NX769J_AIR_')) for v in defines) or
                any(v.startswith(('-M', '-serialize', '-fmodule', '-fprofile'))
                    for v in cmd)):
            raise ValueError(f'Unexpected Resident compile record for {src}')
        cmd[cmd.index(rec['file'])] = str(src)
        cmd[cmd.index('-o') + 1] = str(dest)
        cmd += ['-iquote', str(Path(rec['file']).parent), '-iquote', str(storage),
                '-Wno-unknown-warning-option', '-Wno-sign-compare', '-Wno-unused-but-set-variable']
        if shadow:
            cmd.append('-DNX769J_HFS_SHADOW=1')
        if grown:
            cmd.append('-DNX769J_HFS_16G=1')
        if reader:
            cmd.append('-DNX769J_HFS_BV4=1')
        if name == 'kern_exec':
            if repair:
                if '#include "Nx769jWidgetLsPersist.inc"' not in src.read_text():
                    raise ValueError('Missing physical widget repair patch')
                cmd += ['-DNX769J_WIDGET_LS_PERSIST=1', '-DNX769J_ROOT_IDENTITY=3',
                        '-DNX769J_ORDERLY_EDL=1']
            if seed is not None:
                if ('#include "Nx769jAirSeed.inc"' not in src.read_text() or
                        (storage / AIR_INCLUDE).exists() or digest(header) != AIR_R344):
                    raise ValueError('Missing or inconsistent R344 seed inputs')
                cmd += ['-DNX769J_AIR_SEED=1', '-iquote', str(out)]
            if record.get('shadow_grow'):
                if '#include "Nx769jHfsShadowGrow.inc"' not in src.read_text():
                    raise ValueError('Missing the shadow growth mount patch')
                cmd.append('-DNX769J_HFS_SHADOW_GROW=1')
            if widget:
                if '#include "Nx769jWidgetLsShadow.inc"' not in src.read_text():
                    raise ValueError('Missing widget LS shadow patch')
                cmd.append('-DNX769J_WIDGET_LS_SHADOW=1')
                if record.get('widget_refresh'):
                    if 'NX769J WIDGET refresh moved=' not in src.read_text():
                        raise ValueError('Missing combined widget refresh patch')
                    cmd.append('-DNX769J_WIDGET_REFRESH=1')
            if cache == '1':
                if 'Nx769jCalendarCache.inc' not in src.read_text():
                    raise ValueError('Missing calendar cache patch')
                cmd.append('-DNX769J_CALENDAR_CACHE=1')
            cmd += ['-DNX769J_APFS_APP_ALIAS=1', '-DNX769J_HFS_PREBOOT=1',
                    '-DNX769J_APP_DIRECTORY=1', '-DNX769J_COLD_SAFARI_INFO_ID=0x0fffffff000874fdULL']
        elif reader:
            cmd += ['-I', str(xnu / 'osfmk')]
            if probe_manifest:
                cmd += ['-DNX769J_HFS_BV4_PROBE=1', '-iquote', str(out)]
        index, = [n for n, item in enumerate(entries) if Path(item).name == dest.name]
        with (out / (name + '.log')).open('wb') as log:
            subprocess.run(cmd, cwd=rec['directory'], stdout=log, stderr=log, check=True)
        check(dest.read_bytes(), dest.name)
        entries[index] = str(dest)
        info = {'cmd': cmd, 'sha256': digest(dest), 'source_sha256': digest(src),
                'recipe_sha256': digest(recipe)}
        (out / (name + '.json')).write_text(json.dumps(info, indent=2) + '\n')
        record['objects'][name] = info['sha256']
    (out / 'link.filelist').write_text('\n'.join(entries) + '\n')
    record['filelist_sha256'] = digest(out / 'link.filelist')
    (out / 'reader.json').write_text(json.dumps(record, indent=2) + '\n')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tree', 'xnu', 'baseline', 'out'):
        parser.add_argument('--' + name, required=True, type=lambda p: Path(p).resolve())
    parser.add_argument('--probe-manifest', type=Path, help='Optional R291b logical hashes for two readbacks')
    print(json.dumps(compile_inputs(**vars(parser.parse_args())), indent=2))
