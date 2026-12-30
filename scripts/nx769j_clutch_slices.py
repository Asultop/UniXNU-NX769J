"""Build the two cooperative scheduler units from the same pinned XNU tree."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile


SOURCES = {
    'sched_clutch': '88ef26bab889713a8d7a67f1a59781c9b5edd3fee6f8c28ff190bb4f27515edd',
    'sched_prim': 'f994d2df5064bdd62a4df48c3c4a6890ea60da0ff9672c1cefe87ee293a11fc9',
}
PATCH = Path(__file__).resolve().parents[1] / 'package/cpu/Nx769jClutchSlices.patch'
PATCH_SHA = '1e610c9238b7eb4aaaf9cfd636d33038df9d15a87d3632d816fcee65699d398d'
OUTPUTS = {
    'sched_clutch': 'ec834f1fc4277a0ed65f8efff17c0023c41369cf78754e0eaa1b24c8cfd7a61b',
    'sched_prim': '5da3740ca91cc67f6661ba0e5f2a8ace2614190907e8c0d9915407fd0c933e1a',
}
SYMBOL = b'_nx769j_clutch_scan_thread\0'


def enabled(env):
    flag = env.get('NX769J_CLUTCH_SLICES', '0')
    if flag == '0':
        return False
    required = ('NX769J_PSET_TRACE', 'NX769J_AST_LOCAL', 'XNU_RESIDENT_IO', 'NX769J_ORDERLY_EDL')
    if (flag != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0'
            or any(env.get(k) != '1' for k in required)):
        raise ValueError('Clutch slicing requires the 24A446 Resident scheduler and shutdown hooks')
    return True


def transform(xnu):
    patch = PATCH.read_bytes()
    if sha256(patch).hexdigest() != PATCH_SHA:
        raise ValueError('Changed NX769J scheduler patch')
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        local = work / 'osfmk/kern'
        local.mkdir(parents=True)
        for unit, expected in SOURCES.items():
            source = xnu / 'osfmk/kern' / (unit + '.c')
            data = source.read_bytes()
            if sha256(data).hexdigest() != expected:
                raise ValueError('Changed scheduler source ' + unit)
            (local / source.name).write_bytes(data)
        subprocess.run(['patch', '-p1', '--batch', '--forward', '--fuzz=0', '--quiet'],
                       input=patch, cwd=work, check=True)
        result = {u: (local / (u + '.c')).read_bytes() for u in SOURCES}
        if {u: sha256(data).hexdigest() for u, data in result.items()} != OUTPUTS:
            raise ValueError('Incomplete scheduler adapter')
        return result


def stage(xnu, out):
    pair = transform(xnu)
    for unit, data in pair.items():
        private = out / (unit + '.c')
        with private.open('xb') as stream:
            stream.write(data)
        private.chmod(0o444)
    return {unit: sha256(data).hexdigest() for unit, data in pair.items()}
