"""Exercise the bounded PM8550B reader without a handset."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class QbgTests(unittest.TestCase):
    def test_fan_lpg(self):
        self.compile_reader('FanLpg')
        stream = ObserverText()
        rows = ['NX769J FAN unavailable apid=-1 status=1',
                'NX769J FAN lpg apid=123 subtype=b bits=9 hz=19200000 div=3 exp=1 count=409 ctrl=84 direct=1 enabled=1']
        for row in rows:
            stream.console((row + '\n').encode())
        self.assertEqual(list(stream.progress.events.values()), rows)
        self.assertIsNone(stream.progress.supply_min)

    def test_invalid_fan_keeps_the_stable_tuple(self):
        stream = ObserverText()
        row = ('NX769J FAN unavailable apid=566 status=4 subtype=c '
               'size_clk=00 freq=00 high=00 low=00 ctrl=00')
        raw = f'[   39.110010]: {row}\r\n{row}\n'.encode()
        for i in range(0, len(raw), 13):
            stream.console(raw[i:i+13])
        self.assertEqual(list(stream.progress.events.values()), [row])
        self.assertIsNone(stream.progress.supply_min)

    def test_paired_registers(self):
        self.compile_reader('Qbg')

    def test_charger_registers(self):
        self.compile_reader('Scpq')

    def compile_reader(self, name):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / f'package/keys/tests/{name}.cpp'
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'qbg.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(exe)],
                           check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=5)

    def test_input_limits_preserve_cdc_rows(self):
        # Both firmware generations preserve the input record independently of BCL.
        status = ('NX769J SCPQ n=5 usb=1 dc=1 path=wireless state=TERMINATION check=1 sel=255 raw=ff,ff,ff,fffd '
                  'plug=-1 sts4=255 wcfg=65535 cmd_en=-1 s0f_b0=-1 us=1 bt=-1 ft=11 icl=-1 ra=-1 ts=-1')
        self.assertEqual(len(status.split(' n=5 ')[1]), 160)
        limits = 'NX769J SCPQ input n=5 icl_max_ma=12750 icl_final_ma=12750'
        gauge = 'NX769J QBG n=5 apid=521 ocv=48d6,46f0 pon_mv=3629,3534 ibat_raw=c07b ibat2=8000 present2=0 mode=00'
        for rows in ([status, gauge], [status, limits, gauge],
                     [status, limits + ' batif_rt=128 missing=1', gauge]):
            with self.subTest(rows=rows):
                raw = ''.join(f'[   36.312189]: {s}\r\n{s}\n' for s in rows).encode()
                stream = ObserverText()
                self.assertEqual(b''.join(stream.console(raw[i:i+19]) for i in range(0, len(raw), 19)), raw)
                self.assertEqual(list(stream.progress.events.values()), rows)
                self.assertIsNone(stream.progress.supply_min)
                self.assertIsNone(stream.progress.supply_low)
                self.assertIsNone(stream.progress.supply_trip)

    def test_ui_power_window(self):
        stream = ObserverText()
        rows = ['NX769J BCL window samples=98 invalid=1 min_mv=3288 floor=9 band=1 good=0',
                'NX769J BCL current sid=7 valid=1 raw=f0 scaled_ma=-1500',
                'NX769J SCPQ n=9 usb=1 dc=0 path=usb state=DISABLED',
                'NX769J SCPQ input n=10 icl_max_ma=500 icl_final_ma=500',
                'NX769J SCPQ usbin n=10 rt=1 plug=1 collapse=0 uv=0 ov=0',
                'NX769J SCPQ n=39 usb=1 dc=0 path=usb state=FULLON',
                'NX769J QBG n=40 apid=521 ibat_raw=c07b']
        data = ''.join(f'{s}\r\n{s}\n' for s in rows + ['NX769J QBG n=41 apid=521']).encode()
        for i in range(0, len(data), 13):
            stream.console(data[i:i+13])
        self.assertEqual(list(stream.progress.events.values()), rows)
        self.assertIsNone(stream.progress.supply_min)
        self.assertIsNone(stream.progress.supply_low)

    def test_gauge_data_does_not_affect_bcl(self):
        stream = ObserverText()
        rows = [f'NX769J QBG n={n} apid=600 ocv=4e20,ffff pon_mv=3892,-1 ibat_raw=ff00 ibat2=8000 present2=0 mode=00' for n in range(1, 9)]
        rows.extend(['NX769J SCPQ routes id=499 state=501 path=502 dc=505 usb=506 sel=634 batif=503 misc=507',
                     'NX769J SCPQ n=1 usb=1 dc=0 path=usb state=FULLON check=1 sel=1 raw=29,04,e2,1983 plug=1 sts4=4 wcfg=8065',
                     'NX769J SCPQ n=2 usb=1 dc=0 path=usb state=DISABLED check=0 sel=-1 raw=29,04,e2,0087 '
                     'plug=1 sts4=5 wcfg=8065 cmd_en=1 s0f_b0=0 bark_code=31 bite_code=0',
                     'NX769J SCPQ n=3 usb=1 dc=0 path=usb state=DISABLED check=0 sel=1 raw=29,04,e2,0087 '
                     'plug=1 sts4=5 wcfg=8065 cmd_en=1 s0f_b0=1 bark_code=31 bite_code=0 us=0 bt=2',
                     'NX769J SCPQ n=4 usb=1 dc=1 path=wireless state=TERMINATION check=1 sel=255 raw=ff,ff,ff,fffd '
                     'plug=-1 sts4=255 wcfg=65535 cmd_en=-1 s0f_b0=-1 bark_code=31 bite_code=7 us=1 bt=-1',
                     'NX769J SCPQ n=5 usb=1 dc=1 path=wireless state=TERMINATION check=1 sel=255 raw=ff,ff,ff,fffd '
                     'plug=-1 sts4=255 wcfg=65535 cmd_en=-1 s0f_b0=-1 us=1 bt=-1 ft=11 icl=-1 ra=-1 ts=-1',
                     'NX769J SCPQ n=6 usb=1 dc=0 path=usb state=FULLON check=1 sel=1 raw=29,04,e2,1983 '
                     'plug=1 sts4=4 wcfg=8065 cmd_en=1 s0f_b0=1 us=0 bt=0 ft=0 icl=1 ra=0 ts=1',
                     'NX769J SCPQ n=7 usb=1 dc=0 path=usb state=DISABLED check=0 sel=1 raw=29,04,e2,0087 '
                     'plug=1 sts4=5 wcfg=8065 cmd_en=1 s0f_b0=1 us=0 bt=0 ft=0 icl=1 ra=0 ts=1',
                     'NX769J SCPQ n=8 unavailable status=3'])
        self.assertEqual(len(rows[-4].split(' n=5 ')[1]), 160)
        rows.append('NX769J QBG unavailable apid=600 status=3')
        raw = ''.join(f'[   39.110010]: {s}\r\n{s}\n' for s in rows).encode()
        for i in range(0, len(raw), 19):
            stream.console(raw[i:i+19])
        self.assertEqual(list(stream.progress.events.values()), rows)
        self.assertIsNone(stream.progress.supply_min)
        self.assertIsNone(stream.progress.supply_low)
        self.assertIsNone(stream.progress.supply_trip)
