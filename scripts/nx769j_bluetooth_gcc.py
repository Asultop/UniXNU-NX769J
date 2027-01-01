"""Stage the shared UART14 implementation from the pinned 24A446 platform source."""
from nx769j_soc import soc_root
from hashlib import sha256
from pathlib import Path
import subprocess
import tomllib


KIT = Path('kits/Sm8650Platform')
REVISION = 'bfc5a5ae3953a4ceca7231da186f12f83805606e'
RESULT = 'e92be347b2da6a947c301039aaa1ba9a109aa9911001c8b87c4674d49c5fe5c3'


def stage(device, out):
    """Both the Bluetooth object check and Resident must build the same GCC helper."""
    device = Path(device).resolve()
    soc = soc_root(device)
    lock = tomllib.loads((device / 'unixnu.lock').read_text(encoding='utf8'))
    head = subprocess.check_output(['git', '-C', soc, 'rev-parse', 'HEAD'], text=True).strip()
    if head != REVISION or lock['source']['sm8650']['commit'] != REVISION:
        raise ValueError('UART14 platform revision mismatch')
    data = (soc / KIT / 'Sm8650Gcc.c').read_bytes().replace(b'\r\n', b'\n')
    result = data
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
    return dest, dict(revision=REVISION, source_sha256=RESULT, output_sha256=RESULT)
