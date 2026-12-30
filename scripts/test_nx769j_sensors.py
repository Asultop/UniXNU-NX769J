"""Compile the pinned SSC wire subset with the NX769J owner and a synthetic peer."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-sensors.py')))


class SensorClient(unittest.TestCase):
    def test_packet_and_lifetime(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'ssc'
            BUILD['stage'](out)
            flags = ['-O1', '-Wall', '-Wextra', '-Werror', '-UNDEBUG', '-I', str(out)]
            if os.getenv('NX769J_DRIVER_SANITIZERS') == '1':
                flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
            c, cpp = os.getenv('CC', 'cc'), os.getenv('CXX', 'c++')
            src = BUILD['BOARD']
            subprocess.run([c, '-std=c11', *flags, '-c', 'redwood_sensors.c', '-o', 'wire.o'],
                           cwd=out, check=True, timeout=45)
            subprocess.run([cpp, '-std=c++17', *flags, src/'Nx769jSsc.cpp', src/'tests/Ssc.cpp',
                            'wire.o', '-o', 'client'], cwd=out, check=True, timeout=45)
            subprocess.run([out/'client'], cwd=out, check=True, timeout=15)

    def test_source_digest(self):
        with self.assertRaises(ValueError):
            BUILD['verified'](b'unknown', BUILD['INPUTS']['c'])


if __name__ == '__main__':
    unittest.main()
