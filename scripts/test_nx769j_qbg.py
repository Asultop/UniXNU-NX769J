"""Exercise the bounded PM8550B reader without a handset."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class CdcProgressTests(unittest.TestCase):
    bound = 'NX769J BATT PIL bound gen=7 version=1'

    @staticmethod
    def sample(n, ms, uah, ua=4500000, external=1, status=1, charging=1):
        return (f'NX769J BATT adsp: sample={n} ms={ms} pct=35 uV=7850000 uA={ua} uAh={uah} '
                f'external={external} status={status} charging={charging}')

    def replay(self, rows):
        messages = []
        stream = ObserverText(messages.append)
        raw = ''.join(f'[   36.312189]: {s}\r\n{s}\n' for s in rows).encode()
        self.assertEqual(b''.join(stream.console(raw[i:i+19]) for i in range(0, len(raw), 19)), raw)
        return stream.progress, messages

    def test_net_counter_uses_one_generation_and_retains_signed_delta(self):
        rows = [self.bound, 'NX769J BATT PIL launch valid=1 started=1',
                self.sample(1, 2000, 800000), self.sample(2, 7000, 801000),
                self.sample(3, 12000, 802000), self.sample(15, 72000, 799500)]
        progress, messages = self.replay(rows + rows[2:4])
        self.assertEqual(messages, ['XNU: ' + row + suffix for row, suffix in zip(rows, (
            '', '', '', ' net_uAh=+1000 since_sample=1', ' net_uAh=+2000 since_sample=1',
            ' net_uAh=-500 since_sample=1'))])
        self.assertIsNone(progress.supply_min)

    def test_channel_and_first_request_keep_the_original_generation(self):
        for gen in (7, 8):
            rows = [self.bound, 'NX769J BATT PIL channel gen=7 open_ms=14999',
                    f'NX769J BATT PIL first GET gen={gen} wait_ms=2100',
                    self.sample(1, 18000, 900000), self.sample(2, 23000, 901000)]
            _, events = self.replay(rows)
            self.assertEqual(len(events), 5)
            self.assertEqual('net_uAh=+1000' in events[-1], gen == 7)

    def test_no_net_counter_across_discontinuity(self):
        for gap in ('NX769J BATT PIL bound gen=8 version=1', 'NX769J BATT adsp start gen=7',
                    'NX769J BATT PIL retired gen=7 reason=link', 'NX769J BATT PIL incomplete cycles=1',
                    'NX769J BATT PIL launch unavailable state=0 vacant=1', 'NX769J BATT adsp reset reason=link',
                    'NX769J BATT adsp: sample=broken', self.sample(1, 2000, 900001)):
            with self.subTest(gap=gap):
                _, messages = self.replay([self.bound, self.sample(1, 2000, 900000), gap,
                                           self.sample(2, 7000, 902000)])
                self.assertNotIn('net_uAh', ''.join(messages))
        for bad in ({'ua': -1}, {'ua': 0}, {'ua': 20000001}, {'external': 0}, {'status': 2}, {'charging': 0}):
            with self.subTest(bad=bad):
                _, messages = self.replay([self.bound, self.sample(1, 2000, 1000),
                                           self.sample(2, 4000, 2000, **bad), self.sample(3, 6000, 3000)])
                self.assertNotIn('net_uAh', ''.join(messages))

    def test_only_forward_samples_and_times_in_a_known_generation(self):
        first = self.sample(1, 2000, 1000)
        for rows in ([first, self.sample(2, 4000, 2000)], [self.bound, first, self.sample(1, 4000, 2000)],
                     [self.bound, first, self.sample(2, 2000, 2000)], [self.bound, first, self.sample(2, 1000, 2000)],
                     [self.bound, first, self.sample(3, 6000, 3000)]):
            with self.subTest(rows=rows):
                _, messages = self.replay(rows)
                self.assertEqual(messages, ['XNU: ' + row for row in rows])

    def test_console_gap_loses_generation_even_in_one_read(self):
        raw = (self.bound + '\n' + self.sample(1, 2000, 1000) + '\n' + self.sample(2, 4000, 2000) +
               '\n\r\nNX769J EARLY dropped=0x100\r\n' + self.sample(3, 6000, 3000) + '\n').encode()
        for size in (1, 13, len(raw)):
            messages = []
            stream = ObserverText(messages.append)
            result = b''.join(stream.console(raw[i:i+size]) for i in range(0, len(raw), size))
            self.assertEqual(result, raw.replace(b'\r\nNX769J EARLY dropped=0x100\r\n', b'\n'))
            self.assertEqual(sum('net_uAh=' in message for message in messages), 1)
            self.assertNotIn('net_uAh=', messages[-1])

    def test_distinct_worker_rows_and_bounded_history(self):
        rows = ['NX769J WIFI worker files=4 error=0 result=1 stage=ready',
                'NX769J WIFI worker station=1 attach=0', 'NX769J WIFI worker exit=2 attach=1 error=0']
        _, messages = self.replay(rows)
        self.assertEqual(messages, ['XNU: ' + row for row in rows])
        samples = [self.sample(i * 15, i * 60000, 1000 + i) for i in range(1, 100)]
        workers = [f'NX769J WIFI worker create={i}' for i in range(100)]
        progress, messages = self.replay([self.bound, *samples, *workers])
        self.assertEqual(len(messages), 200)
        self.assertLessEqual(len(progress.events), 1 + 64 + 16)
        self.assertIn('net_uAh=+98 since_sample=15', messages[99])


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
