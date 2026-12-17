"""Check inherited clock and GR0 reads without an MMIO connection."""
import os
from pathlib import Path
import struct
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class GpuObserverTests(unittest.TestCase):
    def test_gates(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        base = Path(__file__).resolve().parents[1] / 'package/gpu/observer'
        for src in (base / 'Test.cpp', base / 'tests/GmuOwnership.cpp'):
            with self.subTest(src=src.name), tempfile.TemporaryDirectory() as work:
                binary = Path(work) / 'gates.exe'
                subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(binary)], check=True)
                subprocess.run([binary], check=True, timeout=5)

    @unittest.skipUnless(os.getenv('NX769J_FIRMWARE'), 'stock firmware directory required')
    def test_bandwidth_routes(self):
        for directory in ('Official/9008', 'HyperOS4/Firmware/Firmware'):
            image = (Path(os.environ['NX769J_FIRMWARE']) / directory / 'aop.img').read_bytes()
            for off, name, address, unit, width, vcd in (
                    (0x1ed10, b'SH0', 0x50004, 4200000, 64, 1),
                    (0x1ec98, b'MC0', 0x50000, 4200000, 16, 0),
                    (0x1ef68, b'ACV', 0x50068, 1, 0, 12),
                    (0x1ee60, b'CN0', 0x50030, 140000, 4, 5)):
                with self.subTest(directory=directory, name=name):
                    key, addr, length, aux = struct.unpack_from('<8s8xIHH', image, off)
                    self.assertEqual((key.rstrip(b'\0'), addr, length), (name, address, 8))
                    self.assertEqual(struct.unpack_from('<IHBB', image, 0x1eba0 + aux), (unit, width, vcd, 0))

    def test_inactive_gpu_context_snapshot(self):
        import runpy
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_gpu_controls']
        prefix = 'NX769J GPU SMMU '
        scan = prefix + 'scan=4 reads=140 last=35000 valid=0 nonfault=0 sid5=0 active=0 slot=255 cb=255 mapped=0\n'
        summary = prefix + 'retained smr=0 all=0 any=0 cb=3ffffc all=2 any=6 mapped=0\n'
        groups = [prefix + f'controls first={i} values=2,6,2,2 mapped=0\n' for i in range(2, 22, 4)]
        good = scan + summary + ''.join(reversed(groups))
        self.assertEqual(list(parse(scan + summary)), [])
        self.assertEqual(list(parse(good + '[ 39.1]: ' + groups[1]))[0][1], 'INFO')
        for bad in (good.replace('any=6', 'any=2'), good.replace('reads=140', 'reads=70'),
                    good.replace(groups[2], ''), good + groups[2].replace('2,6', '6,6'),
                    good.replace('first=18', 'first=19'), good + scan.replace('scan=4', 'scan=0')):
            self.assertEqual(list(parse(bad))[0][1], 'PARTIAL')
        self.assertEqual(list(parse(good.replace('2,6', '2,7')))[0][1], 'FAIL')

    def test_console(self):
        probe = ObserverText()
        data = (b'NX769J GPU ARC match=1 reads=1091 cx=10 mx=10 gfx=15\n'
                b'NX769J GPU DCVS plan=1 bin=0 levels=14 perf=1 bw=ffff0001 sent=0\n'
                b'NX769J GPU PERF plan=1 fw=20060001 header=3a0f gpu=15 gmu=3 sent=0\n'
                b'NX769J GPU BW plan=1 header=3 words=160 ddr=10 cnoc=1 sent=0\n'
                b'NX769J GPU ACD plan=1 header=4507 mask=5ffe rows=13 sent=0\n'
                b'NX769J GPU HFI plan=1 perf=3a0f bw=a003 core=20e dcvs=41e sent=0\n'
                b'NX769J GPU CTRL plan=1 count=8 lpac_id=24 cp_words=11 sent=0\n'
                b'NX769J BCL mirror sid=7 android_ma=-93 cached=1 diagnostic=1\n'
                b'NX769J GPU GMU tcm=0 words=119,10,6 dst=1b400,1d3e6,1d3f7 written=0\n'
                b'NX769J GPU GMU clean=1 line=64 held=1 mapped=0\n'
                b'NX769J GPU GMU released private=1 mapped=0\n'
                b'NX769J GPU gates stage=1 valid=0x7 window=0 off=0x4 observed=0x0 error=0\n'
                b'NX769J GPU clocks cfg=0 memnoc=0 dvm=0 cx=0 hw=0 ahb=0 smmu=0 gmu=0\n'
                b'NX769J GPU CX deferred supply or thermal state\n'
                b'NX769J GPU CX status=0 writes=3 wait_us=3 off=7000 value=1 mask=1f7f cx=f822f800 hw=a800010a ahb=0 vote=1\n'
                b'NX769J GPU GR0 scr0=2f0406 id=4c017e18,40000016,5511 gfsr=0\n'
                b'NX769J GPU SMMU scan=4 reads=140 last=35000 valid=0 nonfault=0 sid5=0 active=0 slot=255 cb=255 mapped=0\n'
                b'NX769J GPU SMMU retained smr=0 all=0 any=0 cb=3ffffc all=2 any=2 mapped=0\n'
                b'NX769J GPU SMMU controls first=2 values=2,2,2,2 mapped=0\n'
                b'NX769J GPU SMMU controls first=18 values=2,2,2,2 mapped=0\n'
                b'NX769J TOUCH delivery presses=2 lifts=2 active=0 pending=0 refused=0 retries=0\n')
        for i in range(0, len(data), 5):
            probe.console(data[i:i+5])
        self.assertEqual(list(probe.progress.events.values()), data.decode().splitlines())
