"""Pair 24A446 SpringBoard filesystem results with the existing abort capture."""
from hashlib import sha256
from pathlib import Path


UNITS = {
    'systemcalls': ('bsd/dev/arm', '7dedfa231f5ad052f3984dccbdf1c0f2f32e67af30820d97ef8a096b4114f00c'),
    'kern_exit': ('bsd/kern', '3898b0960268c6975b22874040de9cefec3e84a5a41542845973a72503f84a28'),
}
HOOK = Path(__file__).resolve().parents[1] / 'package/storage/Nx769jPosterIo.inc'


def enabled(env):
    option = env.get('NX769J_POSTER_IO', '0')
    if option == '0':
        return False
    if (option != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('XNU_RESIDENT_IO') != '1'
            or env.get('NX769J_ORDERLY_EDL') != '1' or env.get('UNIXNU_IOS_VERSION') != '27.0'):
        raise ValueError('Poster IO requires the arm64e 24A446 Resident diagnostic profile')
    return True


def transform(source):
    raw = source.read_bytes()
    if source.stem not in UNITS or sha256(raw).hexdigest() != UNITS[source.stem][1]:
        raise ValueError('Unexpected 24A446 poster input')
    if source.stem == 'systemcalls':
        anchor = b'extern void nx769j_symbol_return(proc_t, unsigned, int);'
        marker = b'\tnx769j_symbol_observe(proc, uthread, code, error);'
        if raw.count(anchor) != 1 or raw.count(marker) != 2:
            raise ValueError('Missing normal or continued syscall return')
        raw = raw.replace(anchor, HOOK.read_bytes().replace(b'\r\n', b'\n') + b'\n' + anchor)
        return raw.replace(marker, marker + b'\n\tnx_poster_io_note(proc, code, error);')
    marker = b'\tconst char *label = ui ? p->p_name : "init";'
    if raw.count(marker) != 1:
        raise ValueError('Missing first abnormal UI exit')
    return raw.replace(marker, marker + b'''
	if (ui == 1u && (rv & 0x7f) == 6) {
		extern void nx769j_poster_io_exit(proc_t);
		nx769j_poster_io_exit(p);
	}''')


def stage(source, out):
    data = transform(source)
    dst = out / source.name
    with dst.open('xb') as stream:
        stream.write(data)
    dst.chmod(0o444)
    return dst
