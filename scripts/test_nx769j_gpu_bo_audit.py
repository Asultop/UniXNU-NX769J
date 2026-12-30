"""Exercise the offline BO audit using the exact clock and counter wire formats."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_gpu_bo_audit as audit

GV = (b'NX769J GV id=7 us=999780 ms=350 ack=1/0/41 retry=1 invalid=0 beat=0 '
      b'supply=1 defer=0 fan=1\n')
GM = (b'NX769J GM id=7 p=1 us=1000000 ms=350 s=1/120/120 g=1/40 w=2/80 m=1/50/50 '
      b'b=4/48500 l=456/2000 x=2/48014/60 slow=1 e=0 d=0\n')
OTHER = GM.replace(b'p=1', b'p=0')
BO = (b'NX769J BO id=7 us=1012500 kib=32768 dt=48003 t=35/100/41300/6330/120/100/15 '
      b'sp=128 q=128 fl=62 rc=0 n=2/3\n')
BEGIN = (b'NX769J TL b id=7 swap=811 begin=1012000 end=1061000 q=1061010 '
         b'observed=1060950 jobs=9 cp=150000\n')
LATCH = (b'NX769J TL l n=300 frame=500 us=1070000 fence=11 gpu=850 copy=0 swap=1061010\n')
NORMAL = GV + GM + BO
WALK_OFF = BO.replace(b'fl=62', b'fl=14').replace(b'n=2/3', b'n=0/3')


def one(data, walk=1):
    report = audit.analyze(data, walk=walk)
    assert len(report['windows']) == 1
    return report['windows'][0]


class Audit(unittest.TestCase):
    def test_peak_enclosed_but_no_call_identity(self):
        wire = NORMAL + OTHER + BEGIN + LATCH
        r = audit.analyze(wire + wire, walk=1)
        self.assertEqual(r['summary']['status'], 'consistent_samples')
        self.assertEqual(r['summary']['largest_stage_counts'], {'wire': 1})
        self.assertEqual(r['summary']['adopted'], 2)
        self.assertEqual(r['summary']['measured'], 3)
        self.assertEqual(r['diagnostics']['BO_echoes'], 1)
        w = r['windows'][0]
        self.assertEqual(w['peak']['rounding_us'], 3)
        self.assertTrue(w['compatible_method2_interval'] and w['first_observed_swap']['encloses_peak'])
        self.assertEqual(w['votes']['samples'], 42)
        self.assertTrue(w['peak']['used'])
        self.assertIn('other', w)
        w = one(wire.replace(b'48014/60', b'48014/124').replace(b'begin=1012000', b'begin=1020000'))
        self.assertFalse(w['compatible_method2_interval'])
        self.assertFalse(w['first_observed_swap']['encloses_peak'])
        self.assertTrue(w['qualified'])

    def test_phase_floor_and_overflow(self):
        for dt in (48000, 48006):
            self.assertTrue(one(NORMAL.replace(b'dt=48003', f'dt={dt}'.encode()))['qualified'])
        for before, after in ((b'dt=48003', b'dt=47999'), (b'dt=48003', b'dt=48007'),
                              (b'q=128', b'q=4294967296'),
                              (b'us=1012500', b'us=18446744073709551615'),
                              (b'rc=0', b'rc=123456789'), (b'rc=0', b'rc=zzz')):
            with self.subTest(after=after):
                self.assertFalse(one(NORMAL.replace(before, after))['qualified'])

    def test_counts_and_cache_combinations(self):
        for before, after in ((b'n=2/3', b'n=0/3'), (b'n=2/3', b'n=4/3'), (b'n=2/3', b'n=0/0'),
                              (b'fl=62', b'fl=63'), (b'fl=62', b'fl=190'), (b'fl=62', b'fl=46'),
                              (b'fl=62', b'fl=126'), (b'fl=62', b'fl=60'), (b'fl=62', b'fl=54'),
                              (b'sp=128', b'sp=0'), (b'q=128', b'q=127'), (b'q=128', b'q=8193'),
                              (b'kib=32768', b'kib=32765'), (b'kib=32768', b'kib=64')):
            with self.subTest(after=after):
                self.assertTrue(one(NORMAL.replace(before, after))['errors'])
        wc = BO.replace(b'fl=62', b'fl=11').replace(b'q=128', b'q=0').replace(b'n=2/3', b'n=0/3')
        self.assertTrue(one(GV + GM + wc)['qualified'])
        failed = BO.replace(b'fl=62', b'fl=28').replace(b'sp=128', b'sp=0').replace(b'rc=0', b'rc=e00002bd')
        self.assertIn('allocation_error', one(GV + GM.replace(b'e=0', b'e=1') + failed)['errors'])

    def test_trace_only_and_missing_or_other_method(self):
        self.assertTrue(one(GV + GM + WALK_OFF, 2)['qualified'])
        self.assertFalse(one(GV + GM + WALK_OFF, 1)['qualified'])
        self.assertFalse(one(NORMAL, 2)['qualified'])
        self.assertFalse(one(NORMAL, 0)['qualified'])
        self.assertIn('missing_slow_allocation', one(GV + GM)['gaps'])
        self.assertFalse(one(GV + GM, 0)['gaps'])
        other = GM.replace(b'x=2/', b'x=4/')
        self.assertIsNone(one(GV + other + BO)['compatible_method2_interval'])
        self.assertTrue(one(GV + other + BO)['qualified'])

    def test_batched_clean_requires_an_adopted_single_page_table(self):
        pages = BO.replace(b'kib=32768', b'kib=83968').replace(b'sp=128 q=128', b'sp=20992 q=20992')
        batch = pages.replace(b'fl=62', b'fl=190')
        report = audit.analyze(GV + GM + batch, walk=1)
        self.assertEqual(report['summary']['batch_cleaned_peaks'], 1)
        for flags, route in ((190, 'none'), (702, 'normal'), (1214, 'empty')):
            tagged = batch.replace(b'fl=190', f'fl={flags}'.encode())
            self.assertEqual(one(GV + GM + tagged)['peak']['wire_prefix'], route)
        for bad in (batch.replace(b'fl=190', b'fl=1726'), BO.replace(b'fl=62', b'fl=1086')):
            self.assertIn('bo_prefix' if b'1086' in bad else 'bo_flags', one(GV + GM + bad)['errors'])
        self.assertFalse(one(GV + GM + pages)['peak']['batch_cleaned'])
        for bad in (batch.replace(b'fl=190', b'fl=158'), batch.replace(b'sp=20992', b'sp=20991'),
                    batch.replace(b'fl=190', b'fl=318')):
            self.assertTrue(one(GV + GM + bad)['errors'])

    def test_disjoint_and_dropped_windows_are_excluded(self):
        for before, after in ((b'us=999780', b'us=500000'), (b'us=999780', b'us=1015000'),
                              (b'us=1000000', b'us=1012510'), (b'us=1012500', b'us=1345000'),
                              (b'd=0', b'd=3'), (b'b=4/', b'b=1/'), (b'/48500', b'/47000'),
                              (b'x=2/48014', b'x=2/47000')):
            with self.subTest(after=after):
                r = audit.analyze(NORMAL.replace(before, after), walk=1)
                self.assertEqual(r['summary']['qualified_peaks'], 0)
                self.assertEqual(r['summary']['measured'], 0)
        for fragment in (GM + BO, GV + BO, GV + OTHER + BO, NORMAL + OTHER.replace(b'ms=350', b'ms=351')):
            self.assertFalse(one(fragment)['qualified'])
        mismatch = audit.analyze(GM + GV + BO.replace(b'id=7', b'id=8'))
        self.assertEqual(mismatch['summary']['qualified_peaks'], 0)
        self.assertEqual(len(mismatch['windows']), 2)

    def test_bad_votes_methods_and_conflicts(self):
        for tag, changed in ((b'fan=1', b'fan=2'), (b'retry=1', b'retry=43'),
                             (b'invalid=0', b'invalid=42'), (b'ack=1/0/41', b'ack=0/0/0'),
                             (b'slow=1', b'slow=0'), (b'e=0', b'e=100'), (b'48014/60', b'48014/351'),
                             (b'x=2', b'x=3'), (b's=1/120/120', b's=0/120/120')):
            self.assertTrue(one(NORMAL.replace(tag, changed))['errors'])
        for extra in (BO.replace(b'q=128', b'q=256'), GV.replace(b'retry=1', b'retry=0'),
                      GM.replace(b'l=456', b'l=457'), BO.rstrip()):
            self.assertFalse(one(NORMAL + extra)['qualified'])

    def test_framing_and_ids(self):
        cut = NORMAL.index(b'41300') + 2
        self.assertTrue(one(NORMAL[:cut] + b'\r\nNX769J WD ACK 12345678\r\n' + NORMAL[cut:])['qualified'])
        for marker in (b'NX769J WD RESET stale', b'\r\nNX769J EARLY dropped=0x20\r\n'):
            with self.assertRaises(ValueError):
                audit.analyze(NORMAL[:cut] + marker + NORMAL[cut:])
        with self.assertRaises(ValueError):
            audit.analyze(audit.window.BOOT_LEASE * 2 + NORMAL)
        for ids in ([], [0], [7, 7], [2**32]):
            with self.assertRaises(ValueError):
                audit.analyze(NORMAL, ids=ids)
        r = audit.analyze(NORMAL + NORMAL.replace(b'id=7', b'id=0'), ids=[7, 8])
        self.assertEqual(r['summary']['qualified_peaks'], 1)
        self.assertEqual(r['diagnostics']['unscoped_BO'], 1)
        self.assertIsNone(r['windows'][1]['peak'])

    def test_closed_cli_never_writes_input(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'cdc.raw'
            wire = audit.window.BOOT_LEASE + NORMAL
            path.write_bytes(wire)
            cli = [sys.executable, '-B', audit.__file__, str(path), '--walk', '1']
            self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 2)
            receipt = path.with_name('record.json')
            receipt.write_text(json.dumps(dict(reason='complete', returned='COM1', bytes=len(wire))))
            report = json.loads(subprocess.check_output(cli))
            self.assertTrue(report['receipt']['byte_count_matched'])
            self.assertEqual(report['summary']['qualified_peaks'], 1)
            self.assertEqual(path.read_bytes(), wire)
            self.assertEqual(len(list(path.parent.iterdir())), 2)
            receipt.write_text(json.dumps(dict(reason='complete', returned='COM1', bytes=len(wire)+1)))
            self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 2)

    @unittest.skipUnless(os.environ.get('NX769J_R341_CDC'), 'optional sealed R341 capture')
    def test_r341(self):
        raw = audit.closed_raw(Path(os.environ['NX769J_R341_CDC'])/'cdc.raw')
        report = audit.analyze(raw, walk=1)
        self.assertEqual(report['sha256'], '41ee0f8dc4c4b603b765befa7b5caaacbecaa74a91d9fac61742e6a213ddaadb')
        summary = report['summary']
        self.assertEqual(summary['status'], 'consistent_samples')
        self.assertEqual((summary['windows'], summary['qualified_peaks'], summary['batch_cleaned_peaks']),
                         (7, 6, 0))
        self.assertEqual((summary['measured'], summary['adopted']), (21, 21))
        self.assertEqual(summary['largest_stage_counts'], {'wire': 6})
        windows = {w['id']: w for w in report['windows']}
        self.assertIsNone(windows[341008]['peak'])
        for ident, wire, clean, inside in ((341002, 35185, 15287, True), (341006, 36869, 15520, True),
                                           (341009, 38567, 15159, False)):
            w = windows[ident]
            peak = w['peak']
            self.assertTrue(w['compatible_method2_interval'])
            self.assertEqual(w['first_observed_swap']['encloses_peak'], inside)
            self.assertEqual((peak['kib'], peak['spans'], peak['prepare_queries']), (83968, 20992, 20992))
            self.assertEqual((peak['stages_us']['wire'], peak['stages_us']['clean']), (wire, clean))


if __name__ == '__main__':
    unittest.main()
