"""Synthetic checks for concurrent DIRECT swaps and closed capture identity."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_overlap import BOOT_LEASE, from_run, measure


PANEL = (b'NX769J PANEL paired target=120 result=ok packets=38 '
         b'first=30/251000 final=31/251000 published=120 trig=80000004\n')
CONTACT = (b'NX769J TL p id=7 phase=1 x=1 y=1 us=1000\n'
           b'NX769J TL p id=7 phase=2 x=2 y=1 us=16000\n'
           b'NX769J TL p id=7 phase=3 x=3 y=1 us=39000\n')
FIRST = (b'NX769J TL l n=40 frame=90 us=10000 fence=30 gpu=2400 copy=0 swap=500\n'
         b'NX769J TL d n=40 enter=600 fenced=630 ready=3030 posted=3500\n')
EARLY = (b'NX769J TL b id=7 swap=333 begin=3000 end=6897 q=6900 observed=6800 jobs=81 cp=8888\n'
         b'NX769J TL d n=41 enter=6940 fenced=6970 ready=9950 posted=10075\n'
         b'NX769J TL l n=41 frame=91 us=18333 fence=30 gpu=2980 copy=0 swap=6900\n')
LATE = (b'NX769J TL b id=7 swap=333 begin=17000 end=24997 q=25000 observed=24000 jobs=81 cp=8888\n'
        b'NX769J TL d n=41 enter=25100 fenced=25130 ready=27730 posted=27900\n'
        b'NX769J TL l n=41 frame=93 us=35000 fence=30 gpu=2600 copy=0 swap=25000\n')
PRIOR = b'NX769J TL b id=7 swap=332 begin=220 end=490 q=500 observed=470 jobs=80 cp=8000 src=4\n'
STAMP = b'[  0.003504]: '
CLOCK = b'NX769J GPU CP timing enabled=1 state=5 hz=19200000\n'
GM = (b'NX769J GM id=7 p=1 us=125 ms=100 s=1/9600/9600 g=0/0 w=0/0 m=0/0/0 '
      b'b=0/0 l=1000/8000 x=21/9600/27 slow=1 e=0 d=0\n')
GAP = (b'NX769J GAP id=7 swap=333 gap_us=20489 cpu_us=-1 calls=0 '
       b'wait_us=0 obj_us=0 submit_us=0 probe=0/2 drop=0\n')
WINDOW = (CONTACT.replace(b'us=1000', b'us=100') + FIRST + STAMP + PRIOR + PRIOR
          + LATE.replace(b'begin=17000', b'begin=21000'))


def front(data):
    return measure(data, [7])['long_prebegin']


class Overlap(unittest.TestCase):
    def test_successor_reply_before_previous_confirmation(self):
        result = measure((CONTACT + FIRST + EARLY) * 2, [7])
        row = result['moving']
        self.assertEqual(row['intervals'], 1)
        self.assertEqual(row['begin_before_previous_post'], 1)
        self.assertEqual(row['before_previous_confirmation'],
                         dict(begin=1, enqueue=1, prepared=1, reply=1))
        self.assertEqual(row['max_reply_lead_us'], 50)
        self.assertEqual(row['max_reply_to_post_us'], 125)
        self.assertEqual(row['between_confirmations_us']['reply_to_post'], 75)
        self.assertEqual(sum(row['between_confirmations_us'].values()), 8333)
        self.assertEqual(result['long_intervals'], [])

    def test_previous_enqueue_can_predate_contact(self):
        result = measure(CONTACT + FIRST + LATE, [7])
        row = result['long_intervals'][0]
        self.assertEqual((row['swap'], row['n'], row['periods']), (333, 41, 3))
        self.assertEqual(row['enqueue_to_begin_us'], 16500)
        self.assertEqual(row['between_confirmations_us'], dict(
            before_begin=7000, in_swap=7997, end_to_enqueue=3, worker_dispatch=100,
            producer_and_lease=30, conversion=2600, reply_to_post=170, post_to_confirmation=7100))
        self.assertEqual(result['moving']['long_with_prebegin_over_period'], 1)
        self.assertEqual(result['moving']['confirmed_fps'], 40)
        result = front(CONTACT + FIRST + STAMP + PRIOR.replace(b'id=7', b'id=6') + LATE)
        self.assertEqual(result['crosses_down'], 1)
        self.assertEqual(result['after_retirement_log']['us'], 13496)
        self.assertEqual(result['in_contact_after_log']['us'], 13496)
        later = front(CONTACT.replace(b'us=1000', b'us=5000') + FIRST + STAMP + PRIOR + LATE)
        self.assertEqual(later['in_contact_after_log']['us'], 12000)

    def test_release_is_bracketed_by_post_and_serialized_print(self):
        result = front(CLOCK + WINDOW + GM + GAP*2)
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['after_post'], dict(samples=1, us=17500))
        self.assertEqual(result['after_retirement_log'], dict(samples=1, us=17496))
        self.assertEqual(result['after_retirement_log_over_period'], 1)
        self.assertEqual(result['after_confirmation_us'], 11000)
        self.assertEqual(result['with_move_after_confirmation'], 1)
        row = result['intervals'][0]
        self.assertEqual(row['last_move_to_begin_us'], 5000)
        self.assertEqual(row['next_one_job_cp_us'], 46.25)
        self.assertIsNone(front(WINDOW)['intervals'][0]['next_one_job_cp_us'])
        caller = row['previous_caller']
        self.assertEqual(caller['enqueue_to_edge_estimate_us'], 11)
        self.assertIsNone(caller['cpu_us'])
        self.assertEqual(result['gap']['without_drops'],
                         dict(samples=1, cpu_available=0, gap_us=20489, calls=0, busy=0, probes=2))
        self.assertEqual(result['diagnostics']['gap_echoes'], 1)
        self.assertEqual(front(WINDOW.replace(STAMP, b'[  0.022000]: '))['after_retirement_log'],
                         dict(samples=1, us=0))

    def test_unknown_release_never_becomes_zero(self):
        for client, status in (
                (b'', 'missing_client'),
                (PRIOR, 'untimed_only'),
                (b'[  0.003504]: \n' + PRIOR, 'untimed_only'),
                (b'text ' + STAMP + PRIOR, 'untimed_only'),
                (STAMP + PRIOR + b'[  0.003505]: ' + PRIOR, 'clock_conflict'),
                (b'[  0.003499]: ' + PRIOR, 'clock_out_of_range'),
                (b'[  0.025101]: ' + PRIOR, 'clock_out_of_range'),
                (STAMP + PRIOR.replace(b'swap=332', b'swap=331'), 'nonadjacent_swap'),
                (STAMP + PRIOR + PRIOR.replace(b'swap=332', b'swap=400').replace(b'q=500', b'q=520'),
                 'nonadjacent_swap'),
                (STAMP + PRIOR.replace(b'id=7', b'id=8'), 'wrong_contact'),
                (STAMP + PRIOR.replace(b'begin=220', b'begin=0'), 'invalid_client_clock')):
            with self.subTest(status=status):
                result = front(WINDOW.replace(STAMP + PRIOR*2, client))
                self.assertEqual(result['retirement_status'], {status: 1})
                self.assertEqual(result['after_retirement_log'], dict(samples=0, us=None))
                self.assertIsNone(result['intervals'][0]['previous_retirement_log_us'])
                self.assertEqual(result['after_confirmation_us'], 11000)

    def test_gap_peak_coverage_and_unknown_cpu(self):
        for gm, gap in ((GM.replace(b'd=0', b'd=1'), GAP), (GM, GAP.replace(b'drop=0', b'drop=1'))):
            result = front(WINDOW + gm + gap)
            self.assertEqual(result['gap']['windows'][0]['status'], 'matched_with_drops')
            self.assertIsNone(result['gap']['without_drops'])
            self.assertEqual(result['gap']['reported']['cpu_available'], 0)
        result = front(WINDOW + GM + GAP.replace(b'cpu_us=-1', b'cpu_us=0'))
        self.assertEqual(result['gap']['reported']['cpu_available'], 1)
        self.assertEqual(result['intervals'][0]['previous_caller']['cpu_us'], 0)
        result = front(WINDOW.replace(b'frame=93 us=35000', b'frame=92 us=30000') + GM + GAP)
        self.assertEqual(result['count'], 0)
        self.assertEqual(result['gap']['windows'][0]['status'], 'outside_selection')
        self.assertIsNone(result['gap']['reported'])

    def test_cpu_bounds_are_attached_only_to_the_matching_peak(self):
        data = WINDOW + GM + GAP
        gap = (b'NX769J GCPU id=7 v=1 p=0 us=125 n=0/1/0/0/0/0 '
               b't=20489/20482/20489 x=333/20489/1/20482/20489 drop=0\n')
        swap = (b'NX769J GCPU id=7 v=1 p=1 us=125 n=1/0/0/0/0/0 '
                b't=4010/400/402 x=333/4010/0/400/402 drop=0\n')
        prior = front(data)['intervals'][0]
        self.assertNotIn('runtime_peaks', prior)
        result = front(data + gap + swap)['intervals'][0]
        self.assertEqual(result['previous_caller'], prior['previous_caller'])
        self.assertEqual(result['runtime_peaks']['gap']['result'], 'same_thread_skew')
        self.assertEqual(result['runtime_peaks']['in_swap']['runtime']['cpu_floor_bounds_us'], [400, 402])
        other = swap.replace(b'x=333', b'x=332')
        result = front(data + gap + other)['intervals'][0]
        self.assertEqual(set(result['runtime_peaks']), {'gap'})

    def test_gap_requires_one_plausible_adjacent_pair_and_method_window(self):
        for records, status in (
                (GM, 'absent'), (GAP, 'unmatched'),
                (GM + GAP[:-5], 'malformed'),
                (GM + GAP + GAP.replace(b'probe=0/2', b'probe=1/2'), 'conflict'),
                (GM + GAP.replace(b'swap=333', b'swap=332'), 'unmatched'),
                (GM + GAP.replace(b'gap_us=20489', b'gap_us=20501'), 'unmatched'),
                (GM + GAP.replace(b'calls=0', b'calls=2'), 'unmatched'),
                (GM + GAP.replace(b'probe=0/2', b'probe=3/2'), 'unmatched'),
                (GM + GAP.replace(b'cpu_us=-1', b'cpu_us=20490'), 'unmatched')):
            with self.subTest(records=records):
                result = front(WINDOW + records)
                self.assertEqual(result['gap']['windows'][0]['status'], status)
                self.assertIsNone(result['gap']['reported'])
                self.assertIsNone(result['intervals'][0]['previous_caller'])
        self.assertEqual(front(WINDOW + GM + GAP[:-5])['diagnostics']['gap_malformed'], 1)

    def test_wait_records_are_distinct_from_blocked_calls(self):
        sleep = b'NX769J TL w id=7 swap=332 enter=9500 leave=17000 blocked=1 ok=1\n'
        other = b'NX769J TL w id=7 swap=331 enter=16000 leave=22000 blocked=1 ok=0\n'
        probe = b'NX769J TL w id=7 swap=332 enter=18000 leave=18005 blocked=0 ok=1\n'
        result = front(WINDOW + sleep*2 + other + probe)
        self.assertEqual(result['swap_wait_records'], 3)
        self.assertEqual(result['blocking_wait_records'], 2)
        self.assertEqual(result['failed_wait_records'], 1)
        self.assertEqual(result['intervals'][0]['wait_after_confirmation']['blocked_union_us'], 11000)
        conflict = front(WINDOW + sleep + sleep.replace(b'leave=17000', b'leave=16000')
                         + b'NX769J TL w id=7\n')
        self.assertEqual(conflict['diagnostics']['wait_conflicts'], 1)
        self.assertEqual(conflict['diagnostics']['malformed_waits'], 1)
        self.assertIsNone(conflict['intervals'][0]['wait_after_confirmation'])

    def test_method_intersections_cover_only_the_post_confirmation_tail(self):
        other = (b'NX769J GM id=7 p=0 us=125 ms=100 s=0/0/0 g=0/0 w=0/0 m=0/0/0 '
                 b'b=1/14000 l=0/10000 x=4/14000/23 slow=1 e=0 d=0\n')
        free = (b'NX769J M4 id=7 us=9000 dt=14000 take=9000 give=19000 lock=0 retire=0 post=4000 '
                b'bo=4194304 src=1 meta=24576 fail=0 drop=0\n')
        submit = (b'NX769J M21 id=7 us=18000 dt=9600 lock=1000 retire=0 dispatch=8000 '
                  b'other=600 fail=0 drop=0\n')
        result = front(WINDOW + GM + other + free + submit)
        self.assertEqual(result['m4_span_overlap'], dict(samples=1, us=9000))
        self.assertEqual(result['m21_call_overlap'], dict(samples=1, us=3000))
        self.assertEqual(front(WINDOW + GM)['m4_span_overlap'], dict(samples=0, us=None))

    def test_mixed_sources_duplicate_swaps_and_reordered_enqueues_fail(self):
        for data in (WINDOW + PRIOR.replace(b'src=4', b'src=5'),
                     WINDOW + PRIOR.replace(b'q=500', b'q=27000'),
                     WINDOW.replace(STAMP + PRIOR*2, b'') + PRIOR):
            with self.subTest(data=data), self.assertRaises(ValueError):
                front(data)

    def test_clips_swap_at_previous_confirmation(self):
        data = CONTACT + FIRST + LATE.replace(b'begin=17000', b'begin=8000')
        row = measure(data, [7])['moving']
        self.assertEqual(row['between_confirmations_us']['before_begin'], 0)
        self.assertEqual(row['between_confirmations_us']['in_swap'], 14997)
        self.assertEqual(row['in_swap_over_period'], 1)
        self.assertEqual(sum(row['between_confirmations_us'].values()), row['elapsed_us'])

    def test_frame_counter_wrap(self):
        data = CONTACT + FIRST.replace(b'frame=90', b'frame=4294967294') + LATE.replace(
            b'frame=93', b'frame=1')
        self.assertEqual(measure(data, [7])['moving']['panel_periods'], 3)

    def test_refuses_damaged_or_ambiguous_intervals(self):
        for bad in (EARLY.replace(b'posted=10075', b'posted=9999'),
                    EARLY.replace(b'gpu=2980', b'gpu=2000'),
                    EARLY.replace(b'frame=91', b'frame=95'),
                    EARLY.replace(b'n=41', b'n=42'),
                    EARLY.replace(b'id=7', b'id=8'),
                    EARLY.replace(b'copy=0', b'copy=1'),
                    EARLY + EARLY.replace(b'begin=3000', b'begin=2999'),
                    EARLY + EARLY.replace(b'posted=10075', b'posted=10076'),
                    EARLY + b'NX769J TL b id=7\n'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                measure(CONTACT + FIRST + bad, [7])
        for ids in ([], [7, 7], [8], [True]):
            with self.assertRaises(ValueError):
                measure(CONTACT + FIRST + EARLY, ids)
        with self.assertRaises(ValueError):
            measure(CONTACT.replace(b'x=2', b'x=1') + FIRST + EARLY, [7])

    def test_receipt_and_scope(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            cdc, logs = run / 'handset-cdc', run / 'logs'
            cdc.mkdir()
            logs.mkdir()
            def save(raw, periods=1, digest=None):
                (cdc / 'cdc.raw').write_bytes(raw)
                (cdc / 'record.json').write_text(json.dumps(dict(
                    reason='complete', returned='ok', bytes=len(raw))))
                sha = sha256(raw).hexdigest()
                audit = dict(sha256=sha, bytes=len(raw), receipt_checked=True, faults=[], incomplete=[])
                (logs / 'direct-audit.json').write_text(json.dumps(dict(
                    files=dict(cdc=audit, shutdown=dict(faults=['DIRECT reply'])))))
                gpu = dict(sha256=digest or sha, ids=[7], hz=120, clocks=dict(panel_verified=True),
                           gestures=[dict(id=7, down_us=1000, up_us=39000, intervals=1, panel_beats=periods)])
                (logs / 'gpu-window.json').write_text(json.dumps(dict(candidate=gpu)))
            data = BOOT_LEASE + PANEL + CONTACT + FIRST + EARLY
            save(data)
            self.assertEqual(from_run(run)['moving']['intervals'], 1)
            for raw, periods, sha in ((data, 2, None), (data, 1, 'wrong'),
                                      (BOOT_LEASE + data, 1, None),
                                      (data.replace(b'first=30', b'first=15'), 1, None),
                                      (data + b'NX769J WD RESET', 1, None)):
                save(raw, periods, sha)
                with self.assertRaises(ValueError):
                    from_run(run)
            save(data)
            (cdc / 'record.json').write_text('{}')
            with self.assertRaises(ValueError):
                from_run(run)


if __name__ == '__main__':
    unittest.main()
