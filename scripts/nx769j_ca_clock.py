"""Private 24A446 mk_timer.c overlay for the scripted display worker.

The original scheduler, absolute/continuous clock selection and Mach timer
message ABI stay in XNU. Only the critical absolute zero-leeway path in the
two observed tasks can obtain a ticket. A successful send is not receipt.
"""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'package/cpu/Nx769jCaClock.patch'
HEADERS = ROOT / 'package/gpu'
ORIGINAL = '83365c5b0ad0b49ba97d1f8d04f5f5dae6704268002d238cde649cf5956a8a1e'
PATCH_SHA = 'f629cbd3b488008118dc5a6e0fe5cb44f15e0b4d43ae240aa141e403f681a4bc'
STAGED = '7fc3d5b82cf313f39034a79afc960cfdf836a3ff10ae7a82a4dd3856d3389994'
INPUTS = {'Nx769jCaClock.inc': 'c6afe646ed092dfb364814fdbd60c91b66a2648a6a9671277fb3994d81e5c157'}
FLAGS = ['-DNX769J_CA_CLOCK=1', '-iquote', str(HEADERS)]
EXPORTS = {'_nx769j_clock_open', '_nx769j_clock_stop', '_nx769j_clock_close'}
IMPORTS = {'___stack_chk_fail', '___stack_chk_guard', '_absolutetime_to_nanoseconds',
           '_get_bsdtask_info', '_get_task_uniqueid', '_nx769j_is_current_presenter',
           '_nx769j_ui_trace_active', '_printf', '_proc_name_address', '_strncmp'}


def enabled(env):
    flag = env.get('NX769J_CA_CLOCK', '0')
    if flag == '0':
        return False
    if (flag != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0'
            or env.get('NX769J_METAL_PROFILE') != 'mainline' or env.get('XNU_RESIDENT_IO') != '1'
            or env.get('NX769J_CA_MESSAGES') != '1' or env.get('NX769J_GPU_RUNNABLE') != '1'):
        raise ValueError('NX769J_CA_CLOCK requires 24A446 arm64e mainline Resident CA messages and runnable timing')
    return True


def pinned(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing or redirected CA clock input ' + str(path))
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError('Changed CA clock input ' + str(path))
    return data


def inputs():
    pinned(PATCH, PATCH_SHA)
    for name, expected in INPUTS.items():
        pinned(HEADERS/name, expected)
    return dict(version=1, base_sha256=ORIGINAL, patch_sha256=PATCH_SHA,
                source_sha256=STAGED, headers=dict(INPUTS))


def transform(original):
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)/'osfmk/kern/mk_timer.c'
        dest.parent.mkdir(parents=True)
        dest.write_bytes(pinned(original, ORIGINAL))
        subprocess.run(['patch', '-p1', '--batch', '--forward', '--fuzz=0', '--quiet'],
                       input=pinned(PATCH, PATCH_SHA), cwd=tmp, check=True)
        return pinned(dest, STAGED)


def stage(original, out):
    inputs()
    result = transform(original)
    src = out/'mk_timer.c'
    with src.open('xb') as f:
        f.write(result)
    src.chmod(0o444)
    return src


def command(record, src, obj):
    """Reconstruct the private command without consulting the active options."""
    original = Path(record['file'])
    args = record['arguments'].copy()
    if (src.parent != obj.parent or src.name != 'mk_timer.c' or obj.name != 'mk_timer.o'
            or not original.is_absolute() or original.parts[-3:] != ('osfmk', 'kern', src.name)
            or src.resolve() == original.resolve() or obj.is_symlink()
            or any(os.path.lexists(folder/name) for folder in (src.parent, original.parent)
                   for name in INPUTS)):
        raise ValueError('Invalid or shadowed private CA clock inputs')
    inputs()
    pinned(original, ORIGINAL)
    pinned(src, STAGED)
    # Preserve the selected XNU warnings. Block injected features, quote search
    # paths, extra forced headers and unrecorded compiler response files.
    if (args[1:6] != ['-xc', str(original), '-o', obj.name, '--target=arm64e-apple-ios27.0']
            or record.get('output') != obj.name or args.count(str(original)) != 1
            or args.count('-o') != 1 or args.count('-include') != 1
            or args[args.index('-include')+1] != 'meta_features.h'
            or [v for v in args[6:] if v.startswith('--target=')] not in ([], ['--target=arm64e-apple-ios27.0.0'])
            or any(arg.startswith(('-target', '-x', '-iquote', '-imacros', '-ivfsoverlay',
                                   '-Xclang', '-Wp,', '@', '-M', '-save-temps', '-serialize', '--serialize',
                                   '-fmodule', '-fprofile')) for arg in args[6:])
            or any('NX769J_CA_CLOCK' in arg or 'NXCD_' in arg for arg in args)):
        raise ValueError('Unexpected private Mach timer recipe')
    args[2], args[4] = str(src), str(obj)
    return args + FLAGS + ['-iquote', str(original.parent)]


def audit(obj, stock):
    """Compare the private and stock Mach-O entry points and dependencies."""
    def symbols(flag, path):
        return set(subprocess.check_output(['llvm-nm', flag, path], text=True).splitlines())

    raw = obj.read_bytes()
    if (obj.name != 'mk_timer.o' or stock.name != obj.name or obj.is_symlink() or stock.is_symlink()
            or obj.samefile(stock) or raw[:16] != bytes.fromhex('cffaedfe0c0000010200008001000000')
            or symbols('-ju', obj) != symbols('-ju', stock) | IMPORTS
            or symbols('-jgU', obj) != symbols('-jgU', stock) | EXPORTS
            or [raw.count(b'NX769J CD' + kind + b' id=') for kind in (b'T', b'E', b'M')] != [2, 1, 1]):
        raise ValueError('Unexpected private CA clock object or dependencies')
