"""Offline fixtures for one-boot timings and paired Resident GPU windows."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_gpu_window as window


CLOCK = (b'NX769J PANEL paired target=120 result=ok packets=38 first=30,250000 final=30,250000 published=120 trig=0\n'
         b'NX769J GPU CP timing enabled=1 state=5 hz=19200000\n')
DOWN = b'NX769J TL p id=7 phase=1 x=850 y=550 us=1000\n'
MOVE = b'NX769J TL p id=7 phase=2 x=525 y=550 us=16100\n'
UP = b'NX769J TL p id=7 phase=3 x=150 y=550 us=39000\n'
PRE = b'NX769J TL l n=40 frame=90 us=10000 fence=30 gpu=2400 copy=0 swap=500\n'
FIRST = b'NX769J TL l n=41 frame=92 us=26667 fence=30 gpu=2560 copy=0 swap=19000\n'
BEGIN = b'NX769J TL b id=7 swap=333 begin=900 end=18920 q=19000 observed=18701 jobs=81 cp=8888\n'
DETAIL = b'NX769J TL d n=41 enter=19100 fenced=19130 ready=21690 posted=22000\n'
BASE = CLOCK + DOWN + PRE + MOVE + BEGIN + DETAIL + FIRST + UP
GM = (b'NX769J GM id=7 p=1 us=1100 ms=288 s=2/3000/1900 g=2/1000 w=4/6000 m=1/10/10 '
      b'b=1/200 l=10/900 x=6/3100/12 slow=1 e=0 d=2\n')
GV = (b'NX769J GV id=7 us=1100 ms=218 ack=2/0/22 retry=1 invalid=0 beat=0 '
      b'supply=2 defer=0 fan=1\n')
NEXT = b'NX769J TL b id=7 swap=334 begin=37000 end=37800 q=37900 observed=37600 jobs=82 cp=9000\n'
POINT = b'NX769J TL p id=7 phase=2 x=210 y=550 us=29100\n'
GAP = (b'NX769J GAP id=7 swap=334 gap_us=17980 cpu_us=1250 calls=2 '
       b'wait_us=440 obj_us=110 submit_us=0 probe=1/4 drop=0\n')
CPU_GAP = (b'NX769J GCPU id=7 v=1 p=0 us=1100 n=1/0/0/0/0/0 '
           b't=17980/1241/1250 x=334/17980/0/1241/1250 drop=0\n')
CPU_SWAP = (b'NX769J GCPU id=7 v=1 p=1 us=1100 n=1/0/0/0/0/0 '
            b't=906/700/708 x=334/906/0/700/708 drop=0\n')
GW = b'NX769J GW id=7 waits=4 polls=123 extended=79\n'
GCLK = (b'NX769J GCLK id=7 n=8 armed=6 sel=0 ctl=1 f=2/693000/57600 '
        b'r=0/0/0 t=3/2502000/57600\n')
RAW_POINT = b'71 phase=2 x=525 y=550 us=16100\n'
ACK = b'NX769J SWIPE id=7 event=end us=39012 samples=4\n'
FULL = BASE.replace(UP, POINT + UP) + ACK
FRAGMENT = FULL.replace(MOVE, RAW_POINT).replace(b'id=7 ', b'id=71 ')


def perf(t, n, *, scale=1, stamped=True):
    head = f'[   0.{t:06d}]: ' if stamped else ''
    return (f'{head}NX769J GC perf n={n} wall_us={n*900} gpu_us={n*200} stamps=0/{n}/0/0/0 '
            f'cache_us={n*100*scale} submit_kib={n*3} acquire_kib={n*2} jobs={n*2}\n').encode()


class GpuWindow(unittest.TestCase):
    def test_prepared_tables_two_owners_and_echoes(self):
        other = GM.replace(b'p=1', b'p=0')
        msg = (b'NX769J M2 id=7 p=0 us=1800 dt=175 kib=83968 fl=110 t=1/5/107/11/27/21 '
               b'sp=20992 rc=0 n=1/1 drop=2\n')
        presenter = msg.replace(b'p=0 ', b'p=1 ').replace(b'fl=110', b'fl=14').replace(b'n=1/1', b'n=0/1')
        r = window.analyze(BASE + other + GM + 2*msg + presenter, [7])
        self.assertEqual(r['window_diagnostics']['m2_echoes'], 1)
        samples = r['gestures'][0]['method2']
        self.assertEqual(samples['other']['spans'], 20992)
        self.assertEqual(samples['other']['rounding_us'], 3)
        self.assertTrue(samples['other']['tables_adopted'])
        self.assertFalse(samples['compositor']['tables_adopted'])
        self.assertTrue(samples['compositor']['pages_taken'])
        self.assertEqual(samples['compositor']['dropped'], 2)
        for case in (b'', msg[:-5], msg.replace(b'id=7', b'id=0'), msg.replace(b'drop=2', b'drop=1'),
                     msg.replace(b'us=1800', b'us=1000'), msg.replace(b'dt=175', b'dt=171'),
                     msg.replace(b'dt=175', b'dt=178'), msg.replace(b'fl=110', b'fl=78'),
                     msg.replace(b'fl=110', b'fl=111'), msg.replace(b'fl=110', b'fl=46'),
                     msg.replace(b'n=1/1', b'n=2/1'), msg.replace(b'n=1/1', b'n=0/1'),
                     msg.replace(b'sp=20992', b'sp=20993'), msg.replace(b'rc=0', b'rc=e00002bc'),
                     msg + msg.replace(b'us=1800', b'us=1801')):
            with self.subTest(case=case):
                r = window.analyze(BASE + other + GM + case + presenter, [7])
                self.assertIsNone(r['gestures'][0]['method2']['other'])
                self.assertTrue(r['gestures'][0]['method2']['compositor'])
        self.assertIsNone(window.analyze(BASE + GM + msg, [7])['gestures'][0]['method2']['other'])

    def test_prepared_tables_failed_and_not_taken(self):
        msg = (b'NX769J M2 id=7 p=1 us=1300 dt=72 kib=512 fl=44 t=0/1/43/16/0/12 '
               b'sp=0 rc=e00002bc n=0/1 drop=2\n')
        r = window.analyze(BASE + GM.replace(b'e=0', b'e=1') + msg, [7])
        a = r['gestures'][0]['method2']['compositor']
        self.assertEqual(a['status'], 0xe00002bc)
        self.assertTrue(a['tables_prepared'])
        self.assertFalse(a['tables_adopted'] or a['pages_taken'])

    def test_other_client_free(self):
        gm = (b'NX769J GM id=7 p=0 us=1100 ms=288 s=0/0/0 g=0/0 w=0/0 m=0/0/0 '
              b'b=2/25100 l=205/21000 x=4/20100/21 slow=1 e=0 d=2\n')
        m4 = (b'NX769J M4 id=7 us=2100 dt=20100 take=2301 give=19200 lock=200 retire=592 '
              b'post=3000 bo=4194304 src=1 meta=24576 fail=0 drop=2\n')
        rows = window.analyze(BASE + GM + gm + m4 * 2, [7])
        self.assertEqual(rows['window_diagnostics']['m4_echoes'], 1)
        note = rows['gestures'][0]['method4']
        self.assertEqual(note['source'], 'owned')
        self.assertEqual(note['locked_span_us'], 16899)
        self.assertEqual(note['detached_metadata_bytes'], 24576)
        self.assertNotIn('submit_span_overlap_us', note)
        submit = dict(start_us=14000, end_us=24100, lock_wait_us=1220)
        parsed = window._extra(m4, window.M4, 'm4', window.Counter())
        overlap = window._slow_free(parsed[7], rows['gestures'][0]['methods'], submit, window.Counter())
        self.assertEqual(overlap['submit_span_overlap_us'], 5200)
        self.assertEqual(overlap['possible_lock_wait_overlap_us'], 1220)
        self.assertNotIn('owner', overlap)
        for invalid in (m4.replace(b'take=2301', b'take=2201'), m4.replace(b'give=19200', b'give=19203'),
                        m4.replace(b'post=3000', b'post=3005'), m4.replace(b'lock=200', b'lock=2010'),
                        m4.replace(b'src=1', b'src=0'), m4.replace(b'drop=2', b'drop=1'),
                        m4.replace(b'fail=0', b'fail=1'), m4+m4.replace(b'src=1', b'src=3')):
            self.assertIsNone(window.analyze(BASE + GM + gm + invalid, [7])['gestures'][0]['method4'])
        self.assertIsNone(window.analyze(BASE + GM + m4, [7])['gestures'][0]['method4'])
        joined = BASE + GM + gm + m4.replace(b'retire=592', b'retire=0')
        phases = b'NX769J M4P id=7 us=2100 spans=1024 cache=4000 table=12000 owner=32\n'
        self.assertIsNone(window.analyze(joined + phases, [7])['gestures'][0]['method4_phases'])
        clean = joined.replace(b'd=2\n', b'd=0\n').replace(b'drop=2', b'drop=0')
        data = window.analyze(clean + phases * 2, [7])
        self.assertEqual(data['gestures'][0]['method4_phases'],
                         dict(spans=1024, cache_acquire_us=4000, smmu_update_us=12000,
                              owner_clear_us=32, unclassified_us=867))
        self.assertEqual(data['window_diagnostics']['m4p_echoes'], 1)
        for change in (b'us=2101', b'spans=1025', b'spans=0', b'table=13000'):
            old = {b'us': b'us=2100', b'spans': b'spans=1024', b'table': b'table=12000'}[change.split(b'=')[0]]
            bad = phases.replace(old, change)
            self.assertIsNone(window.analyze(clean + bad, [7])['gestures'][0]['method4_phases'])
        for bad in (clean.replace(b'src=1', b'src=2'), clean.replace(b'retire=0', b'retire=1'),
                    clean.replace(b'meta=24576', b'meta=0'), clean + phases.replace(b'owner=32', b'owner=33')):
            self.assertIsNone(window.analyze(bad + phases, [7])['gestures'][0]['method4_phases'])

    def test_flex_timing_and_overlap(self):
        timed = (b'NX769J M21 id=7 us=2000 dt=9100 lock=8000 retire=0 dispatch=1079 '
                 b'other=20 fail=0 drop=2\n')
        gm = (GM.replace(b's=2/3000/1900', b's=2/9200/9100').replace(b'l=10/900', b'l=8000/1100')
              .replace(b'x=6/3100/12', b'x=21/9100/10').replace(b'g=2/1000', b'g=0/0'))
        other = GM.replace(b'p=1', b'p=0').replace(b'x=6/3100/12', b'x=4/7500/8').replace(
            b'b=1/200', b'b=1/7500')
        result = window.analyze(BASE + gm + other + timed * 2, [7])
        self.assertEqual(result['window_diagnostics']['m21_echoes'], 1)
        data = result['gestures'][0]['method21']
        self.assertEqual(data['swap_overlap'], [dict(swap=333, us=9100)])
        self.assertEqual(data['lock_wait_us'], 8000)
        self.assertEqual(data['rounding_us'], 1)
        self.assertEqual(data['other_peak']['method'], 4)
        self.assertTrue(data['other_peak']['guaranteed_overlap'])
        self.assertNotIn('owner', data)
        for invalid in (timed.replace(b'us=2000', b'us=500'), timed.replace(b'dt=9100', b'dt=9200'),
                        timed.replace(b'drop=2', b'drop=0'), timed.replace(b'fail=0', b'fail=1'),
                        timed.replace(b'retire=0', b'retire=8'), timed.replace(b'other=20', b'other=10'),
                        timed + timed.replace(b'us=2000', b'us=2001'), timed[:-5]):
            self.assertIsNone(window.analyze(BASE + gm + invalid, [7])['gestures'][0]['method21'])
        self.assertIsNone(window.analyze(BASE + timed, [7])['gestures'][0]['method21'])

    def test_effective_cp_rate_keeps_vote_labels_and_sample_scope(self):
        sample = BASE + GV + GCLK + GCLK
        r = window.analyze(sample, [7])
        c = r['gestures'][0]['clock_audit']
        self.assertEqual((c['attempts'], c['armed'], c['valid']), (8, 6, 5))
        self.assertEqual(c['floor']['cp_effective_mhz'], 231)
        self.assertEqual(c['touch']['cp_effective_mhz'], 834)
        self.assertIsNone(c['render']['cp_effective_mhz'])
        self.assertEqual(r['window_diagnostics']['gclk_echoes'], 1)
        # Distinct observed rates must not be rounded to a requested table entry.
        row = window.analyze(BASE + GV + GCLK.replace(b'2502000', b'2130000'), [7])['gestures'][0]
        self.assertEqual(row['clock_audit']['touch']['cp_effective_mhz'], 710)
        no = window.analyze(BASE + GV + b'NX769J GCLK id=7 n=8 armed=0 sel=ff ctl=1 f=0/0/0 r=0/0/0 t=0/0/0\n', [7])
        self.assertEqual(no['gestures'][0]['clock_audit']['valid'], 0)
        self.assertIsNone(no['gestures'][0]['clock_audit']['floor']['cp_effective_mhz'])

    def test_bad_cp_rate_never_inferred_from_ack(self):
        for invalid in (b'', GCLK.replace(b'armed=6', b'armed=4'), GCLK.replace(b'n=8', b'n=17'),
                        GCLK.replace(b'57600', b'1'), GCLK.replace(b'2502000', b'999999999'),
                        GCLK.replace(b'r=0/0/0', b'r=1/578000/19200'),
                        GCLK.replace(b'2/693000', b'0/693000'), GCLK + GCLK.replace(b'n=8', b'n=9')):
            data = window.analyze(BASE + GV + invalid, [7])
            self.assertIsNone(data['gestures'][0]['clock_audit'])
        for invalid in (BASE + GCLK, BASE.replace(b'19200000', b'19000000') + GV + GCLK):
            self.assertIsNone(window.analyze(invalid, [7])['gestures'][0]['clock_audit'])

    def test_audit_flag_does_not_enable_production_comparison(self):
        with TemporaryDirectory() as temp:
            left, right = Path(temp)/'left.raw', Path(temp)/'right.raw'
            left.write_bytes(FULL)
            right.write_bytes(FRAGMENT)
            cmd = [sys.executable, '-B', window.__file__, str(left), '--ids', '7',
                   '--compare', str(right), '--compare-ids', '71']
            result = subprocess.run(cmd, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b'Different or incomplete touch traces', result.stderr)
            record = json.loads(subprocess.check_output(cmd + ['--audit-touch'], timeout=20))
            self.assertEqual(record['touch_audit']['fragment_pairs'], 1)
            self.assertNotIn('comparison', record)
            self.assertEqual(record['candidate']['gestures'][0]['points'], 3)
            self.assertEqual((left.read_bytes(), right.read_bytes()), (FULL, FRAGMENT))

    def test_touch_audit_keeps_full_record_rule_and_unchanged_measurements(self):
        a = window.analyze(FULL, [7])
        b = window.analyze(FRAGMENT, [71])
        self.assertEqual(b['gestures'][0]['points'], 3)
        with self.assertRaisesRegex(ValueError, 'Different or incomplete'):
            window.compare(a, b)
        checked = window.audit_touch(FULL, a, FRAGMENT, b)
        self.assertEqual((checked['strict_pairs'], checked['fragment_pairs']), (0, 1))
        f = checked['pairs'][0]['fragment']
        self.assertEqual(f['side'], 'candidate')
        self.assertEqual(f['raw_offset'], FRAGMENT.index(RAW_POINT))
        self.assertEqual(f['raw_line'], RAW_POINT.decode().rstrip())
        self.assertEqual(f['adjacent_us'], [1000, 29100])
        self.assertEqual(f['samples'], 4)
        self.assertEqual(window.audit_touch(FRAGMENT, b, FULL, a)['pairs'][0]['fragment']['side'], 'baseline')
        self.assertEqual(window.audit_touch(FULL, a, FULL, a)['strict_pairs'], 1)
        self.assertEqual(b, window.analyze(FRAGMENT, [71]))
        with self.assertRaises(ValueError):
            window.audit_touch(FULL, b, FRAGMENT, a)

    def test_ambiguous_or_unmatched_touch_bytes_stay_unresolved(self):
        a = window.analyze(FULL, [7])
        for bad in (b'', RAW_POINT + RAW_POINT, b'abc ' + RAW_POINT, RAW_POINT.rstrip(),
                    RAW_POINT.replace(b'71 ', b'72 '), RAW_POINT.replace(b'x=525', b'x=526'),
                    RAW_POINT.replace(b'phase=2', b'phase=1'), RAW_POINT.replace(b'y=550 ', b''),
                    RAW_POINT.replace(b'16100', b'29100'), RAW_POINT.replace(b'16100', b'999'),
                    RAW_POINT.replace(b'16100', b'18446744073709551616')):
            wire = FRAGMENT.replace(RAW_POINT, bad)
            with self.subTest(bad=bad):
                self.assertEqual(window.audit_touch(FULL, a, wire, window.analyze(wire, [71]))['unresolved_pairs'], 1)
        for wire in (FRAGMENT.replace(b'samples=4', b'samples=3'), FRAGMENT.split(b'NX769J SWIPE')[0],
                     FRAGMENT + b'NX769J SWIPE id=71 event=end us=39015 samples=4\n',
                     FRAGMENT.replace(RAW_POINT, RAW_POINT + MOVE.replace(b'id=7 ', b'id=8 ')),
                     FRAGMENT.replace(b'event=end', b'event=cancel'),
                     FRAGMENT.replace(b'us=39012', b'us=38000'),
                     FRAGMENT.replace(RAW_POINT, b'').replace(ACK.replace(b'id=7 ', b'id=71 '),
                             RAW_POINT + ACK.replace(b'id=7 ', b'id=71 ')),
                     FRAGMENT.replace(b'x=210', b'x=211')):
            self.assertEqual(window.audit_touch(FULL, a, wire, window.analyze(wire, [71]))['fragment_pairs'], 0)

    def test_pipeline_only_compares_adjacent_confirmed_swaps_inside_contact(self):
        second = (b'NX769J TL b id=7 swap=334 begin=22000 end=35600 q=35750 observed=35500 jobs=82 cp=9000\n'
                  b'NX769J TL l n=42 frame=93 us=38800 fence=30 gpu=2000 copy=0 swap=35750\n')
        data = BASE.replace(UP, POINT + second + UP)
        p = window.analyze(data, [7])['contact_pipeline']
        self.assertEqual((p['intervals'], p['begin_before_previous_latch']), (1, 1))
        self.assertEqual((p['begin_to_end_median_us'], p['begin_to_end_over_period']), (13600, 1))
        self.assertEqual((p['short_gaps'], p['late_enqueue_after_short_gap']), (1, 1))
        self.assertEqual(p['previous_latch_to_begin_median_us'], -4667)
        for bad in (data.replace(b'n=42', b'n=44'), data.replace(POINT, b''),
                    data.replace(b'frame=93', b'frame=98'), data.replace(b'us=38800', b'us=41100')):
            self.assertEqual(window.analyze(bad, [7])['contact_pipeline']['intervals'], 0)

    def test_contact_gap_preserves_queue_clock_and_matched_caller_sample(self):
        sample = BASE.replace(UP, POINT + NEXT + UP) + GM + GAP + GW
        g = window.analyze(sample + GAP + GW, [7])['gestures'][0]
        peak = g['prebegin']['peak']
        self.assertEqual((peak['swap'], peak['gap_us'], peak['moves']), (334, 18000, 1))
        self.assertEqual((peak['jobs'], peak['previous_latch_to_begin_us']), (1, 10333))
        self.assertEqual(g['prebegin']['caller']['cpu_us'], 1250)
        self.assertEqual(g['prebegin']['caller']['gap_us'], 17980)
        self.assertEqual(g['polling']['extended'], 79)
        no_cpu = sample.replace(b'cpu_us=1250', b'cpu_us=-1')
        self.assertIsNone(window.analyze(no_cpu, [7])['gestures'][0]['prebegin']['caller']['cpu_us'])

    def test_gcpu_distinguishes_swap_return_from_entry_and_keeps_legacy_peak(self):
        old = BASE.replace(UP, POINT + NEXT + UP) + GM + GAP
        prior = window.analyze(old, [7])['gestures'][0]
        self.assertNotIn('edge_runtime', prior)
        report = window.analyze(old + b'[  0.200000]: ' + CPU_GAP*2 + CPU_SWAP, [7])
        self.assertEqual(report['window_diagnostics']['gcpu_echoes'], 1)
        gesture = report['gestures'][0]
        edges = gesture.pop('edge_runtime')
        self.assertEqual(gesture, prior)
        gap = edges['gap']
        self.assertEqual(gap['same_thread_runtime']['off_cpu_floor_bounds_us'], [16729, 16739])
        self.assertEqual(gap['peak']['result'], 'same_thread')
        self.assertEqual(gap['dropped_methods'], 2)
        swap = edges['in_swap']['peak']
        self.assertEqual(swap['wall_us'], 906)
        self.assertEqual(swap['runtime']['cpu_floor_bounds_us'], [700, 708])
        self.assertEqual(swap['begin_to_end_entry_us'], 800)
        self.assertEqual(swap['end_entry_to_enqueue_us'], 100)
        self.assertEqual(swap['enqueue_to_edge_estimate_us'], 6)

    def test_gcpu_reasons_for_historical_negative_cpu(self):
        old = BASE.replace(UP, POINT + NEXT + UP) + GM + GAP.replace(b'cpu_us=1250', b'cpu_us=-1')
        self.assertNotIn('edge_runtime', window.analyze(old, [7])['gestures'][0])
        for reason, label in enumerate(('same_thread_skew', 'changed_thread', 'missing_tid',
                                        'runtime_regression', 'exceeds_bracket'), 1):
            counts = '/'.join(str(int(j == reason)) for j in range(6))
            times = '17980/17978/17980' if reason == 1 else '0/0/0'
            limits = '17978/17980' if reason == 1 else '0/0'
            line = (f'NX769J GCPU id=7 v=1 p=0 us=1100 n={counts} t={times} '
                    f'x=334/17980/{reason}/{limits} drop=0\n').encode()
            g = window.analyze(old + line, [7])['gestures'][0]
            self.assertIsNone(g['prebegin']['caller']['cpu_us'])
            peak = g['edge_runtime']['gap']['peak']
            self.assertEqual(peak['result'], label)
            if reason == 1:
                self.assertEqual(peak['runtime']['off_cpu_floor_bounds_us'], [0, 2])
            else:
                self.assertIsNone(peak['runtime'])
                self.assertIsNone(g['edge_runtime']['gap']['same_thread_runtime'])

    def test_gcpu_rejects_wrong_generation_inconsistent_clocks_and_conflicts(self):
        base = BASE.replace(UP, POINT + NEXT + UP) + GM
        for line in (CPU_GAP.replace(b'v=1', b'v=2'), CPU_GAP[:-3], b'unrelated ' + CPU_GAP,
                     CPU_GAP[:-1] + b' other=7\n', CPU_GAP.replace(b'n=1', b'n=2'),
                     CPU_GAP.replace(b'1100', b'1101'), CPU_GAP.replace(b'x=334', b'x=333'),
                     CPU_GAP.replace(b'17980', b'17981'), CPU_GAP.replace(b'1250', b'1251'),
                     CPU_GAP.replace(b't=17980', b't=17979'), CPU_GAP.replace(b'drop=0', b'drop=1'),
                     CPU_GAP.replace(b'n=1', b'n=0'), CPU_GAP.replace(b'n=1', b'n=3'),
                     CPU_GAP.replace(b'/1241/', b'/1251/'), CPU_GAP.replace(b'/1241/', b'/4294967296/'),
                     CPU_GAP + CPU_GAP.replace(b'1241', b'1240'), CPU_SWAP.replace(b'906', b'898'),
                     CPU_SWAP.replace(b'906', b'289000'), CPU_SWAP.replace(b'n=1/0', b'n=0/1'),
                     CPU_GAP + CPU_SWAP.replace(b'drop=0', b'drop=1')):
            with self.subTest(line=line):
                g = window.analyze(base + GAP + line, [7])['gestures'][0]
                self.assertNotIn('edge_runtime', g)
                self.assertEqual(g['prebegin']['caller']['cpu_us'], 1250)
        self.assertNotIn('edge_runtime', window.analyze(base + CPU_GAP, [7])['gestures'][0])
        self.assertNotIn('edge_runtime', window.analyze(BASE + CPU_SWAP, [7])['gestures'][0])

    def test_gcpu_short_gap_needs_no_legacy_long_peak(self):
        data = BASE.replace(UP, POINT + NEXT.replace(b'begin=37000', b'begin=27000') + UP) + GM
        line = CPU_GAP.replace(b'17980', b'7980')
        g = window.analyze(data + line, [7])['gestures'][0]
        self.assertIsNone(g['prebegin']['caller'])
        self.assertEqual(g['edge_runtime']['gap']['peak']['enqueue_to_edge_estimate_us'], 20)

    def test_gap_and_polling_never_repair_missing_or_conflicting_evidence(self):
        data = BASE.replace(UP, POINT + NEXT + UP) + GM
        for stamp in (GAP.replace(b'17980', b'18001'), GAP.replace(b'1/4', b'5/4'),
                      GAP + GAP.replace(b'1250', b'1220'), GAP.replace(b'334', b'335')):
            self.assertIsNone(window.analyze(data + stamp, [7])['gestures'][0]['prebegin']['caller'])
        for bad in (GW.replace(b'4 polls', b'5 polls'), GW + GW.replace(b'79', b'71'),
                    GW.replace(b'79', b'179')):
            self.assertIsNone(window.analyze(data + bad, [7])['gestures'][0]['polling'])
        for broken in (data.replace(b'334', b'338'), data + NEXT.replace(b'9000', b'9900')):
            self.assertIsNone(window.analyze(broken + GAP, [7])['gestures'][0]['prebegin']['peak'])

    def test_voltage_context_and_vote_distribution_stay_separate(self):
        sid = b'[  0.000900]: NX769J LOCALVBAT n=20 sid=7 status=valid mv=3687 code=4a irq=10\n'
        other = b'[  0.015000]: NX769J FAN demand hot=455 sample=1 mv=3637 us=2700\n'
        a = window.analyze(sid + BASE + GV, [7])
        b = window.analyze(sid + BASE + other + GV.replace(b'2/0/22', b'2/22/0'), [7])
        self.assertEqual([x['mv'] for x in b['gestures'][0]['sid7']], [3687, 3637])
        changes = window.compare(a, b)
        self.assertIn('supply_context_differs', changes['conditions'])
        self.assertIn('vote_mix_differs', changes['conditions'])
        self.assertEqual(changes['pairs'][0]['vote_counts'], [[2, 0, 22], [2, 22, 0]])
        invalid = window.analyze(sid.replace(b'code=4a', b'code=7f') + BASE, [7])
        self.assertIsNone(invalid['gestures'][0]['sid7'][0]['mv'])

    def test_independent_boot_ids_and_clock_conditions(self):
        data = BASE + GM + GV + perf(1500, 16) + perf(31000, 32)
        candidate = data.replace(b'id=7 ', b'id=99 ').replace(b'cache_us=3200', b'cache_us=3000')
        a = window.analyze(data, [7])
        b = window.analyze(candidate, [99])
        delta = window.compare(a, b)
        self.assertEqual(delta['pairs'][0]['ids'], [7, 99])
        self.assertEqual(delta['gc_per_conversion']['global_cache_us'], -12.5)
        self.assertEqual(delta['confirmed_fps'], 0)
        self.assertIsNone(delta['producer_per_job'])
        changed = window.analyze(candidate.replace(b'19200000', b'19600000'), [99])
        self.assertIn('cp_clock_unqualified', window.compare(a, changed)['conditions'])
        with self.assertRaises(ValueError):
            window.compare(a, window.analyze(candidate.replace(b'x=525', b'x=526'), [99]))
        with self.assertRaises(ValueError):
            window.compare(a, window.analyze(candidate, [99], tail_ms=500))

    def test_producer_and_gc_use_independent_endpoints(self):
        p = (b'[  0.002000]: NX769J PRODUCER n=32 scoped=32 issue_us=800 observe_us=900 retire_us=100 cp_us=600 valid=32\n'
             b'[  0.023000]: NX769J PRODUCER n=64 scoped=64 issue_us=1600 observe_us=1800 retire_us=200 cp_us=1200 valid=64\n')
        out = window.analyze(BASE + p, [7])
        cost = out['counter_window']['producer']
        self.assertEqual(cost['per_job']['issue_us'], 25.0)
        self.assertEqual(cost['cp_us_per_valid'], 18.75)
        self.assertEqual(out['counter_window']['gc']['status'], 'insufficient')

    def test_counter_endpoints_use_only_timed_samples_in_window(self):
        d = (BASE + perf(900, 16) + perf(2500, 32) + perf(2500, 32, stamped=False)
             + perf(30000, 48) + perf(40000, 64))
        out = window.analyze(d, [7])
        cost = out['counter_window']['gc']
        self.assertEqual(cost['status'], 'ok')
        self.assertEqual((cost['first_n'], cost['last_n'], cost['conversions']), (32, 48, 16))
        self.assertEqual(cost['delta']['global_jobs'], 32)
        self.assertEqual(cost['per_conversion']['global_cache_us'], 100)
        self.assertEqual(cost['cp_us_per_valid'], 200)
        self.assertEqual(out['counter_window']['producer']['status'], 'insufficient')
        self.assertEqual(window.analyze(d, [7], tail_ms=2)['counter_window']['gc']['last_n'], 64)
        self.assertIsNone(window.analyze(d.replace(b'hz=19200000', b'hz=19000000'), [7])
                          ['counter_window']['gc']['cp_us_per_valid'])

    def test_no_delta_across_bad_counters(self):
        for bad in (perf(35000, 48), perf(2000, 32), perf(25000, 32, stamped=False),
                    perf(25000, 32) + perf(25000, 32, scale=2),
                    perf(25000, 32).replace(b'0/32/', b'0/29/'),
                    perf(25000, 32).replace(b'cache_us=3200', b'cache_us=1')):
            result = window.analyze(BASE + perf(3000, 16) + bad, [7])['counter_window']['gc']
            self.assertNotIn('delta', result)
            self.assertNotEqual(result['status'], 'ok')

    def test_methods_and_votes_have_distinct_tails_and_owner_scope(self):
        other = GM.replace(b'p=1', b'p=0')
        data = BASE + GM + GM + other + GV + GV
        r = window.analyze(data, [7])
        g = r['gestures'][0]
        self.assertEqual(g['methods']['compositor']['submit']['mean_us'], 1500)
        self.assertEqual(g['methods']['other']['slowest']['method'], 6)
        self.assertEqual(g['methods']['dropped'], 2)
        self.assertEqual(g['vote_polls']['fan_wait'], 1)
        self.assertEqual(r['summary']['votes']['samples'], 24)
        self.assertEqual(r['summary']['compositor']['wait']['count'], 4)
        for bad in (GM.replace(b'1100', b'40000'), GM + GM.replace(b'd=2', b'd=1'),
                    other + GM.replace(b'ms=288', b'ms=270'), GM.replace(b'slow=1', b'slow=11')):
            g = window.analyze(BASE + bad, [7])['gestures'][0]
            self.assertIsNone(g['methods'])
        self.assertIsNone(window.analyze(BASE, [7])['summary']['votes'])

    def test_mainline_flex_slowest_preserves_submit_and_legacy_scope(self):
        flex = GM.replace(b'g=2/1000', b'g=0/0').replace(b'x=6/3100', b'x=21/1900')
        row = window.analyze(BASE + flex, [7])['gestures'][0]
        client = row['methods']['compositor']
        self.assertEqual(client['slowest']['method'], 21)
        self.assertEqual(client['submit']['sum_us'], 3000)
        self.assertIsNone(client['conversion_submit']['mean_us'])
        self.assertIsNone(row['polling'])
        legacy = GM.replace(b'x=6/3100', b'x=19/1900')
        old = window.analyze(BASE + legacy + GW, [7])['gestures'][0]
        self.assertEqual(old['methods']['compositor']['conversion_submit']['count'], 2)
        self.assertEqual(old['polling']['pauses'], 123)
        for bad in (flex.replace(b'x=21/', b'x=20/'), flex.replace(b'x=21/', b'x=22/'),
                    flex.replace(b'g=0/0', b'g=2/1000'), flex.replace(b'x=21/1900', b'x=21/2100')):
            self.assertIsNone(window.analyze(BASE + bad, [7])['gestures'][0]['methods'])

    def test_first_post_contact_enqueue_preserves_signed_begin(self):
        row = window.analyze(BASE + BEGIN, [7])['gestures'][0]
        first = row['first']
        self.assertEqual((first['client_swap'], first['latch_n'], first['panel_frame']), (333, 41, 92))
        self.assertEqual(first['down_to_begin_us'], -100)
        self.assertEqual(first['begin_to_end_us'], 18020)
        self.assertEqual(first['end_to_enqueue_us'], 80)
        self.assertEqual(first['enqueue_to_latch_us'], 7667)
        self.assertEqual(first['down_to_latch_us'], 25667)
        self.assertEqual(row['confirmed_fps'], 60.0)

    def test_invalid_or_missing_links_remain_unmeasured(self):
        for data in (BASE.replace(BEGIN, b''), BASE.replace(b'id=7 swap', b'id=8 swap'),
                     BASE + BEGIN.replace(b'swap=333', b'swap=334'),
                     BASE.replace(b'end=18920', b'end=19001'), BASE.replace(b'begin=900', b'begin=0')):
            row = window.analyze(data, [7])['gestures'][0]
            self.assertIsNone(row['first']['begin_to_end_us'])
            self.assertEqual(row['first']['down_to_latch_us'], 25667)
            self.assertNotEqual(row['first']['status'], 'ok')
        self.assertIsNone(window.analyze(BASE.replace(FIRST, b''), [7])['gestures'][0]['first'])
        for ids in ([], [7, 7], [8], [0], [7, 8]):
            with self.assertRaises(ValueError):
                window.analyze(BASE, ids)
        with self.assertRaises(ValueError):
            window.analyze(BASE + b'NX769J WD RESET\n', [7])


if __name__ == '__main__':
    unittest.main()
