#!/usr/bin/env python3
"""Build the resident HFSX archive from the same pinned reference as APFS."""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile


REV = '2399474bf91ca7bde0b535b628e609440dfd3cf6'
BASE = 'patches/xnu-12377'
REL = BASE + '/added/bsd/hfs'
LIST = BASE + '/hfs-t117.patch'
PATCH = 'package/storage/Nx769jHfsJournal.patch'
EXPLICIT_D = 'package/storage/Nx769jHfsExplicitD.patch'
BV4 = 'package/storage/Nx769jHfsBv4.patch'
SHADOW_BUDGET = 'package/storage/Nx769jHfsShadowBudget.patch'
RECIPE = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json'
LIB = 'libNX769JHfs.a'
REGISTRATION = {'_hfs_vfsops', '_hfs_vnodeop_opv_desc', '_hfs_specop_opv_desc', '_hfs_fifoop_opv_desc'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def explicit_d_enabled(env):
    """Keep the attribute experiment confined to a volatile HFSX overlay."""
    value = env.get('NX769J_HFS_EXPLICIT_D', '0')
    if value not in ('0', '1'):
        raise ValueError('Invalid NX769J_HFS_EXPLICIT_D selection')
    if value == '1' and env.get('NX769J_HFS_SHADOW') != '1':
        raise ValueError('Explicit D requires the shadow transport')
    return value == '1'


def bv4_enabled(env):
    grown = env.get('NX769J_HFS_16G', '0')
    shadow = env.get('NX769J_HFS_SHADOW', '0')
    value = env.get('NX769J_HFS_BV4', '0')
    expand = env.get('NX769J_HFS_SHADOW_GROW', '0')
    pack = env.get('NX769J_HFS_SHADOW_PACK', '0')
    if any(bit not in ('0', '1') for bit in (value, grown, shadow, expand, pack)):
        raise ValueError('Invalid HFSX transport or reader selection')
    if pack == '1' and expand != '1':
        raise ValueError('RAM packing requires the volatile growth profile')
    if expand == '1' and (grown != '0' or shadow != '1' or value != '1' or
            env.get('XNU_RESIDENT_IO') != '1' or env.get('NX769J_APFS_APP_ALIAS') != '1' or
            env.get('NX769J_WIDGET_LS_SHADOW','0') not in ('0','1') or
            (env.get('NX769J_WIDGET_LS_SHADOW') == '1' and env.get('NX769J_ROOT_IDENTITY') != '1') or
            any(env.get(k, '0') != '0' for k in ('NX769J_CALENDAR_CACHE',
                                                'NX769J_HFS_BV4_PROBE', 'NX769J_LS_R281_SLOT'))):
        raise ValueError('Native shadow growth requires the original HFSX alias shadow')
    if grown == '1' and (value != '1' or env.get('NX769J_APFS_APP_ALIAS') != '1' or
                         env.get('NX769J_HFS_BV4_PROBE', '0') != '0' or
                         env.get('NX769J_LS_R281_SLOT', '0') != '0'):
        raise ValueError('16 GiB HFSX requires the ordinary alias reader')
    if value == '1' and ((shadow != '1' and grown != '1') or
                         any(env.get('NX769J_HFS_' + name, '0') != '0'
                             for name in ('EXPLICIT_D', 'LS_REBUILD', 'SESSION_TRIAL',
                                          'LS_ARCHIVE', 'PERSONA_ARCHIVE'))):
        raise ValueError('The bv41 reader requires ordinary shadow or 16 GiB HFSX')
    return value == '1'


def stage(repo, device, work, *, explicit_d=False, bv4=False, shadow=False):
    """Extract the exact XNU source list and apply board fixes in isolation."""
    raw = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', REV, REL, LIST])
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(work, filter='data')
    root = work / BASE / 'added'
    sources = re.findall(r'^\+bsd/hfs/(\w+\.c)[ \t]+standard$', (work / LIST).read_text(), re.M)
    if len(sources) != 35 or set(sources) != {p.name for p in (work / REL).glob('*.c')}:
        raise ValueError('Unexpected HFS source list')
    # The board patch is relative to added/. Ignore any enclosing build repository.
    subprocess.run(['git', 'apply', '--unidiff-zero', '--whitespace=error', device / PATCH],
                   cwd=root, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)), check=True)
    if explicit_d and bv4:
        raise ValueError('Select only one HFSX experiment')
    if explicit_d or bv4:
        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error',
                        device / (EXPLICIT_D if explicit_d else BV4)],
                       cwd=root, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)), check=True)
    if shadow:
        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', device / SHADOW_BUDGET],
                       cwd=root, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)), check=True)
    return [work / REL / name for name in sources]


def symbols(lib, flag):
    lines = subprocess.check_output(['llvm-nm', '-j', flag, lib], text=True).splitlines()
    return {line for line in lines if line and not line.endswith(':')}


def validate_target(record):
    if ('--target=arm64e-apple-ios27.0' not in record['arguments'] or
            os.environ.get('UNIXNU_IPSW_BUILD') != '24A446' or
            os.environ.get('UNIXNU_XNU_ARCH') != 'arm64e' or os.environ.get('UNIXNU_IOS_VERSION') != '27.0'):
        raise ValueError('Expected 24A446 arm64e iOS 27.0 BSD build environment')


def build(tree, device, out, *, fuxi_shadow=False):
    tree, device, out = tree.resolve(), device.resolve(), out.resolve()
    repo = Path(os.environ.get('NX769J_REFERENCE', device / '3rds/nx789j-hakios-ios26'))
    recipe = tree / RECIPE
    record = json.loads(recipe.read_text().strip().rstrip(','))
    validate_target(record)
    sys.path.insert(0, str(tree / 'scripts'))
    compiler = runpy.run_path(str(tree / 'scripts/build-nx769j-battery.py'))['compile_command']
    check_object = runpy.run_path(str(tree / 'scripts/kernel_target.py'))['check_object']
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        explicit_d = explicit_d_enabled(os.environ)
        bv4 = bv4_enabled(os.environ)
        shadow = os.environ.get('NX769J_HFS_SHADOW') == '1'
        if fuxi_shadow:
            if explicit_d or os.environ.get('XNU_RESIDENT_IO') == '1' or any(
                    os.environ.get(k, '0') != '0' for k in ('NX769J_HFS_SHADOW_GROW','NX769J_HFS_SHADOW_PACK')):
                raise ValueError('Incompatible Fuxi shadow profile')
            bv4 = shadow = True
        sources = stage(repo, device, work, explicit_d=explicit_d, bv4=bv4, shadow=shadow)

        def compile_one(src):
            obj = work / (src.stem + '.o')
            cmd = compiler(record, obj, src, tree)
            cmd += ['-I', str(src.parent.parent), '-mstrict-align', '-mgeneral-regs-only',
                    f'-ffile-prefix-map={work}=nx769j-resident-hfs']
            # The pinned defragmentation size comparison mixes off_t and uint64_t.
            if src.name == 'hfs_vnops.c':
                cmd.append('-Wno-error=sign-compare')
            result = subprocess.run(cmd, cwd=record['directory'], stderr=subprocess.PIPE)
            if result.stderr:
                sys.stderr.buffer.write(result.stderr)
            result.check_returncode()
            check_object(obj.read_bytes(), src.name)
            return obj

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            objects = list(pool.map(compile_one, sources))
        lib = work / LIB
        subprocess.run(['llvm-ar', '--format=darwin', 'rcsD', lib, *objects], check=True)
        undefined = symbols(lib, '-u')
        exports = symbols(lib, '-gU')
        if not REGISTRATION <= exports:
            raise ValueError('Incomplete HFS vnode or VFS registration')
        if ('_nx769j_hfs_d_mount' in undefined) != explicit_d:
            raise ValueError('HFSX attribute policy does not match the compiled objects')
        if ('_nx769j_hfs_bv4_fileid' in exports) != bv4:
            raise ValueError('HFSX file identity helper does not match the reader selection')
        if ('_nx769j_hfs_shadow_budget' in undefined) != shadow:
            raise ValueError('HFSX space accounting does not match the transport')
        report = {'reference': REV, 'path': REL, 'files': [p.name for p in sources],
                  'journal_patch_sha256': digest(device / PATCH), 'recipe_sha256': digest(recipe),
                  'archive_sha256': digest(lib), 'external_symbols': sorted(undefined - exports)}
        if explicit_d:
            report['explicit_d_sha256'] = digest(device / EXPLICIT_D)
        if bv4:
            report['bv4_sha256'] = digest(device / BV4)
        if shadow:
            report['shadow_budget_sha256'] = digest(device / SHADOW_BUDGET)
        if fuxi_shadow or os.environ.get('NX769J_HFS_16G') == '1':
            report['hfs_blocks'] = 4194304
        if os.environ.get('NX769J_HFS_SHADOW_GROW') == '1':
            if '_hfs_extendfs' not in exports:
                raise ValueError('The selected HFS implementation cannot grow the shadow')
            report.update(shadow_grow=True, base_blocks=786432, media_blocks=4194304)
        (work / 'hfs.json').write_text(json.dumps(report, indent=2) + '\n')
        lib.replace(out / LIB)
        (work / 'hfs.json').replace(out / 'hfs.json')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--device', type=Path, default=os.environ.get('UNIXNU_DEVICE'))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if not args.device:
        parser.error('Specify --device or UNIXNU_DEVICE')
    build(args.tree, args.device, args.out or args.tree / 'build/resident-hfs')
