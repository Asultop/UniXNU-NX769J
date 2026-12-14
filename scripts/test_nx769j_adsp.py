"""Offline checks for the D94AP ADSP observer and firmware boundaries."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from nx769j_adsp import check_service, check_split
from nx769j_cdc_boot import ObserverText


class AdspTests(unittest.TestCase):
    def test_sparse_readers(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        tests = Path(__file__).resolve().parents[1] / 'package/battery/adsp/tests'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'survey.exe'
            for name in ('Survey.cpp', 'ProxyPower.cpp'):
                subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(tests / name),
                                '-o', str(binary)], check=True)
                subprocess.run([binary], check=True, timeout=5)

    def test_metadata_and_bss_extents(self):
        def fixture(size, tail=b'hash', data=b'fw'):
            b = bytearray(52 + 3 * 32)
            b[:7] = b'\x7fELF\x01\x01\x01'
            struct.pack_into('<I', b, 28, 52)
            struct.pack_into('<HH', b, 42, 32, 3)
            struct.pack_into('<8I', b, 52, 0, 0, 0, 0, len(b), 0, 0x07000000, 0)
            struct.pack_into('<8I', b, 84, 1, 0, 0, 0x9df00000, 2, size, 0, 4096)
            struct.pack_into('<8I', b, 116, 0, 0, 0, 0, 4, 4, 0x02000000, 0)
            files = {'adsp.b00': b, 'adsp.b01': data, 'adsp.b02': tail, 'adsp.mdt': b + b'hash'}
            return check_split('adsp', lambda name, maximum: files[name])
        self.assertEqual(fixture(0x4080000)['end'], '0xa1f80000')
        for bad in (0x4080001, 0x4680000, 1, 0x407ffff):
            with self.assertRaises(ValueError):
                fixture(bad)
        with self.assertRaisesRegex(ValueError, 'metadata mismatch'):
            fixture(0x4080000, b'xxxx')
        with self.assertRaisesRegex(ValueError, 'size mismatch'):
            fixture(0x4080000, data=b'f')

    def test_domain(self):
        data = dict(sr_domain=dict(soc='msm', domain='adsp', subdomain='charger_pd', qmi_instance_id=74),
                    sr_service=[dict(provider='tms', service='servreg')])
        check_service(json.dumps(data))
        data['sr_domain']['qmi_instance_id'] = 73
        with self.assertRaises(ValueError):
            check_service(json.dumps(data))

    def test_fragmented_cdc(self):
        probe = ObserverText()
        raw = (b'NX769J ADSP smem rc=0 reads=81 last=0x19f010 items=0xc valid=0xc slave=0 state=0x0\n'
               b'NX769J BAT boot rc=0 reads=72 mv=-1,7854,7855 soc=-1,58,58\n'
               b'NX769J ADSP cmd-db ok=1 reads=1091 lcx=8 lmx=5 xo=4\n'
               b'NX769J ADSP link n=1 rc=0 items=0xc tx=1,0,0 rx=0,0,0 pending=0 slave=0 state=0x0 ready=0 restart=0\n'
               b'NX769J ADSP link n=12 rc=0 items=0xc tx=1,0,0 rx=0,0,0 pending=0 slave=0 state=0x0 ready=0 restart=0\n'
               b'NX769J ADSP fifo n=1 desc=0x1234 tx=0x4567 rx=0x0 layout=0 ro=1\n'
               b'NX769J ADSP stage alloc=1 loads=56 copied=24287528 zero=43396913 sealed=1 meta=1,1 submitted=0\n'
               b'NX769J ADSP proxy ok=1\n'
               b'NX769J ADSP aoss status=0\n'
               b'NX769J ADSP split status=0 image=0 program=0 files=58 hashed=56 bytes=24299936 reads=6150 calls=1900\n')
        for i in range(0, len(raw), 3):
            probe.console(raw[i:i+3])
        self.assertEqual(list(probe.progress.events.values()), raw.decode().splitlines())
