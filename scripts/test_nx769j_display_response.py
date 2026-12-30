"""Closed-run timing fixtures. No frames imply changed pixels."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_response import BOOT_LEASE, from_run, measure, notification_abi


PANEL = (b'NX769J PANEL paired target=120 result=ok packets=38 '
         b'first=30/251000 final=31/251000 published=120 trig=0\n')
CLOCK = b'NX769J GPU CP timing enabled=1 state=5 hz=19200000\n'
CONTACT = (b'NX769J TL p id=7 phase=1 x=850 y=550 us=1000000\n'
           b'NX769J TL p id=7 phase=2 x=836 y=550 us=1008000\n'
           b'NX769J TL p id=7 phase=3 x=836 y=550 us=1100000\n')
NOTES = (b'[  0.123456]: SWEET FB: backboardd notifications type 0 on\n'
         b'[  0.124000]: SWEET FB: backboardd sel 72 in 4/0 out 0/0 -> 0xe00002c2\n'
         b'[  1.000292]: NX769J GPU resident vote n=1 level=11 mhz=834 bw=6 rc=0 '
         b'error=0 peak_dC=459 mv=3886 ack=11 fallback=0\n')


def post(swap, begin, end, jobs, cp, ident=7):
    return (f'NX769J TL b id={ident} swap={swap} begin={begin} end={end} q={end+4} '
            f'observed={end-10} jobs={jobs} cp={cp} src=19\n').encode()


def cost(seq, us):
    return (f'NX769J COST seq={seq} us={us} q=64 cold=0 compile=0 lock=0 drain=0 '
            'scheduled=0 shadow=0 writer=0 timeout=0\n').encode()


PRIOR = post(42, 968000, 972000, 10, 20000, ident=6)
SMALL = post(43, 1003000, 1005000, 11, 20624)
LARGE = post(44, 1070000, 1085000, 12, 116624)
LATCH = b'NX769J TL l n=99 frame=700 us=1093000 fence=30 gpu=1000 copy=0 swap=1085004\n'


class Response(unittest.TestCase):
    def test_reference_pan_distance_is_separate_from_first_post(self):
        for start, dx, direction in ((850, -14, 'left'), (150, 14, 'right')):
            contact = b''.join((f'NX769J TL p id=7 phase={phase} x={start+step*dx} '
                                f'y=550 us={1000000+us}\n').encode()
                               for phase, step, us in [(1, 0, 0), (2, 1, 8255), (2, 2, 16511),
                                                       (2, 3, 24714), (3, 3, 90000)])
            report = measure(CLOCK + contact + contact + SMALL + LARGE + LATCH, [7])
            g = report['gestures'][0]
            self.assertEqual(g['first_new_begin']['down_to_begin_us'], 3000)
            pan = g['horizontal_path']
            self.assertEqual(pan['points'], 5)
            self.assertEqual(pan['direction'], direction)
            self.assertEqual(pan['reference_10pt_us'], 16511)
            self.assertEqual(pan['min_step_us'], 8203)
            self.assertEqual(pan['max_step_us'], 8256)
            after = g['first_after_reference']
            self.assertEqual(after['swap'], 44)
            self.assertEqual(after['reference_to_begin_us'], 53489)
            self.assertEqual(after['down_to_latch_us'], 93000)
            self.assertEqual(after['reference_to_latch_us'], 76489)
            self.assertEqual(after['one_job_cp_us'], 5000)
            self.assertIsNone(measure(CLOCK + contact.replace(b'y=550 us=1008255', b'y=540 us=1008255')
                                      + SMALL, [7])['gestures'][0]['horizontal_path'])

    def test_reference_requires_an_ordered_begin_and_preserves_missing_latch(self):
        contact = CONTACT.replace(b'836', b'822')
        def first(rows, trace=contact):
            return measure(CLOCK + trace + rows, [7])['gestures'][0]['first_after_reference']
        self.assertIsNone(first(SMALL + LARGE + LATCH, CONTACT))
        self.assertIsNone(first(SMALL + LARGE.replace(b'swap=44', b'swap=45')))
        self.assertIsNone(first(SMALL.replace(b'begin=1003000', b'begin=0') + LARGE))
        self.assertIsNone(first(post(43, 1008000, 1010000, 11, 20624)))
        missing = first(post(43, 1008001, 1010000, 11, 20624) + LARGE + LATCH)
        self.assertEqual(missing['reference_to_begin_us'], 1)
        self.assertIsNone(missing['reference_to_latch_us'])
        self.assertIsNone(missing['down_to_latch_us'])
        with self.assertRaises(ValueError):
            first(SMALL + LARGE + LATCH.replace(b'us=1093000', b'us=1085003'))

    def test_prior_contact_supplies_only_an_adjacent_snapshot(self):
        data = CLOCK + CONTACT + PRIOR + SMALL + LARGE + LATCH + NOTES
        report = measure(data + data, [7])
        g = report['gestures'][0]
        self.assertEqual(g['first_new_begin']['down_to_begin_us'], 3000)
        self.assertEqual(g['first_new_begin']['moves_before_begin'], 0)
        self.assertEqual(g['first_high_ack_log_us'], 292)
        self.assertEqual([r['one_job_cp_us'] for r in g['initial_swaps']], [32.5, 5000])
        self.assertEqual(g['initial_swaps'][1]['down_to_latch_us'], 93000)
        self.assertIsNone(g['initial_swaps'][0]['down_to_latch_us'])
        self.assertEqual(report['enabled_notifications'], [0])
        self.assertTrue(report['selector_72_bad_argument'])
        self.assertEqual(report['rejected_notification_types'], [])
        rejected = b'[   0.124001]: NX769J NOTIFY72 backboardd rejected=9\n'
        other = rejected.replace(b'backboardd', b'other')
        for kind in (b'0', b'5', b'32', b'9x'):
            other += rejected.replace(b'=9', b'=' + kind)
        self.assertEqual(measure(data + rejected * 2 + other, [7])['rejected_notification_types'], [9])

    def test_no_invented_cp_or_scheduling_evidence(self):
        for prior in (b'', PRIOR.replace(b'swap=42', b'swap=40'),
                      PRIOR.replace(b'jobs=10', b'jobs=9'), PRIOR.replace(b'cp=20000', b'cp=20624'),
                      PRIOR.replace(b'observed=971990', b'observed=0')):
            g = measure(CLOCK + CONTACT + prior + SMALL, [7])['gestures'][0]
            self.assertIsNone(g['initial_swaps'][0]['one_job_cp_us'])
            self.assertIsNone(g['first_high_ack_log_us'])
        bad = CLOCK.replace(b'19200000', b'24000000')
        report = measure(bad + CONTACT + PRIOR + SMALL + LARGE, [7])
        self.assertFalse(report['cp_qualified'])
        self.assertTrue(all(r['one_job_cp_us'] is None for r in report['gestures'][0]['initial_swaps']))

    def test_preexisting_swap_and_incomplete_cost_history(self):
        early = post(43, 996000, 1001000, 11, 20624)
        data = CLOCK + CONTACT + early + LARGE + cost(4, 700000) + cost(6, 900000) + cost(7, 990000)
        r = measure(data + b'NX769J COST seq=8 truncated\n', [7])
        self.assertEqual(r['malformed_cost_records'], 1)
        g = r['gestures'][0]
        self.assertEqual(g['first_enqueue']['down_to_begin_us'], -4000)
        self.assertEqual(g['first_new_begin']['down_to_begin_us'], 70000)
        self.assertEqual(g['pre_down']['intervals_us'], [90000])
        self.assertEqual(g['pre_down']['last_to_down_us'], 10000)
        with self.assertRaises(ValueError):
            measure(data + cost(7, 999999), [7])

    def test_closed_main_only(self):
        raw = BOOT_LEASE + PANEL + CLOCK + CONTACT + SMALL + LARGE
        with TemporaryDirectory() as td:
            run = Path(td)
            cdc = run / 'handset-cdc'
            cdc.mkdir()
            (run / 'logs').mkdir()
            (cdc / 'cdc.raw').write_bytes(raw)
            saved = run / 'logs/gpu-window.json'
            saved.write_text(json.dumps(dict(candidate=dict(sha256=sha256(raw).hexdigest(),
                                                            ids=[7], hz=120))))
            receipt = cdc / 'record.json'
            for state in ('running', 'complete'):
                receipt.write_text(json.dumps(dict(reason=state, returned='ok', bytes=len(raw))))
                if state == 'running':
                    with self.assertRaises(ValueError):
                        from_run(run)
            self.assertEqual(from_run(run)['gestures'][0]['id'], 7)
            saved.write_text(saved.read_text().replace(sha256(raw).hexdigest(), 'stale'))
            with self.assertRaises(ValueError):
                from_run(run)

    @unittest.skipUnless(os.environ.get('NX769J_24A446_CACHE'), 'local owner-symbols cache')
    def test_notification_abi(self):
        abi = notification_abi(Path(os.environ['NX769J_24A446_CACHE']))
        self.assertEqual(abi['types'], dict(hotplug=0, vsync=5, req_dcp_reset=9))
        self.assertEqual(abi['default_pan_hysteresis_pt'], 10)


if __name__ == '__main__':
    unittest.main()
