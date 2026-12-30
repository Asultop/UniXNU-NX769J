"""Check workload thresholds, time windows and closed producer evidence."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_motion as motion
from test_nx769j_display_jobs import DATA, LINE, capture, jobs


def sample(swap, ticks, at=0, periods=1):
    return dict(swap=swap, cp_ticks=ticks, cp_us=round(ticks*5/96, 3) if ticks else None,
                down_to_begin_us=at, periods=periods, enqueue_to_begin_us=10000,
                confirmation_to_begin_us=-500, begin_to_end_us=4000, enqueue_interval_us=14000)


def fixture(run, enabled=True, report_name='jobs.json', missing=False):
    data = DATA.replace(b'cp=8888', b'cp=56000')
    if enabled and not missing:
        data += LINE.replace(b'cp=888', b'cp=48000')
    capture(run, data, enabled)
    dest = run/'logs'/report_name
    dest.write_text(json.dumps(jobs.report(run)))
    return dest


class Motion(unittest.TestCase):
    def test_whole_contact_preserves_the_wait_at_both_edges(self):
        latch = motion.fps.Latch
        rows = [latch(10, 90, 800, 10, 20, 0, 490),
                latch(11, 91, 21000, 10, 20, 0, 20000),
                latch(12, 92, 29000, 10, 20, 0, 28000)]
        clients = {(7, q): (7, i, q-2, q-1, q) for i, q in enumerate((20000, 28000))}
        details = {r.n: (r.swap, r.swap+10, r.swap+30, r.swap+40) for r in rows}

        def window(group):
            return motion.contact_window(7, 500, 40500, group, details, clients)

        self.assertEqual(window(rows), dict(duration_us=40000, new_enqueues_confirmed=2,
                                            confirmed_per_s=50.0, first_us=20500,
                                            tail_us=11500, longest_gap_us=20500))
        for group in ([], rows[:1]):
            self.assertEqual(window(group)['longest_gap_us'], 40000)
            self.assertIsNone(window(group)['first_us'])
        for group in (rows + rows[-1:], rows[::2], [rows[1]._replace(swap=15000)],
                      [rows[2]._replace(us=40501)], [rows[2]._replace(copy=1)]):
            with self.assertRaises(ValueError):
                window(group)

    def test_exact_thresholds_and_disagreement(self):
        rows = [sample(0, 48000, -1)]
        for i, ticks in enumerate((19200, 28800, 38400, 48000)):
            rows.extend([sample(2*i+1, ticks-1), sample(2*i+2, ticks)])
        work = motion.first_work(rows)
        self.assertFalse(work['same_swap'])
        self.assertEqual({k: r['swap'] for k, r in work['thresholds_us'].items()},
                         {'1000': 2, '1500': 4, '2000': 6, '2500': 8})
        self.assertTrue(motion.first_work([sample(0, 48000)])['same_swap'])

    def test_unknown_prefix_and_no_hit(self):
        full = sample(3, 80000)
        uncertain = motion.first_work([sample(1, 19200), sample(2, None), full])
        self.assertIsNone(uncertain['same_swap'])
        self.assertEqual(uncertain['thresholds_us']['1000']['swap'], 1)
        self.assertEqual(uncertain['thresholds_us']['1500'], dict(status='incomplete', swap=None))
        for samples in ([], [sample(1, 19199)]):
            result = motion.first_work(samples)
            self.assertIsNone(result['same_swap'])
            self.assertEqual(result['thresholds_us']['1000']['status'], 'not_reached')
        self.assertTrue(motion.first_work([full, sample(4, None)])['same_swap'])

    def test_windows_partition_periods_at_begin(self):
        offsets = (-1, 0, 174999, 175000, 324999, 325000, 374999, 375000)
        rows = [sample(i, 48000, at, 1+i%4) for i, at in enumerate(offsets)]
        groups = motion.windows(rows)
        self.assertEqual({k: v['intervals'] for k, v in groups.items()},
                         dict(before_down=1, start=2, middle=2, late=2, tail=1))
        self.assertEqual(groups['start']['panel_periods'], 5)
        self.assertEqual(groups['middle']['long_lost_periods'], 3)
        self.assertEqual(groups['late']['double'], 1)
        self.assertEqual(groups['tail']['long_prebegin_over_period'], 1)
        all_rows = motion.summarize(rows)
        for field in ('intervals', 'panel_periods', 'lost_periods', 'long_lost_periods',
                      'single', 'double', 'long_intervals', 'enqueue_over_period'):
            self.assertEqual(sum(v[field] for v in groups.values()), all_rows[field])
        self.assertEqual(all_rows['lost_periods'], all_rows['double'] + all_rows['long_lost_periods'])
        self.assertEqual(all_rows['confirmed_fps'], 48)
        self.assertEqual(motion.median([43, 19, 31, 12]), 19)
        self.assertIsNone(motion.summarize([])['confirmed_fps'])

    def test_saved_jobs_and_legacy_cp_delta(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            for enabled in (False, True):
                dest = fixture(run, enabled, 'jobs.json' if enabled else 'external.json')
                with (patch.object(motion, 'closed_raw', wraps=motion.closed_raw) as closed,
                      patch.object(motion.fps, '_records', wraps=motion.fps._records) as records):
                    result = motion.report(run, None if enabled else dest)
                    closed.assert_called_once()
                    records.assert_called_once()
                self.assertEqual(result['same_swap_count'], 1)
                self.assertEqual(result['first_enqueue_latch_p50_us'], 9900)
                self.assertEqual(result['reference'], dict(cp_threshold_us=2000, samples=1,
                                 long_intervals=1, lost_periods=2, down_to_begin_p50_us=20900,
                                 down_to_latch_p50_us=34900))
                self.assertEqual(result['windows']['start']['p50_us']['cp_us'], 2500)
                self.assertEqual(result['windows']['start']['long_prebegin_over_period'], 1)
                self.assertEqual(result['gestures'][0]['thresholds_us']['2500']['swap'], 333)

    def test_missing_enabled_phase_keeps_the_panel_interval(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            fixture(run, missing=True)
            result = motion.report(run)
            self.assertEqual(result['moving']['panel_periods'], 3)
            self.assertEqual(result['moving']['one_job_samples'], 0)
            self.assertEqual(result['reference']['samples'], 0)
            self.assertIsNone(result['reference']['down_to_begin_p50_us'])
            self.assertIsNone(result['gestures'][0]['same_swap'])

    def test_reject_stale_or_mutated_evidence(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            dest = fixture(run)
            for name, path, value in (
                    ('jobs', ('sha256',), 'stale'), ('jobs', ('run',), 'other'),
                    ('jobs', ('intervals', 0, 'one_job', 'cp_ticks'), 47999),
                    ('jobs', ('intervals', 0, 'latch_n'), 88),
                    ('jobs', ('moving', 'panel_periods'), 4),
                    ('jobs', ('gestures', 0, 'id'), 8), ('jobs', ('intervals',), []),
                    ('gpu-window', ('candidate', 'clocks', 'cp_qualified'), False),
                    ('gpu-window', ('candidate', 'gestures', 0, 'down_us'), 201),
                    ('gpu-window', ('candidate', 'ids'), [8]),
                    ('gpu-build', ('job_phases',), False),
                    ('direct-audit', ('files', 'cdc', 'faults'), ['bad'])):
                file = dest.with_name(name+'.json')
                original = file.read_bytes()
                document = obj = json.loads(original)
                for k in path[:-1]:
                    obj = obj[k]
                obj[path[-1]] = value
                file.write_text(json.dumps(document))
                with self.subTest(name=name, path=path), self.assertRaises(ValueError):
                    motion.report(run)
                file.write_bytes(original)
            (run/'handset-cdc/record.json').write_text('{}')
            with self.assertRaises(ValueError):
                motion.report(run)


if __name__ == '__main__':
    unittest.main()
