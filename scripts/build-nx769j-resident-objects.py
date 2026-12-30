#!/usr/bin/env python3
"""Rebuild the 24A446 resident BSD and scheduler changes over a known file list.

NX769J_PI_TIMING=1 stages paired turnstile and timeout diagnostics. The
default keeps the selected tree's turnstile object and normal timeout code.
NX769J_CA_MESSAGES=1 adds private Mach message timing for the scripted GPU
worker. It requires NX769J_GPU_RUNNABLE=1 on the 24A446 mainline profile.
NX769J_CA_CLOCK=1 adds critical Mach timer timing to the same CA windows.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

READER = runpy.run_path(str(Path(__file__).with_name('build-nx769j-hfs-reader.py')))
APFS = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-apfs.py')))
RECLAIM = runpy.run_path(str(Path(__file__).with_name('nx769j_vm_reclaim.py')))
CDC_LOG = runpy.run_path(str(Path(__file__).with_name('nx769j_cdc_log.py')))
POSTER_IO = runpy.run_path(str(Path(__file__).with_name('nx769j_poster_io.py')))
SLICES = runpy.run_path(str(Path(__file__).with_name('nx769j_clutch_slices.py')))
PI = runpy.run_path(str(Path(__file__).with_name('nx769j_turnstile_timing.py')))
CA = runpy.run_path(str(Path(__file__).with_name('nx769j_ca_messages.py')))
CLOCK = runpy.run_path(str(Path(__file__).with_name('nx769j_ca_clock.py')))
OBJECT_ROOT = Path(READER['OBJECTS']).parents[1]
READER_UNITS = ('kern_exec', 'decmpfs')
EXTRA = {
    'kern_descrip': 'bsd/kern', 'kpi_vfs': 'bsd/vfs', 'ubc_subr': 'bsd/kern',
    'kern_exit': 'bsd/kern', 'task': 'osfmk/kern', 'sched_clutch': 'osfmk/kern',
    'waitq': 'osfmk/kern', 'timeout': 'osfmk/kern',
    'vfs_syscalls': 'bsd/vfs',
}
UNITS = (*READER_UNITS, *EXTRA)
LEGACY_UNITS = tuple(u for u in UNITS if u != 'vfs_syscalls')
ORDERLY = {'kern_shutdown': 'bsd/kern'}
IDENTITY = {'vfs_attrlist': 'bsd/vfs'}
PSET = {'lock_ticket': 'osfmk/kern'}
WFI = {'cpu': 'osfmk/arm64'}
BO_PREFIX = {'vm_pageout': 'osfmk/vm', 'IOMemoryDescriptor': 'iokit/Kernel'}
SYMBOL_IO = {'systemcalls': 'bsd/dev/arm'}
LOCAL_AST = {'thread_act': 'osfmk/kern'}
VM_RECLAIM = {'vm_reclaim': 'osfmk/vm'}
LOG_PACKET = {'subr_prf': 'bsd/kern'}
SLICE_PRIM = {'sched_prim': 'osfmk/kern'}
TURNSTILE = {'turnstile': 'osfmk/kern'}
CA_MESSAGES = {'mach_msg': 'osfmk/ipc'}
CA_CLOCK = {'mk_timer': 'osfmk/kern'}
BO_INCLUDES = {'vm_pageout': 'Nx769jBoPrefix.inc', 'IOMemoryDescriptor': 'Nx769jBoWire.inc'}
GPU_HEADERS = Path(__file__).resolve().parents[1] / 'package/gpu'


def object_name(unit):
    return unit + ('.cpo' if unit == 'IOMemoryDescriptor' else '.o')


def symbol_io_sources(xnu):
    """A historical pair has neither half. Never retain only one hook."""
    selected = ['nx769j_symbol_return(' in (xnu / src).read_text() for src in
                ('bsd/kern/kern_exec.c', 'bsd/dev/arm/systemcalls.c')]
    if selected[0] != selected[1]:
        raise ValueError('Mismatched 24A446 symbolication lifecycle and syscall sources')
    return selected[0]


def check_union_ownership(xnu):
    """The borrowed kernproc directory must not also get a mount-time reference."""
    syscalls = (xnu / 'bsd/vfs/vfs_syscalls.c').read_text()
    callback = syscalls.partition('checkdirs_callback(proc_t p, void * arg)')[2]
    early = callback.partition('if (vnode_ref(newdp)')[0]
    if ('if (p == kernproc)' not in early or
            early.count('fdp->fd_cdir == olddp && rootvnode == olddp') != 1):
        raise ValueError('Missing borrowed union-root directory in checkdirs')
    mount = (xnu / 'bsd/kern/kern_exec.c').read_text()
    if 'root_ref_balanced' in mount or 'vnode_ref(original_os_root)' in mount:
        raise ValueError('Duplicate compensation for the borrowed union root')


def bo_prefix_enabled(env):
    option = env.get('NX769J_GPU_BO_PREFIX', '0')
    if option == '0':
        return False
    needed = ('XNU_RESIDENT_IO', 'XNU_RESIDENT_DRIVERS', 'NX769J_GPU_CACHE_RANGES',
              'NX769J_RESIDENT_DIRECT', 'NX769J_ORDERLY_EDL')
    if (option != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('NX769J_METAL_PROFILE') != 'r272' or env.get('NX769J_GPU_PREPARED_RUNS', '0') != '0' or
            any(env.get(key) != '1' for key in needed)):
        raise ValueError('BO prefix requires the R272 Resident range walker and orderly shutdown')
    return True


def ast_local_enabled(env):
    flag = env.get('NX769J_AST_LOCAL', '0')
    if flag == '0':
        return False
    if (flag != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('XNU_RESIDENT_IO') != '1'):
        raise ValueError('Local debug AST requires arm64e 24A446 Resident IO')
    return True


def scheduler_options():
    flags = [os.environ.get(k, '0') for k in ('NX769J_PSET_TRACE', 'NX769J_RETAIN_WFI')]
    if any(v not in ('0','1') for v in flags):
        raise ValueError('Invalid pset observer or WFI selection')
    return tuple(v == '1' for v in flags)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def indices(entries, units=UNITS):
    result = {}
    for unit in units:
        matches = [i for i, v in enumerate(entries) if Path(v).name == object_name(unit)]
        if len(matches) != 1:
            raise ValueError(f'Expected exactly one {object_name(unit)} in the baseline')
        result[unit] = matches[0]
    return result


def retarget(record, source, dest):
    """Keep the exact selected XNU invocation except for private input and output paths."""
    cmd = record['arguments'].copy()
    original = record['file']
    cmd[cmd.index(original)] = str(source)
    cmd[cmd.index('-o') + 1] = str(dest)
    return cmd + ['-iquote', str(Path(original).parent), '-Wno-unknown-warning-option',
                  '-Wno-sign-compare', '-Wno-unused-but-set-variable']


def compile_command(record, source, dest):
    READER['HFS']['validate_target'](record)
    cmd = record['arguments']
    original = record['file']
    defines = [v[2:] if v.startswith('-D') else v for i, v in enumerate(cmd)
               if v.startswith('-D') or (i and cmd[i-1] == '-D')]
    if (not Path(original).is_absolute() or not Path(original).as_posix().endswith(
            '/' + (EXTRA | ORDERLY | IDENTITY | PSET | WFI | BO_PREFIX | SYMBOL_IO | LOCAL_AST | VM_RECLAIM
                   | LOG_PACKET | SLICE_PRIM | TURNSTILE | CA_MESSAGES | CA_CLOCK)[source.stem] + '/' + source.name)
            or cmd.count(original) != 1
            or cmd.count('-o') != 1 or 'NX769J_RESIDENT_IO=1' not in defines
            or any(v.startswith(('NX769J_HFS_', 'NX769J_CS_POOL', 'NX769J_CS_PIPELINE', 'NX769J_PARALLEL_CS',
                                 'NX769J_CS_DIRECT_READ', 'NX769J_AST_LOCAL', 'NX769J_VM_RECLAIM_RELEASE',
                                 'NX769J_CALENDAR_CACHE', 'NX769J_RESIDENT_SHA2', 'NX769J_GPU_BO_PREFIX',
                                 'NX769J_ORDERLY_EDL','NX769J_WIDGET_','NX769J_AIR_CAPTURE','NX769J_CDC_LOG_PACKET',
                                 'NX769J_POSTER_IO','NX769J_CS_SCRATCH','NX769J_CLUTCH_SLICES','NX769J_PI_TIMING',
                                 'NX769J_CA_MESSAGES','NX_CA_TEST','NX769J_CA_CLOCK','NXCD_',
                                 'NX769J_ROOT_IDENTITY','NX769J_PSET_TRACE','NX769J_RETAIN_WFI')) for v in defines)
            or any(v.startswith(('-M', '-serialize', '--serialize', '-fmodule', '-fprofile'))
                   for v in cmd)):
        raise ValueError(f'Unexpected Resident compile record for {source}')
    if source.stem in CA_CLOCK:
        if not CLOCK['enabled'](os.environ):
            raise ValueError('Unexpected private Mach timer unit')
        return CLOCK['command'](record, source, dest)
    cmd = retarget(record, source, dest)
    pset, retain = scheduler_options()
    if source.stem in CA_MESSAGES:
        if not CA['enabled'](os.environ) or '-xc' not in cmd:
            raise ValueError('Unexpected private Mach message unit')
        CA['validate_source'](Path(original), source, dest)
        cmd += CA['FLAGS']
    if source.stem in PI['SOURCES']:
        if PI['enabled'](os.environ):
            if ('-xc' not in cmd or source.parent != dest.parent or source.is_symlink()
                    or dest.name != object_name(source.stem) or digest(Path(original)) != PI['SOURCES'][source.stem]
                    or digest(source) != PI['OUTPUTS'][source.stem]):
                raise ValueError('Unexpected turnstile timing input ' + source.stem)
            cmd.append(PI['FLAG'])
        elif source.stem in TURNSTILE or (source.is_file() and b'nx769j_pi_panic(' in source.read_bytes()):
            raise ValueError('Unexpected private turnstile timing source')
    if source.stem in SLICES['SOURCES']:
        selected = SLICES['enabled'](os.environ)
        if selected:
            if ('-xc' not in cmd or source.parent != dest.parent or dest.name != object_name(source.stem)
                    or digest(Path(original)) != SLICES['SOURCES'][source.stem]
                    or b'nx769j_clutch_scan_thread(' not in source.read_bytes()):
                raise ValueError('Unexpected scheduler input ' + source.stem)
        elif source.stem == 'sched_prim' or source.resolve() != Path(original).resolve():
            raise ValueError('Unexpected private scheduler unit')
    if source.stem in POSTER_IO['UNITS'] and POSTER_IO['enabled'](os.environ):
        if ('-xc' not in cmd or dest.name != object_name(source.stem) or
                source.read_bytes() != POSTER_IO['transform'](Path(original))):
            raise ValueError('Unexpected poster IO source for ' + source.stem)
    if source.stem in LOG_PACKET:
        if (not CDC_LOG['enabled'](os.environ) or '-xc' not in cmd or dest.name != 'subr_prf.o'
                or source.read_bytes() != CDC_LOG['transform'](Path(original))):
            raise ValueError('Unexpected staged BSD log formatter')
    if source.stem in VM_RECLAIM:
        if (not RECLAIM['enabled'](os.environ) or '-xc' not in cmd or 'CONFIG_DEFERRED_RECLAIM' not in defines
                or '-ftrivial-auto-var-init=zero' not in cmd or digest(source) != RECLAIM['FIXED']
                or digest(Path(original)) != RECLAIM['ORIGINAL']):
            raise ValueError('Unrecognized 24A446 deferred reclaim build')
    if source.stem in LOCAL_AST:
        if not ast_local_enabled(os.environ) or source.read_text().count('nx769j_debug_ast_local(') != 2:
            raise ValueError('Missing current-thread debug AST path')
        cmd.append('-DNX769J_AST_LOCAL=1')
    if source.stem in BO_PREFIX:
        header = BO_INCLUDES[source.stem]
        if (not bo_prefix_enabled(os.environ) or dest.name != object_name(source.stem) or
                ('-xc++' if source.suffix == '.cpp' else '-xc') not in cmd or
                source.read_text().count(f'#include "{header}"') != 1 or
                not (GPU_HEADERS / header).is_file() or
                any(os.path.lexists(parent / header) for parent in (source.parent, Path(original).parent))):
            raise ValueError('Unpaired physical BO wiring source or recipe')
        cmd += ['-DNX769J_GPU_BO_PREFIX=1', '-iquote', str(GPU_HEADERS)]
    if pset and source.stem in ('lock_ticket', 'waitq'):
        if 'NX769J_PSET_TRACE' not in source.read_text():
            raise ValueError('Missing pset observer patch')
        cmd += ['-DNX769J_PSET_TRACE=1', '-iquote', str(Path(__file__).resolve().parents[1] / 'package/cpu')]
    if retain and source.stem in ('cpu', 'lock_ticket'):
        if source.stem == 'cpu' and 'NX769J_RETAIN_WFI' not in source.read_text():
            raise ValueError('Missing ordinary WFI patch')
        cmd.append('-DNX769J_RETAIN_WFI=1')
    if source.stem in ('vfs_attrlist', 'vfs_syscalls', 'kern_descrip'):
        _, identity = READER['widget_options'](os.environ)
        if identity:
            if 'NX769J_ROOT_IDENTITY' not in source.read_text():
                raise ValueError('Missing the verified root identity patch')
            cmd.append(f'-DNX769J_ROOT_IDENTITY={identity}')
    if source.stem == 'vfs_syscalls' and air_capture(os.environ):
        if '#include "Nx769jAirCapture.inc"' not in source.read_text():
            raise ValueError('Missing Resident compositor cache observation')
        cmd += ['-DNX769J_AIR_CAPTURE=1', '-iquote', str(Path(__file__).resolve().parents[1] / 'package/storage')]
    if source.stem == 'kern_shutdown':
        if ('XNU_NX769J_DRIVER_FRAMEWORK=1' not in defines or
                os.environ.get('NX769J_ORDERLY_EDL') != '1' or
                'nx769j_cdc_orderly_finish(nx_busy);' not in source.read_text() or
                'nx769j_native_driver_final_stop();' not in source.read_text()):
            raise ValueError('Missing 24A446 orderly EDL shutdown hook')
        cmd.append('-DNX769J_ORDERLY_EDL=1')
    if source.stem == 'ubc_subr':
        cmd += ['-DNX769J_PARALLEL_CS=1', '-DNX769J_CS_POOL=1']
        pipeline = os.environ.get('NX769J_CS_PIPELINE', '0')
        if pipeline not in ('0', '1'):
            raise ValueError('NX769J_CS_PIPELINE must be 0 or 1')
        if pipeline == '1':
            if 'NX769J CSPIPE chunks=' not in source.read_text():
                raise ValueError('Missing 24A446 PID 1 pipeline patch')
            cmd.append('-DNX769J_CS_PIPELINE=1')
        if APFS['cs_direct_enabled'](os.environ):
            if source.read_text().count('nx769j_apfs_cs_read(vp, offset, dst, &resid)') != 1:
                raise ValueError('Missing 24A446 direct APFS scan call')
            cmd.append('-DNX769J_CS_DIRECT_READ=1')
        sha2 = os.environ.get('NX769J_RESIDENT_SHA2', '0')
        if sha2 not in ('0', '1') or (sha2 == '1' and pipeline != '1'):
            raise ValueError('Resident SHA2 needs the PID 1 pipeline')
        if sha2 == '1':
            header = Path(__file__).resolve().parents[1] / 'package/storage/Nx769jResidentSha2.inc'
            if not header.is_file() or '#include "Nx769jResidentSha2.inc"' not in source.read_text():
                raise ValueError('Missing 24A446 resident SHA2 adapter')
            cmd += ['-DNX769J_RESIDENT_SHA2=1', '-iquote', str(header.parent)]
    return cmd


def build(tree, xnu, baseline, out):
    if any(os.environ.get(k) != '1' for k in (
            'XNU_RESIDENT_IO', 'NX769J_APFS_APP_ALIAS', 'NX769J_HFS_BV4', 'NX769J_CS_POOL')):
        raise ValueError('Expected resident IO with alias, bv41 and pooled verification')
    root = tree / OBJECT_ROOT
    entries = baseline.read_text().splitlines()
    stock = (root / 'link.filelist').read_text().splitlines()
    if [Path(v).name for v in stock] != [Path(v).name for v in entries]:
        raise ValueError('Baseline object names or order differ from the selected tree')
    orderly = os.environ.get('NX769J_ORDERLY_EDL', '0')
    if orderly not in ('0','1'):
        raise ValueError('Invalid NX769J_ORDERLY_EDL')
    extra = EXTRA | ORDERLY if orderly == '1' else EXTRA
    pi_timing = PI['enabled'](os.environ)
    if pi_timing:
        extra = extra | TURNSTILE
    elif any(Path(name).name == 'turnstile.o' and name != stock[i] for i, name in enumerate(entries)):
        raise ValueError('Cannot inherit a private turnstile object')
    ca_messages = CA['enabled'](os.environ)
    if ca_messages:
        extra = extra | CA_MESSAGES
    elif any(Path(name).name == 'mach_msg.o' and name != stock[i] for i, name in enumerate(entries)):
        raise ValueError('Cannot inherit private Mach message timing')
    ca_clock = CLOCK['enabled'](os.environ)
    if ca_clock:
        extra = extra | CA_CLOCK
    verify_clock_slot(root, out, stock, entries, False)
    slices = SLICES['enabled'](os.environ)
    if slices:
        extra = extra | SLICE_PRIM
    elif any(Path(name).name == 'sched_prim.o' and name != stock[i] for i, name in enumerate(entries)):
        raise ValueError('Cannot inherit a private scheduler helper')
    check_union_ownership(xnu)
    symbol_io = symbol_io_sources(xnu)
    if symbol_io:
        extra = extra | SYMBOL_IO
    else:
        index = indices(entries, SYMBOL_IO)['systemcalls']
        if b'_nx769j_symbol_return\0' in Path(entries[index]).read_bytes():
            raise ValueError('Cannot inherit an unpaired symbolication syscall object')
    prefix = bo_prefix_enabled(os.environ)
    prefix_headers = {}
    if prefix:
        extra = extra | BO_PREFIX
        prefix_headers = {f: digest(GPU_HEADERS / f) for f in BO_INCLUDES.values()}
    else:
        for i in indices(entries, BO_PREFIX).values():
            if b'_nx769j_bo_claim_prefix\0' in Path(entries[i]).read_bytes():
                raise ValueError('Cannot inherit a different BO prefix configuration')
    widget, identity = READER['widget_options'](os.environ)
    if identity:
        extra = extra | IDENTITY
    elif any(entries[pos] != stock[pos] for pos in indices(entries, IDENTITY).values()):
        raise ValueError('Cannot inherit a different attribute view')
    pset, retain = scheduler_options()
    local_ast = ast_local_enabled(os.environ)
    for selected, group in ((pset, PSET), (retain, WFI), (local_ast, LOCAL_AST)):
        if selected:
            extra = extra | group
        elif any(entries[pos] != stock[pos] for pos in indices(entries, group).values()):
            raise ValueError('Cannot inherit a different scheduler selection')
    reclaim = RECLAIM['enabled'](os.environ)
    if reclaim:
        extra = extra | VM_RECLAIM
    elif any(Path(name).name == 'vm_reclaim.o' and name != stock[i] for i, name in enumerate(entries)):
        raise ValueError('Cannot inherit a private deferred reclaim object')
    packet = CDC_LOG['enabled'](os.environ)
    poster = POSTER_IO['enabled'](os.environ)
    if poster and not symbol_io:
        raise ValueError('Poster IO requires both 24A446 syscall and exit hooks')
    if packet:
        extra = extra | LOG_PACKET
    elif any(Path(name).name == 'subr_prf.o' and name != stock[i] for i, name in enumerate(entries)):
        raise ValueError('Cannot inherit a private BSD log formatter')
    units = (*READER_UNITS, *extra)
    positions = indices(entries, units)
    if orderly == '0':
        for pos in indices(entries, ORDERLY).values():
            if entries[pos] != stock[pos]:
                raise ValueError('Cannot inherit a different shutdown hook')
    for i, entry in enumerate(entries):
        if i not in positions.values() and (not Path(entry).is_absolute() or not Path(entry).is_file()):
            raise ValueError(f'Missing input object {entry}')
    for name in (['link.filelist', 'resident-reader.filelist', 'reader.json', 'resident-objects.json'] +
                 [object_name(u) for u in units] + [u + ext for u in units for ext in ('.json', '.log')]):
        if (out / name).exists() or (out / name).is_symlink():
            raise FileExistsError(out / name)
    recipes = {}
    if reclaim or packet or poster or slices or pi_timing or ca_messages:
        out.mkdir(parents=True, exist_ok=True)
    if pi_timing:
        PI['stage'](xnu, out)
    if slices:
        slice_inputs = SLICES['stage'](xnu, out)
    for unit, folder in extra.items():
        recipe = root / folder.split('/')[0] / 'DEVELOPMENT' / (object_name(unit) + '.json')
        record = json.loads(recipe.read_text().strip().rstrip(','))
        src = xnu / folder / (unit + ('.cpp' if unit == 'IOMemoryDescriptor' else '.c'))
        if pi_timing and unit in PI['SOURCES']:
            src = out / src.name
        if unit in CA_MESSAGES:
            src = CA['stage'](src, out)
        if unit in CA_CLOCK:
            verify_clock_recipe(tree, recipe, record)
            src = CLOCK['stage'](src, out)
        if unit in VM_RECLAIM:
            src = RECLAIM['stage'](src, out)
        if unit in LOG_PACKET:
            src = CDC_LOG['stage'](src, out)
        if poster and unit in POSTER_IO['UNITS']:
            src = POSTER_IO['stage'](src, out)
        if slices and unit in SLICES['SOURCES']:
            src = out / (unit + '.c')
            if digest(src) != slice_inputs[unit]:
                raise ValueError('Staged scheduler source changed')
        cmd = compile_command(record, src, out / object_name(unit))
        recipes[unit] = (cmd, record['directory'], recipe, src)
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(tree / 'scripts'))
    check = runpy.run_path(str(tree / 'scripts/kernel_target.py'))['check_object']
    for unit, (cmd, directory, recipe, src) in recipes.items():
        obj = out / object_name(unit)
        with (out / (unit + '.log')).open('xb') as log:
            subprocess.run(cmd, cwd=directory, stderr=subprocess.STDOUT, stdout=log, check=True)
        check(obj.read_bytes(), obj.name)
        if pi_timing and unit in PI['SOURCES']:
            PI['audit'](unit, obj)
        if unit in CA_MESSAGES:
            CA['audit'](obj, root / 'osfmk/DEVELOPMENT/mach_msg.o')
        if unit in CA_CLOCK:
            CLOCK['audit'](obj, root / 'osfmk/DEVELOPMENT/mk_timer.o')
        if unit in VM_RECLAIM:
            RECLAIM['audit'](obj)
        detail = dict(cmd=cmd, sha256=digest(obj), source_sha256=digest(src),
                      recipe_sha256=digest(recipe))
        (out / (unit + '.json')).write_text(json.dumps(detail, indent=2) + '\n')
        entries[positions[unit]] = str(obj)
    # Let the reader emit its final receipt against the already updated list.
    intermediate = out / 'resident-reader.filelist'
    with intermediate.open('x') as f:
        f.write('\n'.join(entries) + '\n')
    reader = READER['compile_inputs'](tree, xnu, intermediate, out)
    for unit in READER_UNITS:
        entries[positions[unit]] = str(out / (unit + '.o'))
    if (out / 'link.filelist').read_text().splitlines() != entries:
        raise ValueError('Unexpected link file list after reader build')
    result = dict(tree=str(tree), baseline_sha256=digest(baseline),
                  cs_pipeline='-DNX769J_CS_PIPELINE=1' in recipes['ubc_subr'][0],
                  cs_direct_read='-DNX769J_CS_DIRECT_READ=1' in recipes['ubc_subr'][0],
                  sha2='-DNX769J_RESIDENT_SHA2=1' in recipes['ubc_subr'][0],
                  orderly_edl=orderly == '1', air_capture=air_capture(os.environ),
                  union_root=True, union_mkdir=APFS['union_mkdir_enabled'](os.environ),
                  root_identity=identity, widget_ls_shadow=widget,
                  widget_ls_persist=reader.get('widget_ls_persist', False),
                  widget_refresh=reader.get('widget_refresh', False),
                  air_seed=reader.get('air_seed', False),
                  shadow_grow=reader.get('shadow_grow', False),
                  shadow_pack=reader.get('shadow_pack', False),
                  pset_trace=pset, retain_wfi=retain, ast_local=local_ast,
                  hfs_mode=reader.get('hfs_mode', 'shadow'),
                  filelist_sha256=reader['filelist_sha256'],
                  bo_prefix=prefix, bo_headers=prefix_headers, symbol_io=symbol_io,
                  objects={u: digest(out / object_name(u)) for u in units},
                  inherited={str(i): digest(Path(p)) for i, p in enumerate(entries)
                             if i not in positions.values() and p != stock[i]})
    if reclaim:
        result['vm_reclaim_release'] = True
        result['vm_reclaim_inputs'] = dict(base_sha256=RECLAIM['ORIGINAL'], source_sha256=RECLAIM['FIXED'],
                                           recipe_sha256=digest(recipes['vm_reclaim'][2]))
    if packet:
        result['cdc_log_packet'] = True
        result['cdc_log_inputs'] = dict(base_sha256=CDC_LOG['PRF'], caller_sha256=CDC_LOG['LOG'],
                                        source_sha256=digest(out / 'subr_prf.c'),
                                        recipe_sha256=digest(recipes['subr_prf'][2]))
    if poster:
        result['poster_io_inputs'] = {u: digest(recipes[u][3]) for u in POSTER_IO['UNITS']}
    if slices:
        result['clutch_slices'] = dict(patch_sha256=SLICES['PATCH_SHA'], sources=slice_inputs)
    if pi_timing:
        result['pi_timing'] = dict(patch_sha256=PI['PATCH_SHA'], sources=PI['OUTPUTS'])
    if ca_messages:
        result['ca_messages'] = CA['inputs']()
    if ca_clock:
        result['ca_clock'] = CLOCK['inputs']()
        verify_ca_clock(tree, out, result)
    if APFS['cs_scratch_enabled'](os.environ):
        result['cs_scratch'] = True
    (out / 'resident-objects.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def air_capture(env):
    option = env.get('NX769J_AIR_CAPTURE', '0')
    if option == '0':
        return False
    required = ('NX769J_ORDERLY_EDL', 'NX769J_HFS_SHADOW_GROW', 'XNU_RESIDENT_DRIVERS')
    if (option != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('NX769J_METAL_PROFILE') != 'r272' or not all(env.get(k) == '1' for k in required) or
            READER['widget_options'](env)[1] != 1):
        raise ValueError('AIR capture requires the supervised R272 24A446 shadow')
    return True


def verify(tree, out):
    info = json.loads((out / 'resident-objects.json').read_text())
    if info.get('cs_direct_read', False) is not (b'_nx769j_apfs_cs_read\0' in (out / 'ubc_subr.o').read_bytes()):
        raise ValueError('Direct APFS scan receipt differs from UBC')
    if info.get('orderly_edl') is True and info.get('union_root') is not True:
        raise ValueError('Orderly shutdown requires the union-root fix')
    if info.get('widget_refresh') and not (info.get('widget_ls_shadow') and info.get('shadow_grow')):
        raise ValueError('Unexpected combined widget refresh')
    capture = info.get('air_capture', False)
    compiled = bool(info.get('union_root') and b'nx-air\0' in (out / 'vfs_syscalls.o').read_bytes())
    if capture is not compiled:
        raise ValueError('AIR capture receipt differs from VFS')
    if capture and not (info.get('shadow_grow') and info.get('root_identity') == 1 and
                        info.get('orderly_edl') and info.get('hfs_mode') == 'shadow'):
        raise ValueError('Unexpected AIR capture profile')
    mount = (out / 'kern_exec.o').read_bytes()
    symbol_io = info.get('symbol_io', False)
    if symbol_io is not (b'_nx769j_symbol_return\0' in mount):
        raise ValueError('Symbolication lifecycle receipt differs from the mount object')
    repair = info.get('widget_ls_persist', False)
    if any(repair is not (marker in mount) for marker in
           (b'NX769J WIDGET repair moved=', b'nx-widget-repair\0', b'NX769J WIDGET cache moved=')):
        raise ValueError('Physical registration receipt differs from the mount object')
    if repair and (info.get('hfs_mode') != 'persistent-16g' or info.get('root_identity') != 3 or
                   info.get('orderly_edl') is not True or any(info.get(k) for k in
                   ('widget_ls_shadow', 'widget_refresh', 'shadow_grow', 'shadow_pack', 'air_capture', 'air_seed'))):
        raise ValueError('Unexpected physical widget repair profile')
    seeded = info.get('air_seed', False)
    if seeded is not (b'NX769J AIR seed added=' in mount):
        raise ValueError('AIR seed receipt differs from the mount object')
    if seeded and (capture or not info.get('widget_ls_shadow') or not info.get('shadow_grow') or
                   not info.get('orderly_edl') or info.get('hfs_mode') != 'shadow' or
                   digest(out / READER['AIR_INCLUDE']) != READER['AIR_R344']):
        raise ValueError('Unexpected AIR seed profile')
    units = UNITS if info.get('union_root') is True else LEGACY_UNITS
    if 'pi_timing' in info:
        units = (*units, *TURNSTILE)
        verify_pi(tree, out, info)
    elif PI['SYMBOL'].encode() in (out / 'timeout.o').read_bytes():
        raise ValueError('Missing turnstile timing receipt')
    if 'ca_messages' in info:
        units = (*units, *CA_MESSAGES)
        verify_ca_messages(tree, out, info)
    if 'ca_clock' in info:
        units = (*units, *CA_CLOCK)
        verify_ca_clock(tree, out, info)
    if 'clutch_slices' in info:
        units = (*units, *SLICE_PRIM)
        verify_slices(tree, out, info)
    elif SLICES['SYMBOL'] in (out / 'sched_clutch.o').read_bytes():
        raise ValueError('Missing scheduler slice receipt')
    reclaim = info.get('vm_reclaim_release', False)
    if type(reclaim) is not bool or reclaim != ('vm_reclaim_inputs' in info):
        raise ValueError('Invalid deferred reclaim receipt')
    if reclaim:
        units = (*units, *VM_RECLAIM)
        verify_reclaim(tree, out, info)
    packet = info.get('cdc_log_packet', False)
    if type(packet) is not bool or packet != ('cdc_log_inputs' in info):
        raise ValueError('Invalid BSD log packet receipt')
    if packet:
        units = (*units, *LOG_PACKET)
        verify_packet(tree, out, info)
    if type(info.get('ast_local', False)) is not bool:
        raise ValueError('Invalid local debug AST receipt')
    if info.get('ast_local'):
        units = (*units, *LOCAL_AST)
        obj = (out / 'thread_act.o').read_bytes()
        if (b'_nx769j_debug_ast_local\0' not in obj or b'_ast_propagate\0' not in obj or
                '-DNX769J_AST_LOCAL=1' not in json.loads((out/'thread_act.json').read_text())['cmd']):
            raise ValueError('Missing local debug AST or stock fallback')
    if symbol_io:
        if b'_nx769j_symbol_return\0' not in (out / 'systemcalls.o').read_bytes():
            raise ValueError('Missing paired symbolication syscall object')
        units = (*units, *SYMBOL_IO)
        verify_poster(tree, out, info)
    elif 'poster_io_inputs' in info:
        raise ValueError('Unpaired poster IO receipt')
    if type(info.get('bo_prefix', False)) is not bool:
        raise ValueError('Invalid BO prefix receipt')
    if info.get('bo_prefix'):
        units = (*units, *BO_PREFIX)
        io = (out / 'IOMemoryDescriptor.cpo').read_bytes()
        vm = (out / 'vm_pageout.o').read_bytes()
        if (not info.get('orderly_edl') or b'_nx769j_bo_claim_prefix\0' not in vm or
                info.get('bo_headers') != {f: digest(GPU_HEADERS / f) for f in BO_INCLUDES.values()} or
                any(s not in io for s in (b'_nx769j_bo_prepare_prefix_path\0', b'_nx769j_bo_claim_prefix\0'))):
            raise ValueError('Missing BO prefix handoff')
    if info.get('orderly_edl') is True:
        units = (*units, *ORDERLY)
    if info.get('root_identity', 0):
        modes = ('shadow','shadow-16g','persistent-16g') if info['root_identity'] == 3 else ('shadow',)
        if (type(info['root_identity']) is not int or info['root_identity'] not in (1, 2, 3) or
                info.get('hfs_mode') not in modes or
                (info.get('widget_ls_shadow') and info['root_identity'] != 1)):
            raise ValueError('Unexpected root identity selection')
        units = (*units, *IDENTITY)
    elif info.get('widget_ls_shadow'):
        raise ValueError('Incomplete widget LS selection')
    for name, group in (('pset_trace',PSET),('retain_wfi',WFI)):
        if info.get(name) is True:
            units = (*units, *group)
    listing = out / 'link.filelist'
    if (info['tree'] != str(tree) or info['filelist_sha256'] != digest(listing)
            or set(info['objects']) != set(units)):
        raise ValueError('Candidate tree, object set or file list changed')
    entries = listing.read_text().splitlines()
    root = tree / OBJECT_ROOT
    if 'ca_clock' in info or (root / 'link.filelist').is_file() or any(Path(p).name == 'mk_timer.o' for p in entries):
        verify_clock_slot(root, out, (root / 'link.filelist').read_text().splitlines(),
                          entries, 'ca_clock' in info)
    if 'ca_messages' in info or any(Path(p).name == 'mach_msg.o' for p in entries):
        stock = (tree / OBJECT_ROOT / 'link.filelist').read_text().splitlines()
        pos = indices(stock, CA_MESSAGES)['mach_msg']
        if (indices(entries, CA_MESSAGES)['mach_msg'] != pos
                or ('ca_messages' not in info and entries[pos] != stock[pos])):
            raise ValueError('Unexpected Mach message object or position')
    if 'pi_timing' in info or any(Path(p).name == 'turnstile.o' for p in entries):
        stock = (tree / OBJECT_ROOT / 'link.filelist').read_text().splitlines()
        slots = indices(stock, PI['SOURCES'])
        if (slots != indices(entries, PI['SOURCES']) or
                ('pi_timing' not in info and entries[slots['turnstile']] != stock[slots['turnstile']])):
            raise ValueError('Unexpected turnstile or timeout object position')
    if 'clutch_slices' in info or any(Path(p).name == 'sched_prim.o' for p in entries):
        stock = (tree / OBJECT_ROOT / 'link.filelist').read_text().splitlines()
        if indices(stock, SLICES['SOURCES']) != indices(entries, SLICES['SOURCES']):
            raise ValueError('Unexpected scheduler unit positions')
        pos = indices(stock, SLICE_PRIM)['sched_prim']
        if 'clutch_slices' not in info and entries[pos] != stock[pos]:
            raise ValueError('Unpaired scheduler helper')
    if packet or any(Path(entry).name == 'subr_prf.o' for entry in entries):
        stock = (tree / OBJECT_ROOT / 'link.filelist').read_text().splitlines()
        pos = indices(stock, LOG_PACKET)['subr_prf']
        if indices(entries, LOG_PACKET)['subr_prf'] != pos or (not packet and entries[pos] != stock[pos]):
            raise ValueError('Unexpected BSD log object or position')
    if reclaim or any(Path(entry).name == 'vm_reclaim.o' for entry in entries):
        stock = (tree / OBJECT_ROOT / 'link.filelist').read_text().splitlines()
        pos = indices(stock, VM_RECLAIM)['vm_reclaim']
        if indices(entries, VM_RECLAIM)['vm_reclaim'] != pos or (not reclaim and entries[pos] != stock[pos]):
            raise ValueError('Unexpected deferred reclaim object or position')
    positions = indices(entries, units)
    for unit, i in positions.items():
        obj = out / object_name(unit)
        if entries[i] != str(obj) or digest(obj) != info['objects'][unit]:
            raise ValueError(f'Candidate object mismatch for {unit}')
    for i, sha in info['inherited'].items():
        if digest(Path(entries[int(i)])) != sha:
            raise ValueError(f'Inherited object mismatch at {i}')
    return listing


def verify_clock_slot(root, out, stock, entries, private):
    """Keep a unique stock slot. Never inherit a previous private timer."""
    if not private and any(os.path.lexists(out / ('mk_timer' + suffix))
                           for suffix in ('.o', '.c', '.json', '.log')):
        raise ValueError('Cannot reuse private Mach timer files')
    if not private and not any(Path(p).name == 'mk_timer.o' for p in (*stock, *entries)):
        return
    pos = indices(stock, CA_CLOCK)['mk_timer']
    original = root / 'osfmk/DEVELOPMENT/mk_timer.o'
    expected = out / 'mk_timer.o' if private else original
    if (indices(entries, CA_CLOCK)['mk_timer'] != pos or stock[pos] != str(original)
            or original.is_symlink() or entries[pos] != str(expected)):
        raise ValueError('Unexpected Mach timer object or position')


def verify_clock_recipe(tree, recipe, record):
    original = tree / '.cache/xnu-work/osfmk/kern/mk_timer.c'
    if (recipe.is_symlink() or Path(record['directory']) != recipe.parent
            or Path(record['file']) != original):
        raise ValueError('Mismatched Mach timer recipe origin')


def verify_ca_clock(tree, out, info):
    """Validate both ends of the timer overlay independent of the active options."""
    if (info.get('ca_messages') != CA['inputs']() or info['ca_messages'].get('version') != 2
            or info['ca_clock'] != CLOCK['inputs']() or type(info['ca_clock']['version']) is not int):
        raise ValueError('Unpaired CA clock and message receipts')
    root = tree / OBJECT_ROOT / 'osfmk/DEVELOPMENT'
    src, obj, detail = out/'mk_timer.c', out/'mk_timer.o', out/'mk_timer.json'
    recipe = root/'mk_timer.o.json'
    record = json.loads(recipe.read_text().strip().rstrip(','))
    verify_clock_recipe(tree, recipe, record)
    expected = dict(cmd=CLOCK['command'](record, src, obj), sha256=digest(obj),
                    source_sha256=CLOCK['STAGED'], recipe_sha256=digest(recipe))
    if (detail.is_symlink() or json.loads(detail.read_text()) != expected
            or src.read_bytes() != CLOCK['transform'](Path(record['file']))):
        raise ValueError('Mismatched Mach timer inputs')
    CLOCK['audit'](obj, root/'mk_timer.o')


def verify_ca_messages(tree, out, info):
    original = tree / '.cache/xnu-work/osfmk/ipc/mach_msg.c'
    root = tree / OBJECT_ROOT / 'osfmk/DEVELOPMENT'
    src, obj, detail = out/'mach_msg.c', out/'mach_msg.o', out/'mach_msg.json'
    recipe = root/'mach_msg.o.json'
    record = json.loads(recipe.read_text().strip().rstrip(','))
    CA['validate_source'](original, src, obj)
    expected = dict(cmd=retarget(record, src, obj) + CA['FLAGS'], sha256=digest(obj),
                    source_sha256=CA['STAGED'], recipe_sha256=digest(recipe))
    if (info['ca_messages'] != CA['inputs']() or detail.is_symlink()
            or Path(record['file']).resolve() != original.resolve()
            or src.read_bytes() != CA['transform'](original)
            or json.loads(detail.read_text()) != expected):
        raise ValueError('Mismatched Mach message timing inputs')
    CA['audit'](obj, root/'mach_msg.o')


def verify_pi(tree, out, info):
    """Reconstruct both private units from the selected tree, independent of the current environment."""
    xnu = tree / '.cache/xnu-work'
    if info['pi_timing'] != dict(patch_sha256=PI['PATCH_SHA'], sources=PI['OUTPUTS']):
        raise ValueError('Unexpected turnstile timing inputs')
    for unit, data in PI['transform'](xnu).items():
        src = out / (unit + '.c')
        obj = out / object_name(unit)
        recipe = tree / OBJECT_ROOT / 'osfmk/DEVELOPMENT' / (obj.name + '.json')
        record = json.loads(recipe.read_text().strip().rstrip(','))
        detail = out / (unit + '.json')
        expected = dict(cmd=retarget(record, src, obj) + [PI['FLAG']], sha256=digest(obj),
                        source_sha256=PI['OUTPUTS'][unit], recipe_sha256=digest(recipe))
        if (src.is_symlink() or detail.is_symlink() or src.read_bytes() != data
                or Path(record['file']).resolve() != (xnu / 'osfmk/kern' / src.name).resolve()
                or json.loads(detail.read_text()) != expected):
            raise ValueError('Mismatched turnstile timing unit ' + unit)
        PI['audit'](unit, obj)


def verify_slices(tree, out, info):
    xnu = tree / '.cache/xnu-work'
    pair = SLICES['transform'](xnu)
    sources = {k: hashlib.sha256(v).hexdigest() for k, v in pair.items()}
    if (info['clutch_slices'] != dict(patch_sha256=SLICES['PATCH_SHA'], sources=sources)
            or not all(info.get(k) is True for k in ('ast_local', 'pset_trace', 'orderly_edl'))):
        raise ValueError('Unpaired scheduler slice inputs')
    for unit, data in pair.items():
        src = out / (unit + '.c')
        obj = out / object_name(unit)
        original = xnu / 'osfmk/kern' / src.name
        recipe = tree / OBJECT_ROOT / 'osfmk/DEVELOPMENT' / (obj.name + '.json')
        record = json.loads(recipe.read_text().strip().rstrip(','))
        expected = dict(cmd=retarget(record, src, obj), sha256=digest(obj),
                        source_sha256=sources[unit], recipe_sha256=digest(recipe))
        if (src.is_symlink() or obj.is_symlink() or src.read_bytes() != data or
                Path(record['file']).resolve() != original.resolve() or
                json.loads((out / (unit + '.json')).read_text()) != expected or
                SLICES['SYMBOL'] not in obj.read_bytes()):
            raise ValueError('Mismatched scheduler unit ' + unit)
        flag = '-ju' if unit == 'sched_clutch' else '-jU'
        syms = subprocess.check_output(['llvm-nm', flag, obj], text=True).splitlines()
        if syms.count('_nx769j_clutch_scan_thread') != 1:
            raise ValueError('Missing scheduler scan path in ' + unit)


def verify_poster(tree, out, info):
    expected = info.get('poster_io_inputs')
    if 'poster_io_inputs' in info and (not isinstance(expected, dict) or
                                       set(expected) != set(POSTER_IO['UNITS']) or
                                       info.get('orderly_edl') is not True):
        raise ValueError('Invalid poster IO input list')
    for unit, (folder, _) in POSTER_IO['UNITS'].items():
        obj = out / object_name(unit)
        if (b'_nx769j_poster_io_exit\0' in obj.read_bytes()) != bool(expected):
            raise ValueError('Unpaired poster IO object ' + unit)
        if not expected:
            continue
        recipe = tree / OBJECT_ROOT / 'bsd/DEVELOPMENT' / (obj.name + '.json')
        original = tree / '.cache/xnu-work' / folder / (unit + '.c')
        private = out / original.name
        record = json.loads(recipe.read_text().strip().rstrip(','))
        detail = json.loads((out / (unit + '.json')).read_text())
        if (private.is_symlink() or obj.is_symlink() or digest(private) != expected[unit] or
                private.read_bytes() != POSTER_IO['transform'](original) or
                Path(record['file']).resolve() != original.resolve() or
                detail != dict(cmd=retarget(record, private, obj), sha256=digest(obj),
                               source_sha256=digest(private), recipe_sha256=digest(recipe))):
            raise ValueError('Changed poster IO inputs for ' + unit)


def verify_packet(tree, out, info):
    recipe = tree / OBJECT_ROOT / 'bsd/DEVELOPMENT/subr_prf.o.json'
    original = tree / '.cache/xnu-work/bsd/kern/subr_prf.c'
    private = out / 'subr_prf.c'
    obj = out / 'subr_prf.o'
    record = json.loads(recipe.read_text().strip().rstrip(','))
    detail = json.loads((out / 'subr_prf.json').read_text())
    inputs = dict(base_sha256=CDC_LOG['PRF'], caller_sha256=CDC_LOG['LOG'],
                  source_sha256=digest(private), recipe_sha256=digest(recipe))
    if (private.is_symlink() or obj.is_symlink() or info.get('orderly_edl') is not True or
            info['cdc_log_inputs'] != inputs or private.read_bytes() != CDC_LOG['transform'](original) or
            Path(record['file']).resolve() != original.resolve() or
            detail != dict(cmd=retarget(record, private, obj), sha256=digest(obj),
                           source_sha256=digest(private), recipe_sha256=digest(recipe)) or
            any(t not in obj.read_bytes() for t in (b'_nx_cdc_line\0', b'_nx769j_cdc_console\0',
                                                     b'_log_putc_locked\0'))):
        raise ValueError('BSD log formatter inputs or object changed')


def verify_reclaim(tree, out, info):
    recipe = tree / OBJECT_ROOT / 'osfmk/DEVELOPMENT/vm_reclaim.o.json'
    original = tree / '.cache/xnu-work/osfmk/vm/vm_reclaim.c'
    private = out / 'vm_reclaim.c'
    obj = out / 'vm_reclaim.o'
    inputs = dict(base_sha256=RECLAIM['ORIGINAL'], source_sha256=RECLAIM['FIXED'], recipe_sha256=digest(recipe))
    detail = json.loads((out / 'vm_reclaim.json').read_text())
    record = json.loads(recipe.read_text().strip().rstrip(','))
    if (private.is_symlink() or obj.is_symlink() or info['vm_reclaim_inputs'] != inputs or
            digest(original) != inputs['base_sha256'] or digest(private) != inputs['source_sha256'] or
            detail.get('source_sha256') != inputs['source_sha256'] or detail.get('recipe_sha256') != inputs['recipe_sha256'] or
            detail.get('sha256') != digest(obj) or Path(record['file']).resolve() != original.resolve() or
            detail.get('cmd') != retarget(record, private, obj)):
        raise ValueError('Deferred reclaim inputs or object changed')
    RECLAIM['audit'](obj)


def verify_storage(out):
    ufs = out / 'ufs'
    apfs = ufs / 'resident-apfs'
    manifest = json.loads((apfs / 'apfs.json').read_text())
    if (manifest.get('NX769J_CS_POOL') != 1 or manifest.get('NX769J_APFS_APP_ALIAS') != 1
            or manifest['archive_sha256'] != digest(apfs / 'libNX769JApfs.a')):
        raise ValueError('Expected matching alias and pooled verification archive')
    receipt = json.loads((out / 'resident-objects.json').read_text())
    mkdir = receipt.get('union_mkdir', False)
    if type(mkdir) is not bool or manifest.get('NX769J_APFS_UNION_MKDIR', 0) != int(mkdir):
        raise ValueError('APFS and resident kernel disagree on union mkdir')
    if mkdir:
        patch = Path(__file__).resolve().parents[1] / 'package/storage' / APFS['UNION_PATCH']
        if not receipt.get('union_root') or manifest.get('union_mkdir_sha256') != digest(patch):
            raise ValueError('APFS union mkdir requires the matching verified root patch')
        imports = subprocess.check_output(['llvm-nm', '-ju', apfs / 'libNX769JApfs.a'], text=True)
        if not {'_native_owner_cache_native_union', '_native_verified_block_root_authorized',
                '_nx769j_resident_device'} <= set(imports.splitlines()):
            raise ValueError('APFS union mkdir lacks signed mount checks')
    direct = receipt.get('cs_direct_read', False)
    if (type(direct) is not bool or manifest.get('NX769J_CS_DIRECT_READ', 0) != int(direct)
            or (b'_nx769j_apfs_cs_read\0' in (apfs / 'libNX769JApfs.a').read_bytes()) != direct):
        raise ValueError('APFS and resident kernel disagree on direct CS reads')
    if direct:
        patch = Path(__file__).resolve().parents[1] / 'package/storage' / APFS['DIRECT_PATCH']
        if (not mkdir or receipt.get('cs_pipeline') is not True or receipt.get('sha2') is not True
                or manifest.get('NX769J_APFS_BOOT_QUARTERS') != 1
                or manifest.get('cs_direct_sha256') != digest(patch)):
            raise ValueError('Direct CS reads require matching APFS and UBC inputs')
    mode = receipt['hfs_mode']
    wanted = {
        'shadow': {'shadow'}, 'shadow-16g': {'shadow'},
        'persistent-16g': {'physical', '16g'},
    }
    archive = ufs / 'libShengUfs.a'
    scratch = receipt.get('cs_scratch', False)
    if (type(scratch) is not bool or manifest.get('NX769J_CS_SCRATCH', 0) != int(scratch) or
            scratch != ('cs_scratch_inputs' in manifest) or
            scratch != (b'_nx769j_cs_borrow\0' in archive.read_bytes()) or
            scratch != (b'_nx769j_cs_borrow\0' in (apfs / 'libNX769JApfs.a').read_bytes())):
        raise ValueError('Mismatched APFS and root scratch selection')
    if scratch:
        folder = Path(__file__).resolve().parents[1] / 'package/storage'
        expected = {APFS[k]: digest(folder / APFS[k]) for k in ('SCRATCH_PATCH', 'SCRATCH_SOURCE')}
        if not direct or manifest['cs_scratch_inputs'] != expected:
            raise ValueError('Unverified APFS scratch inputs')
    names = subprocess.check_output(['llvm-nm', '-jU', archive], text=True)
    symbols = set(names.splitlines())
    if ('_nx769j_sha256_compress' in symbols) != receipt.get('sha2', False):
        raise ValueError('Resident SHA2 archive differs from the BSD selection')
    if receipt.get('orderly_edl') is True:
        flags = json.loads((out / 'gpu/gpu-build.json').read_text())
        expected = receipt.get('bo_prefix', False)
        gpu_archive = (out / 'gpu/libNX769JGpu.a').read_bytes()
        if (flags.get('bo_prefix', False) is not expected or b'_nx769j_bo_prepare_prefix\0' in gpu_archive or
                (b'_nx769j_bo_prepare_prefix_path\0' in gpu_archive) != expected):
            raise ValueError('GPU and XNU disagree on BO prefix admission')
        cdc = subprocess.check_output(['llvm-nm', '-jU', out / 'cdc/libNX769JCdc.a'], text=True)
        boot = json.loads((ufs / 'drivers/framework.json').read_text())
        gpu = subprocess.check_output(['llvm-nm','-jU',out / 'gpu/libNX769JGpu.a'],text=True)
        if ('_nx769j_ufs_shutdown_state' not in symbols or
                '_nx769j_cdc_orderly_finish' not in cdc.splitlines() or
                '_nx769j_resident_gpu_drain' not in gpu.splitlines() or
                boot.get('orderly_edl') is not True or
                boot['archive_sha256'] != digest(ufs / 'drivers/libNX769JDrivers.a')):
            raise ValueError('Orderly EDL requires matching storage, GPU and console bindings')
    features = {k for k in ('shadow', '16g', 'physical') if f'_nx769j_hfs_{k}_active' in symbols}
    # The 16 GiB mount symbol is exclusive to physical builds. Both grown
    # transports check the geometry argument before accepting any volume.
    body = archive.read_bytes()
    expand = receipt.get('shadow_grow', False)
    packed = receipt.get('shadow_pack', False)
    if (type(packed) is not bool or (packed and not expand) or
            (b'NX769J HFSX packed current=' in body) != packed):
        raise ValueError('Shadow packing requires the matching volatile disk')
    if (type(expand) is not bool or (expand and (mode != 'shadow' or
            (receipt.get('widget_ls_shadow') and receipt.get('root_identity') != 1))) or
            ('_nx769j_hfs_shadow_grow_ready' in symbols) != expand or (b'nx-hfs-grow\0' in body) != expand):
        raise ValueError('Shadow growth transport does not match the mount object')
    if (wanted.get(mode) != features or any(
            (v in body) != mode.endswith('-16g')
            for v in (b'nx-hfs-16\0', b'NX769J HFSX 16GiB admitted'))):
        raise ValueError(f'Storage archive does not implement {mode}')
    return ufs


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ('tree', 'xnu', 'baseline', 'out'):
        ap.add_argument('--' + arg, required=True, type=lambda p: Path(p).resolve())
    print(json.dumps(build(**vars(ap.parse_args())), indent=2))
