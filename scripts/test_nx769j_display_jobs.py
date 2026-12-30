"""Check closed producer-job joins, incomplete telemetry and period groups."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_jobs as jobs
from test_nx769j_display_overlap import BOOT_LEASE, CLOCK, GM, PANEL, WINDOW


LINE = b'NX769J GJOB id=7 j=81 t=21200/21800/23900/24000 cp=888\n'
OVERFLOW = b'NX769J GJOB overflow id=7 n=3\n'
PREVIOUS = (7, 332, 220, 490, 500, 470, 80, 8000)
CURRENT = (7, 333, 21000, 24997, 25000, 24000, 81, 8888)
GCPU = (b'NX769J GCPU id=7 v=1 p=0 us=125 n=0/0/1/0/0/0 t=0/0/0 x=333/20489/2/0/0 drop=0\n'
        b'NX769J GCPU id=7 v=1 p=1 us=125 n=0/0/2/0/0/0 t=0/0/0 x=333/4012/2/0/0 drop=0\n')
ROLES = (b'NX769J GROLE id=7 v=1 p=0 us=125 n=1/0/0/0/0/0 t=20780/1200/1200 '
         b'x=333/20780/0/1200/1200 g=20489 drop=0\n'
         b'NX769J GROLE id=7 v=1 p=1 us=125 n=1/0/0/0/0/0 t=24501/2000/2000 '
         b'x=333/24501/0/2000/2000 g=20489 drop=0\n')
END = b'NX769J GEND id=7 v=1 us=125 swap=333 b=22401/22401 q=100/100 sw=2/1 wake=1/500\n'
DATA = BOOT_LEASE + PANEL + CLOCK + WINDOW + GM + GCPU + ROLES


def gpu_window(data, beats=3):
    diag = Counter()
    methods = jobs.window._method_group(jobs.window._methods(data, diag), 7, 100, 39000, 2000000, diag)
    samples = jobs.window._cpu_records(data, diag)
    runtime = {}
    for index, name in enumerate(('gap', 'in_swap')):
        row = samples[7, index]
        runtime[name] = dict(counts=dict(zip(jobs.window.CPU_RESULTS, row[1:7])),
                             samples=sum(row[1:7]), dropped_edges=row[-1], peak=dict(wall_us=row[11]))
    group = dict(id=7, down_us=100, up_us=39000, intervals=1, panel_beats=beats,
                 methods=methods, edge_runtime=runtime)
    return dict(sha256=sha256(data).hexdigest(), ids=[7], hz=120, gestures=[group],
                clocks=dict(panel_verified=True, cp_qualified=True))


def capture(run, data, enabled=True):
    cdc, logs = run/'handset-cdc', run/'logs'
    cdc.mkdir(exist_ok=True)
    logs.mkdir(exist_ok=True)
    (cdc/'cdc.raw').write_bytes(data)
    (cdc/'record.json').write_text(json.dumps(dict(reason='complete', returned='ok', bytes=len(data))))
    gpu = gpu_window(data)
    direct = dict(sha256=gpu['sha256'], bytes=len(data), receipt_checked=True, faults=[], incomplete=[])
    overlap = dict(sha256=gpu['sha256'], gestures=[dict(id=7)], long_prebegin=dict(intervals=[]))
    build = dict(metal_profile='mainline', target='arm64e-apple-ios27.0')
    if enabled:
        build['job_phases'] = True
    for name, obj in [('direct-audit', dict(files=dict(cdc=direct))), ('gpu-window', dict(candidate=gpu)),
                      ('overlap', overlap), ('gpu-build', build)]:
        (logs/(name+'.json')).write_text(json.dumps(obj))


class Jobs(unittest.TestCase):
    def test_echoes_and_corruption(self):
        prefix = b'[  0.103504]: '
        rows, overflow = jobs.records(prefix + LINE + LINE + OVERFLOW + prefix + OVERFLOW)
        self.assertEqual((len(rows), rows[81].release, overflow), (1, 23900, {7: 3}))
        for data in (LINE[:-1], LINE + LINE.replace(b'888', b'889'), LINE.replace(b'j=81', b'j=0'),
                     LINE.replace(b'id=7', b'id=4294967296'), LINE.replace(b'23900', b'24001'),
                     LINE.replace(b'888', b'192000001'), LINE.replace(b'888', b'0'),
                     LINE.replace(b'24000', b'18446744073709551616'),
                     OVERFLOW + OVERFLOW.replace(b'n=3', b'n=2'), OVERFLOW[:-1]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                jobs.records(data)

    def test_single_retirement_or_no_estimate(self):
        def match(line=LINE, previous=PREVIOUS, current=CURRENT, cp=True, start=125):
            return jobs.align(previous, current, jobs.records(line)[0], start, 101125, cp, True)
        row = match()
        self.assertEqual(row['one_job']['cp_us'], 46.25)
        self.assertEqual(row['submit'], dict(begin_to_submit_us=800, submit_to_observed_us=2200,
                                             submit_to_end_entry_us=3197))
        self.assertEqual(row['phases'], dict(begin_to_issue_us=200, issue_to_submit_us=600,
                         submit_to_release_entry_us=2100, release_entry_to_observed_us=100,
                         observed_to_end_entry_us=997, begin_to_end_entry_us=3997))
        for result, status in (
                (match(previous=None), 'missing_predecessor'),
                (match(previous=(7, 331, *PREVIOUS[2:])), 'missing_predecessor'),
                (match(previous=(*PREVIOUS[:4], 21001, *PREVIOUS[5:])), 'overlapping_or_invalid_swap'),
                (match(current=(*CURRENT[:6], 82, 8888)), 'no_single_retirement'),
                (match(current=(*CURRENT[:6], 80, 8000)), 'no_single_retirement'),
                (match(current=(*CURRENT[:5], 24998, 81, 8888)), 'no_single_retirement'),
                (match(LINE.replace(b'j=81', b'j=82')), 'missing_job'),
                (match(LINE.replace(b'888', b'889')), 'producer_mismatch'),
                (match(LINE.replace(b'24000', b'24001')), 'producer_mismatch'),
                (match(LINE.replace(b'id=7', b'id=8')), 'producer_mismatch'),
                (match(LINE.replace(b'21200', b'20999')), 'issue_before_begin'),
                (match(cp=False), 'unqualified_cp'), (match(start=21400), 'outside_method_window'),
                (match(b'NX769J GC perf n=81 jobs=1 gpu_us=46\n'), 'missing_job')):
            with self.subTest(status=status):
                self.assertEqual(result['status'], status)
                self.assertIsNone(result['phases'])
                self.assertIsNone(result['submit'])

    def test_periods_and_distinct_peaks(self):
        for beats, label, frame, when in ((1, 'one', 91, 18333), (2, 'two', 92, 26666), (3, 'long', 93, 35000)):
            # A job overlapping the prior confirmation is still valid when
            # its own Begin precedes issue and the earlier swap was queued.
            data = (DATA + LINE).replace(b'frame=93 us=35000', f'frame={frame} us={when}'.encode())
            if beats < 3:
                data = (data.replace(b'begin=21000 end=24997 q=25000 observed=24000',
                                     b'begin=3000 end=6897 q=6900 observed=6800')
                        .replace(b'enter=25100 fenced=25130 ready=27730 posted=27900',
                                 b'enter=6940 fenced=6970 ready=9570 posted=10100')
                        .replace(b'swap=25000', b'swap=6900')
                        .replace(b'21200/21800/23900/24000', b'3200/3800/6700/6800'))
            other = dict(id=7, swap=332, gap_floor_us=1000)
            result = jobs.measure(data, gpu_window(data, beats), [other], True)
            self.assertEqual(result['by_period'][label]['phases']['samples'], 1)
            self.assertIsNone(result['peaks'][0]['interval'])
            self.assertEqual(sum(v['intervals'] for v in result['by_period'].values()), 1)

    def test_closed_capture_and_old_build(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            capture(run, DATA, False)
            old = jobs.report(run)
            self.assertEqual(old['moving']['status'], {'disabled': 1})
            self.assertEqual(old['moving']['one_job']['samples'], 1)
            self.assertIsNone(old['moving']['phases'])
            capture(run, DATA + END + LINE)
            result = jobs.report(run)
            peak = result['peaks'][0]
            self.assertEqual(peak['interval']['phases']['observed_to_end_entry_us'], 997)
            self.assertEqual(result['moving']['submit']['submit_to_end_entry_us']['p50'], 3197)
            self.assertEqual(peak['end_scheduler']['last_unblock_to_end_floor_us'], 500)
            capture(run, DATA.replace(b'drop=0', b'drop=1') + LINE)
            result = jobs.report(run)
            self.assertEqual(result['peaks'], [None])
            self.assertEqual(result['moving']['phases']['samples'], 1)
            capture(run, DATA + OVERFLOW)
            result = jobs.report(run)
            self.assertEqual(result['gestures'][0]['overflow'], 3)
            self.assertIsNone(result['moving']['phases'])
            capture(run, DATA + LINE, False)
            with self.assertRaises(ValueError):
                jobs.report(run)
            capture(run, DATA + LINE)
            (run/'handset-cdc/record.json').write_text('{}')
            with self.assertRaises(ValueError):
                jobs.report(run)

    def test_stale_analysis_and_wrong_window(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            capture(run, DATA + LINE)
            saved = run/'logs/gpu-window.json'
            document = json.loads(saved.read_bytes())
            document['candidate']['gestures'][0]['methods']['duration_ms'] += 1
            saved.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError, 'method window'):
                jobs.report(run)
            capture(run, DATA + LINE)
            audit = run/'logs/direct-audit.json'
            audit.write_text(audit.read_text().replace(sha256(DATA + LINE).hexdigest(), 'stale'))
            with self.assertRaises(ValueError):
                jobs.report(run)


if __name__ == '__main__':
    unittest.main()
