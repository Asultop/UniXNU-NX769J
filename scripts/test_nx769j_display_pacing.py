"""Compare measured direct posts, enqueues and latches without inferring missing stages."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_pacing import analyze


DOWN = b'NX769J TL p id=7 phase=1 x=1 y=1 us=1000\n'
MOVE = b'NX769J TL p id=7 phase=2 x=2 y=1 us=16100\n'
UP = b'NX769J TL p id=7 phase=3 x=3 y=1 us=39000\n'
A = b'NX769J TL l n=40 frame=90 us=10000 fence=30 gpu=2400 copy=0 swap=500\n'
B = b'NX769J TL l n=41 frame=92 us=26667 fence=30 gpu=2560 copy=0 swap=19000\n'
DETAIL = b'NX769J TL d n=41 enter=19100 fenced=19130 ready=21690 posted=22000\n'
CLIENT = b'NX769J TL b id=7 swap=333 begin=12200 end=18920 q=19000 observed=18701 jobs=81 cp=8888\n'


def rows(extra=b'', current=B):
    return DOWN + A + MOVE + extra + current + UP


class DisplayPacing(unittest.TestCase):
    def test_votes_are_sample_counts(self):
        msg = b'NX769J GV id=7 us=1100 ms=208 ack=3/0/22 retry=2 invalid=1 beat=1 supply=1 defer=0\n'
        g = analyze(rows(msg + msg), [7])['gestures'][0]
        self.assertEqual(g['vote_polls']['samples'], 25)
        self.assertEqual(g['vote_polls']['touch'], 22)
        self.assertNotIn('fan_wait', g['vote_polls'])
        explicit = msg.rstrip() + b' fan=1\n'
        self.assertEqual(analyze(rows(explicit), [7])['gestures'][0]['vote_polls']['fan_wait'], 1)
        self.assertNotIn('vote_polls', analyze(rows(explicit.replace(b'fan=1', b'fan=2')), [7])['gestures'][0])
        for bad in (msg.replace(b'invalid=1', b'invalid=24'), msg.replace(b'1100', b'39999'),
                    msg + msg.replace(b'retry=2', b'retry=1')):
            self.assertNotIn('vote_polls', analyze(rows(bad), [7])['gestures'][0])

    def test_single_observed_job(self):
        first = b'NX769J TL b id=7 swap=332 begin=11 end=450 q=500 observed=320 jobs=80 cp=6968\n'
        us = analyze(rows(first + CLIENT), [7])['moving']['us']
        self.assertEqual(us['one_job_cp']['mean'], 100)
        self.assertEqual(us['retirement_to_enqueue']['mean'], 299)
        for invalid in (first.replace(b'80 ', b'79 '), first.replace(b'320 ', b'510 '),
                        first.replace(b'6968', b'8888')):
            us = analyze(rows(invalid + CLIENT), [7])['moving']['us']
            self.assertNotIn('one_job_cp', us)

    def test_no_implicit_stage_estimates(self):
        result = analyze(rows(), [7])
        self.assertEqual(result['gestures'][0]['down_to_new_enqueue_us'], 18000)
        active = result['moving']
        self.assertEqual((active['confirmed_fps'], active['enqueue_fps']), (60.0, 54.054))
        self.assertEqual((active['missed'], active['estimated_misses_before_enqueue']), (1, 1))
        self.assertEqual(active['valid_details'], 0)
        self.assertNotIn('enqueue_to_worker', active['us'])
        self.assertNotIn('swap_begin_to_end', active['us'])

    def test_echo_and_independent_ids(self):
        active = analyze(rows((CLIENT + DETAIL)*2))['moving']
        self.assertEqual(active['valid_details'], 1)
        for key, value in [('enqueue_to_worker', 100), ('reply_to_post', 310),
                           ('post_to_confirmation', 4667), ('swap_begin_to_end', 6720),
                           ('swap_end_to_enqueue', 80)]:
            self.assertEqual(active['us'][key]['median'], value)
        self.assertEqual(active['us']['conversion']['samples'], 1)

    def test_bad_details_and_wrong_join_key(self):
        for bad in (DETAIL.replace(b'19130', b'19160'), DETAIL.replace(b'22000', b'31000'),
                    DETAIL + DETAIL.replace(b'22000', b'22100')):
            out = analyze(rows(bad + CLIENT.replace(b'id=7', b'id=8')))
            self.assertEqual(out['moving']['valid_details'], 0)
            self.assertNotIn('swap_end_to_enqueue', out['moving']['us'])
        out = analyze(rows(CLIENT + CLIENT.replace(b'swap=333', b'swap=332')))
        self.assertEqual(out['diagnostics']['conflicting_begin'], 1)
        self.assertNotIn('swap_end_to_enqueue', out['moving']['us'])

    def test_lost_or_reordered_records(self):
        for bad in (B.replace(b'n=41', b'n=42'), B.replace(b'19000', b'490'),
                    B.replace(b'frame=92', b'frame=97')):
            out = analyze(rows(current=bad))
            self.assertEqual(out['diagnostics']['rejected_intervals'], 1)
            self.assertIsNone(out['moving']['confirmed_fps'])
        with self.assertRaises(ValueError):
            analyze(rows(), [7, 8])
        with self.assertRaises(ValueError):
            analyze(rows(), hz=144)
        with self.assertRaises(ValueError):
            analyze(rows(b'NX769J WD RESET fault\n'))


if __name__ == '__main__':
    unittest.main()
