"""Host fixtures for GCIVAC v1. No fixture is device evidence."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_gpu_civac as g


CLEAN = (b'NX769J GCLEAN id=101 v=1 mode=1 us=123 n=1 kib=21700 t=401/401 '
         b'src=1/4/0/401 w=0/0/0/1 cancel=0/0/0 err=0 drop=0\n')
SUB = (b'NX769J GCIVAC id=101 v=1 mode=1 us=123 p=0 n=3 kib=45448 t=901/401 '
       b'src=2/801 w=1/0/0/2 cancel=0/1/2 err=0 drop=0\n')
DONE = (b'NX769J GCIVAC id=101 v=1 mode=1 us=123 p=1 n=1 kib=21700 t=630/630 '
        b'src=1/630 w=0/0/0/1 cancel=1/0/0 err=0 drop=0\r\n')
EMPTY = (b'NX769J GCIVAC id=101 v=1 mode=1 us=123 p=1 n=0 kib=0 t=0/0 '
         b'src=0/0 w=0/0/0/0 cancel=0/0/0 err=0 drop=0\n')
DATA = CLEAN + SUB + DONE
WINDOWS = {101: 123}


def build():
    return dict(adreno740_revision=g.PINS['adreno740_revision'],
                adreno740_abi_sha256=g.PINS['adreno740_abi_sha256'],
                adreno740_patches=g.PINS['adreno740_patches'],
                target='arm64e-apple-ios27.0', metal_profile='mainline',
                clean_groups=True, clean_trace=True, civac_groups=True)


class Trace(unittest.TestCase):
    def test_read_only_profile_after_restoration(self):
        current = dict(build(), civac_groups=False, job_phases=False, civac_trace=False)
        with self.assertRaises(ValueError):
            g.build_mode(current, 'other')
        current['adreno740_patches'] = current['adreno740_patches'][:15]
        self.assertIsNone(g.build_mode(current, 'other'))
        with self.assertRaises(ValueError):
            g.build_mode(dict(current, job_phases=True), 'other')
        tagged = dict(build(), civac_groups=False, job_phases=True, civac_trace=True)
        self.assertIs(g.build_mode(tagged, 'other'), False)

    def test_echo_phase_totals_and_unselected_windows(self):
        unrelated = DATA.replace(b'id=101', b'id=99')
        data = unrelated + DATA + b'[  0.123456]: ' + SUB + DONE
        out = g.parse(data, WINDOWS, True, True)['civac']
        self.assertEqual(out['all_trace_echoes'], 2)
        self.assertEqual(len(out['windows']), 1)
        self.assertEqual(out['totals']['source_size_untagged_ci'], 1)
        s = out['totals']['submit']
        self.assertEqual((s['calls'], s['source_size_mean_us'], s['mean_us']), (3, 400.5, 300.333))
        self.assertEqual(s['cancellation_pct_of_offered'], [0, 50, 100])
        self.assertEqual(out['totals']['complete']['peak_us'], 630)

    def test_control_and_weighted_means(self):
        other = (CLEAN + DONE.replace(b'p=1', b'p=0') + EMPTY).replace(b'id=101', b'id=102')
        both = (DATA + other).replace(b'mode=1', b'mode=0')
        out = g.parse(both, {101:123, 102:123}, False, False)['civac']
        self.assertEqual(out['totals']['submit']['mean_us'], 382.75)
        self.assertEqual(out['totals']['submit']['source_size_mean_us'], 477)
        self.assertEqual(out['totals']['submit']['offered'], [3, 3, 3])
        self.assertEqual(out['totals']['complete']['calls'], 1)
        self.assertIsNone(out['windows'][1]['complete']['mean_us'])

    def test_zero_and_independent_modes(self):
        out = g.parse(CLEAN + (SUB + EMPTY).replace(b'mode=1', b'mode=0'), WINDOWS, True, False)
        self.assertEqual(out['clean']['mode'], 1)
        self.assertEqual(out['civac']['mode'], 0)
        self.assertEqual(out['civac']['totals']['complete']['cancellation_pct_of_offered'], [None] * 3)

    def test_no_synthetic_baseline_timing(self):
        self.assertIsNone(g.parse(CLEAN, WINDOWS, True, None)['civac'])
        with self.assertRaises(ValueError):
            g.parse(DATA, WINDOWS, True, None)

    def test_invalid_records(self):
        for case in [b'', SUB[:-1], b'prefix ' + SUB, SUB + SUB.replace(b'901', b'900'),
                     SUB.replace(b'p=0', b'p=2'), SUB.replace(b'p=0', b'p=1'),
                     SUB.replace(b'mode=1', b'mode=0'), SUB.replace(b'v=1', b'v=2'),
                     SUB.replace(b'123', b'124'), SUB.replace(b'id=101', b'id=0'),
                     SUB.replace(b'err=0', b'err=1'), SUB.replace(b'drop=0', b'drop=1'),
                     SUB.replace(b'901', b'4294967296'), SUB.replace(b'45448', b'18446744073709551616'),
                     SUB.replace(b'45448', b'45444'), SUB.replace(b'45448', b'45449'),
                     SUB.replace(b'45448', b'65100'), SUB.replace(b'2/801', b'4/801'),
                     SUB.replace(b'801', b'902'), SUB.replace(b'401', b'398'),
                     SUB.replace(b'401', b'902'), SUB.replace(b'1/0/0/2', b'1/0/0/1'),
                     SUB.replace(b'cancel=0/1/2', b'cancel=0/1/3')]:
            with self.subTest(row=case), self.assertRaises(ValueError):
                g.parse(CLEAN + DONE + case, WINDOWS, True, True)

    def test_empty_and_one_call_constraints(self):
        for case in [EMPTY.replace(b'kib=0', b'kib=4'), EMPTY.replace(b't=0', b't=1'),
                     DONE.replace(b'21700', b'21704'), DONE.replace(b'630/630', b'630/629'),
                     DONE.replace(b'src=1/630', b'src=1/629')]:
            with self.subTest(row=case), self.assertRaises(ValueError):
                g.parse(CLEAN + SUB + case, WINDOWS, True, True)

    def test_requires_matching_gclean_and_shared_ci_ceiling(self):
        for row in [b'', CLEAN.replace(b'1/4/0/401', b'1/2/0/401'), CLEAN.replace(b'123', b'126'),
                    CLEAN.replace(b'mode=1', b'mode=0'), CLEAN.replace(b'drop=0', b'drop=3')]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                g.parse(row + SUB + DONE, WINDOWS, True, True)

    def test_build_receipt(self):
        self.assertIs(g.build_mode(build(), 'new'), True)
        control = dict(build(), civac_groups=False)
        self.assertIs(g.build_mode(control, 'new'), False)
        old = build()
        old.pop('civac_groups')
        # R370 ended at the clean trace, before the writer and IRQ overlays.
        old['adreno740_patches'] = old['adreno740_patches'][:15]
        self.assertTrue(old['adreno740_patches'][-1]['file'].startswith('0015-clean-'))
        self.assertIsNone(g.build_mode(old, g.R370))
        with self.assertRaises(ValueError):
            g.build_mode(dict(old, adreno740_patches=build()['adreno740_patches'][:16]), g.R370)
        for receipt in [old, dict(build(), clean_trace=False), dict(build(), civac_groups=1),
                        dict(build(), clean_groups=False), dict(build(), metal_profile='r272'),
                        dict(build(), adreno740_patches=old['adreno740_patches']),
                        dict(build(), adreno740_revision='other')]:
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                g.build_mode(receipt, 'new')

    def test_unclosed_and_wrong_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cdc = root/'handset-cdc'
            logs = root/'logs'
            cdc.mkdir()
            logs.mkdir()
            (cdc/'cdc.raw').write_bytes(DATA)
            (logs/'gpu-build.json').write_text(json.dumps(build()))
            (logs/'gpu-window.json').write_text(json.dumps(dict(sha256='mismatched', hz=120)))
            for status, error in [('running', 'closed'), ('complete', 'SHA')]:
                (cdc/'record.json').write_text(json.dumps(dict(reason=status, returned='host', bytes=len(DATA))))
                with self.subTest(status=status), self.assertRaisesRegex(ValueError, error):
                    g.analyze(root)

    def test_comparison_never_invents_baseline_phase_deltas(self):
        left = dict(g.parse(CLEAN, WINDOWS, True, None), sha256='a', context={})
        right = dict(g.parse(DATA, WINDOWS, True, True), sha256='b', context={})
        with patch.object(g.gpu_window, 'compare', side_effect=lambda a,b: dict(conditions=[])):
            result = g.compare((left, {}), (right, {}))
            self.assertIsNone(result['civac_delta'])
            self.assertIn('untagged_baseline_has_no_phase_timing', result['conditions'])
            ctrl = dict(right, sha256='c')
            result = g.compare((ctrl, {}), (right, {}))
            self.assertEqual(result['civac_delta']['complete']['mean_us'], 0)
        with self.assertRaises(ValueError):
            g.compare((right, {}), (right, {}))


if __name__ == '__main__':
    unittest.main()
