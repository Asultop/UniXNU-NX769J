"""Build the optional 24A446 CA message timing hooks in a private mach_msg.c.

Use NX769J_CA_MESSAGES=1 with the mainline resident GPU worker and
NX769J_GPU_RUNNABLE=1. Only the scripted GPU window publishes timing.
Each endpoint independently aggregates 4 ms intervals in a bounded window.
"""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'package/cpu/Nx769jCaMessages.patch'
HEADERS = ROOT / 'package/gpu'
PATCH_SHA = 'abd3319179d197338e962b5893c6bdc90a4a832912ae7802b68684fe7c32263a'
ORIGINAL = '85a96ee426f6a2efb5eb12b5747e77315091d22ea330a26a88abf67883569609'
STAGED = '04853f9b401858d270742e4b62e7585dad5ea42ee1b2eea48b72fb474973d839'
INPUTS = {
    'Nx769jCaMessages.inc': '293f2e02c57816ca3428c350ae561082db4aafe3691c0c44427b8c0f115b419a',
}
FLAGS = ['-DNX769J_CA_MESSAGES=1', '-iquote', str(HEADERS)]
EXPORTS = {'_nx769j_ca_open', '_nx769j_ca_close'}
IMPORTS = {'_absolutetime_to_nanoseconds', '_get_bsdtask_info', '_get_task_uniqueid',
           '_mach_absolute_time', '_bzero', '_nx769j_is_current_presenter',
           '_nx769j_ui_trace_active', '_printf', '_proc_name_address', '_strncmp'}


def enabled(env):
    flag = env.get('NX769J_CA_MESSAGES', '0')
    if flag == '0':
        return False
    if (flag != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0'
            or env.get('XNU_RESIDENT_IO') != '1' or env.get('NX769J_GPU_RUNNABLE') != '1'
            or env.get('NX769J_METAL_PROFILE') != 'mainline'):
        raise ValueError('NX769J_CA_MESSAGES requires the 24A446 arm64e mainline Resident GPU runtime sampler')
    return True


def inputs():
    for name, expected in INPUTS.items():
        path = HEADERS / name
        if path.is_symlink() or sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Changed CA timing header ' + name)
    return dict(version=2, patch_sha256=PATCH_SHA, base_sha256=ORIGINAL, source_sha256=STAGED, headers=INPUTS)


def transform(original):
    data = original.read_bytes()
    patch = PATCH.read_bytes()
    if sha256(data).hexdigest() != ORIGINAL or sha256(patch).hexdigest() != PATCH_SHA:
        raise ValueError('Unexpected mach_msg.c or CA timing patch')
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / 'osfmk/ipc/mach_msg.c'
        dest.parent.mkdir(parents=True)
        dest.write_bytes(data)
        subprocess.run(['patch', '-p1', '--batch', '--forward', '--fuzz=0', '--quiet'],
                       cwd=tmp, input=patch, check=True)
        result = dest.read_bytes()
    if sha256(result).hexdigest() != STAGED:
        raise ValueError('Incomplete CA message timing overlay')
    return result


def stage(original, out):
    inputs()
    data = transform(original)
    dest = out / 'mach_msg.c'
    with dest.open('xb') as stream:
        stream.write(data)
    dest.chmod(0o444)
    return dest


def validate_source(original, src, obj):
    # Quoted includes search beside the C file before the selected include path.
    if (src.parent != obj.parent or obj.name != 'mach_msg.o' or src.name != 'mach_msg.c'
            or src.is_symlink() or sha256(original.read_bytes()).hexdigest() != ORIGINAL
            or sha256(src.read_bytes()).hexdigest() != STAGED
            or any(os.path.lexists(folder / name) for folder in (src.parent, original.parent)
                   for name in INPUTS)):
        raise ValueError('Changed or shadowed private CA message inputs')
    inputs()


def audit(obj, stock):
    """Confirm the worker entry points and restrict dependencies added to IPC."""
    def symbols(flag, path):
        return set(subprocess.check_output(['llvm-nm', flag, path], text=True).splitlines())

    raw = obj.read_bytes()
    if (obj.name != 'mach_msg.o' or obj.is_symlink()
            or symbols('-ju', obj) != symbols('-ju', stock) | IMPORTS
            or symbols('-jgU', obj) != symbols('-jgU', stock) | EXPORTS
            or [raw.count(b'NX769J CA'+kind+b' id=') for kind in (b'B', b'H', b'X', b'S', b'R')] != [2, 1, 0, 0, 0]):
        raise ValueError('Unexpected private CA message object or dependencies')
