"""Exercise the offline battery and clock joins without handset data."""
import os
import shutil
import unittest

if __package__:
    from . import nx769j_battery_replay as replay
else:
    import nx769j_battery_replay as replay


ANCHOR = {'version': 1, 'board': 'nx769j', 'raw': 1000, 'utc': 1798000000}


def fixture():
    lines = ['[   14.803000]: NX769J CLOCK apid=51 status=0 raw=1015 efi=4 zone=0 '
             'source=pmic-offset utc=1798000015']
    sidecar = []
    for n in range(1, 9):
        t = 10 + 5*n
        if n <= 3:
            sidecar.append(dict(index=n, apid=51, raw=1000+t, ticks=t*19200000, hz=19200000,
                                monotonic_ns=t*10**9, utc_ns=(ANCHOR['utc']+t)*10**9+20000000))
            lines.extend([f'[{t:5d}.000100]: NX769J RTC n={n} apid=51 status=0 raw={1000+t} '
                          f'ticks={t*19200000} hz=19200000',
                          f'[{t:5d}.000120]: NX769J WALL n={n} seconds={ANCHOR["utc"]+t} usec=120'])
        mv, code = (3836, '4d') if n in (5,6) else (3886, '4e')
        phase, check, state = ('FULLON', 1, '1983') if n == 1 else ('DISABLED', 0, '0087')
        lines.extend([
            f'[{t:5d}.000300]: NX769J LOCALVBAT n={n} sid=7 status=valid mv={mv} code={code} irq=10',
            f'[{t:5d}.000600]: NX769J SCPQ n={n} usb=1 dc=0 path=usb state={phase} check={check} '
            f'sel=1 raw=29,04,e2,{state} plug=1 cmd_en=1 us=0',
            f'[{t:5d}.000700]: NX769J SCPQ input n={n} icl_max_ma=500 icl_final_ma=500 batif_rt=0 missing=0',
            f'[{t:5d}.000800]: NX769J SCPQ usbin n={n} rt=17 plug=1 collapse=0 uv=0 ov=0',
            f'[{t:5d}.000900]: NX769J QBG n={n} apid=521 ocv=5028,4e1e pon_mv=3993,3892 '
            'ibat_raw=c079 ibat2=8000 present2=0 mode=00'])
        if n in (4,6,8):
            lines.append(f'[{t:5d}.001000]: NX769J LOCALPS cell_mv={mv} estimated_pct=58 '
                         'external=1 capable=0 phase=7 charging=0')
    return '\r\n'.join(lines).encode(), sidecar


class BatteryReplay(unittest.TestCase):
    def setUp(self):
        self.data, self.rtc = fixture()

    @unittest.skipUnless(os.environ.get('CXX') or shutil.which('c++'), 'requires C++17')
    def test_filter_and_clock(self):
        report = replay.replay(self.data, self.rtc, ANCHOR)
        self.assertEqual(report['recheck'], [1])
        self.assertEqual(report['max_hold_votes'], 2)
        self.assertEqual(report['missing_timed_publications'], [])
        rows = report['publications']
        self.assertEqual([(p['index'], p['curve_pct'], p['published_estimate_pct'], p['hold_votes'])
                          for p in rows], [(4,58,58,0), (6,48,58,1), (8,58,58,0)])
        self.assertFalse(any(p['charging'] for p in rows))
        self.assertEqual(report['clock']['xnu_elapsed_minus_timer_us'], 0.0)
        self.assertEqual(report['clock']['host_minus_xnu_ms'], [19.88]*3)
        for key in ('live_soc_pct', 'soc_error_pp', 'net_current_ua', 'hardware_counter_uah'):
            self.assertIsNone(report[key])

    def test_publication_gap_and_false_charging(self):
        _, _, rows = replay.observations(self.data)
        expected = [(4,3886,58,1,0,7,0,58,0), (6,3836,58,1,0,7,0,48,1), (8,3886,58,1,0,7,0,58,0)]
        fragment = self.data.replace(b'[   40.001000]:', b'001000]:')
        observed, gaps = replay.compare(fragment, rows, expected)
        self.assertEqual(gaps, [6])
        self.assertEqual([p['index'] for p in observed], [4,8])
        with self.assertRaisesRegex(ValueError, 'publication mismatch'):
            replay.compare(self.data.replace(b'charging=0', b'charging=1', 1), rows, expected)
        with self.assertRaisesRegex(ValueError, 'unexpected publication'):
            replay.compare(self.data + b'\n' + self.data.splitlines()[-1], rows, expected)

    def test_inconsistent_power_detail(self):
        for old, new in ((b'rt=17', b'rt=19'), (b'batif_rt=0', b'batif_rt=2'),
                         (b'usbin n=2', b'usbin n=1'), (b'SCPQ input n=2', b'broken n=2'),
                         (b'cmd_en=1', b'cmd_en=-1'), (b'20.000800', b'20.000100')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                replay.observations(self.data.replace(old, new, 1))

    def test_reject_cross_boot_time_records(self):
        _, groups, _ = replay.observations(self.data)
        for key in ('index', 'ticks', 'apid', 'raw', 'utc_ns'):
            rtc = [row.copy() for row in self.rtc]
            rtc[1][key] += 1000000000 if key == 'utc_ns' else 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay.clock_check(self.data, groups, rtc, ANCHOR)
        with self.assertRaisesRegex(ValueError, 'differs from anchor'):
            replay.clock_check(self.data, groups, self.rtc, dict(ANCHOR, utc=ANCHOR['utc']+1))

    def test_installed_pair(self):
        manifest = dict(inputs=dict(target='ios-27.0.1-24A446', local_power_estimate=True,
                                    clock_reference=ANCHOR),
                        output_sha256='a'*64, vendor_boot_a=dict(output_sha256='b'*64))
        record = dict(continuous=True, reason='complete', bytes=42, binding='c'*64)
        pair = dict(boot_a='a'*64, vendor_boot_a='b'*64)
        install = dict(verified=True, binding=record['binding'], candidate=pair, readback=pair)
        self.assertEqual(replay.binding(manifest, record, install, 42), ANCHOR)
        for changed in (dict(binding='d'*64), dict(verified=False),
                        dict(readback=dict(pair, boot_a='d'*64)), dict(candidate=dict(pair, vendor_boot_a='d'*64))):
            with self.assertRaises(ValueError):
                replay.binding(manifest, record, {**install, **changed}, 42)
        with self.assertRaises(ValueError):
            replay.binding(manifest, record, install, 43)


if __name__ == '__main__':
    unittest.main()
