"""Exercise the resident BSD strategy and UFS adapter without a physical device."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def metadata(plan):
    """Read only the four delta extents containing the six admission sectors."""
    receipt = json.loads((plan / 'delta.json').read_bytes())
    if (receipt['target'] != '9bb0a32f5a86d759ae738ab77cc855f8731a320be9ac4c68df5e5ff0ecc38a33' or
            (receipt['first'], receipt['end_exclusive'], receipt['sector_bytes']) != (119807744, 124002048, 4096)):
        raise ValueError('Unexpected growth fixture')
    cache = {}
    with (plan / 'after.bin').open('rb') as after:
        for block in (0, 4194303, 25, 26, 1, 4858):
            lba = 119807744 + block
            row, = [r for r in receipt['rows'] if r['lba'] <= lba < r['lba'] + r['sectors']]
            if row['offset'] not in cache:
                if not 0 < row['sectors'] <= 16384:
                    raise ValueError('Invalid extent size')
                after.seek(row['offset'])
                data = after.read(row['sectors'] * 4096)
                if len(data) != row['sectors'] * 4096 or hashlib.sha256(data).hexdigest() != row['new']:
                    raise ValueError('Corrupt metadata extent')
                cache[row['offset']] = data
            pos = (lba - row['lba']) * 4096
            yield cache[row['offset']][pos:pos+4096]


class ResidentFlushTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('c++'), 'C++20 compiler required')
    def test_resident_flush(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'sys').mkdir()
            for name in ('buf.h', 'disk.h'):
                (work / 'sys' / name).touch()
            exe = work / 'flush'
            shadow = ['-DNX769J_HFS_SHADOW=1']
            grown = ['-DNX769J_HFS_16G=1']
            for flags in ([], shadow, grown, grown + shadow, shadow + ['-DNX769J_HFS_SHADOW_GROW=1']):
                with self.subTest(flags=flags):
                    subprocess.run(['c++', '-std=c++20', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-parameter', '-I', str(work), *flags,
                                    *shlex.split(os.getenv('CXXFLAGS','')), '-UNDEBUG',
                                    str(ROOT / 'package/tests/Nx769jResidentFlush.cpp'),
                                    '-o', str(exe)], check=True)
                    subprocess.run([str(exe)], check=True, timeout=20)
                    shutdown = subprocess.check_output([str(exe)], text=True, timeout=20,
                                                       env=dict(os.environ, NX769J_TEST_STOP='1'))
                    self.assertEqual(shutdown.splitlines(), [
                        'NX769J UFS FINAL fence=1 sync_ok=1 sync_error=0',
                    ] * 2 + [
                        'NX769J UFS FINAL fence=1 sync_ok=0 sync_error=1',
                    ] * 3 + [
                        'NX769J UFS FINAL fence=1 sync_ok=1 sync_error=0',
                        'PASS 14 shutdown cases, 18 skipped fences and a queued stop',
                    ])
                    print(shutdown.splitlines()[-1])
                    if shadow[0] in flags:
                        subprocess.run([str(exe)], check=True, timeout=20,
                                       env=dict(os.environ, NX769J_TEST_SHADOW_FREEZE='1'))
                    plan = os.environ.get('NX769J_HFS_16G_PLAN')
                    if plan and grown[0] in flags:
                        pages = work / 'metadata.bin'
                        if not pages.exists():
                            pages.write_bytes(b''.join(metadata(Path(plan))))
                        subprocess.run([str(exe)], check=True, timeout=20,
                                       env=dict(os.environ, NX769J_HFS_16G_METADATA=str(pages)))


if __name__ == '__main__':
    unittest.main()
