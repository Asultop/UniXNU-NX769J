"""Stage the UART14 vote fix on the pinned 24A446 platform source."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib


SOC = Path('drivers/Unixnu-sm8650-common')
KIT = Path('kits/Sm8650Platform')
REVISION = 'c85bc243c4725e6ec8ff3cf5affd04c53879a8b1'
ORIGINAL = '88dc95e992ff28e98a6caabd153c86883a750410bc098c0408d9711a52d7aa94'
PATCH = '29bd49030f8ef96ed17aaceebb9d506c0dd1f6d8a83e192ed66e6e4f55ac91b0'
RESULT = 'e92be347b2da6a947c301039aaa1ba9a109aa9911001c8b87c4674d49c5fe5c3'


def stage(device, out):
    """Both the Bluetooth object check and Resident must build the same GCC helper."""
    device = Path(device).resolve()
    soc = device / SOC
    lock = tomllib.loads((device / 'unixnu.lock').read_text(encoding='utf8'))
    head = subprocess.check_output(['git', '-C', soc, 'rev-parse', 'HEAD'], text=True).strip()
    if head != REVISION or lock['source']['sm8650']['commit'] != REVISION:
        raise ValueError('UART14 platform revision mismatch')
    data = (soc / KIT / 'Sm8650Gcc.c').read_bytes().replace(b'\r\n', b'\n')
    delta = (device / 'patches' / SOC / 'uart14-lifetime.patch').read_bytes().replace(b'\r\n', b'\n')
    if sha256(data).hexdigest() != ORIGINAL or sha256(delta).hexdigest() != PATCH:
        raise ValueError('UART14 source or patch mismatch')
    # A private staging area avoids applying patches inside a parent Git worktree.
    with tempfile.TemporaryDirectory(prefix='nx769j-gcc-') as temp:
        root = Path(temp).resolve()
        path = root / KIT / 'Sm8650Gcc.c'
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error', '-'],
                       input=delta, check=True, cwd=root, env=env)
        result = path.read_bytes()
    if sha256(result).hexdigest() != RESULT:
        raise ValueError('Unexpected UART14 output')
    dest = Path(out).resolve() / 'uart14' / 'Sm8650Gcc.c'
    if dest.resolve().is_relative_to(soc.resolve()) or dest.parent.is_symlink() or dest.is_symlink():
        raise ValueError('UART14 needs a private build directory')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.read_bytes() != result:
            raise ValueError('Unexpected existing UART14 output')
    else:
        with dest.open('xb') as f:
            f.write(result)
    return dest, dict(revision=REVISION, source_sha256=ORIGINAL, patch_sha256=PATCH, output_sha256=RESULT)
