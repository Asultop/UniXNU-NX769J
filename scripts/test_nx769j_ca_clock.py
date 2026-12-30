"""Exercise the timer overlay, callback lifetime and closed GPU timing join.

Set NX769J_XNU_WORK for the prepared 24A446 source and NX769J_CA_CLOCK_OBJECTS
for a staged resident build. These optional checks never rebuild XNU.
"""
from collections import Counter
import json
import os
from pathlib import Path
from random import Random
import runpy
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_ca_clock as clock
import nx769j_display_timer as timer
from test_nx769j_display_jobs import capture, DATA, LINE, jobs


BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))
ENV = dict(UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0',
           XNU_RESIDENT_IO='1', NX769J_METAL_PROFILE='mainline', NX769J_GPU_RUNNABLE='1',
           NX769J_CA_MESSAGES='1', NX769J_CA_CLOCK='1')
XNU = os.environ.get('NX769J_XNU_WORK')
OBJECTS = os.environ.get('NX769J_CA_CLOCK_OBJECTS')
CC = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc')


def fixture():
    records = ['NX769J CAB id=7 us=125 v=2 stop=100125 ticks=1920000 w=76800 n=1/1 failed=0/0 valid=1']
    for role in (0, 1):
        for high in (0, 1):
            n = 1-high
            records.append(f'NX769J CAH id=7 us=125 v=2 p={role} h={high} n={n} burst={n} '
                           f't={n*76800}/{n*230400}/{n*153600}/{n*153600} '
                           f'a={n*2:064x} b={n*8:064x} o={n*14:064x}')
    records.extend([
        'NX769J GREADY id=7 v=1 us=125 swap=333 b=19500/19500 q=80/80 sw=2/1 wake=1/90',
        'NX769J CDT id=7 us=125 v=1 ticks=1920000 start=5 n=1 swap=333 gap=7411/400800',
        'NX769J CDE id=7 us=125 v=1 p=0 n=0/1/0/0/0/0 timing=0/0/0/1/20000/120000 gap=1/1/1/1/1/280800/20000',
        'NX769J CDE id=7 us=125 v=1 p=1 n=0/0/0/0/0/0 timing=0/0/0/0/0/0 gap=0/0/0/0/0/0/0',
    ])
    for role in (0, 1):
        bits = f'{2*(1-role):064x}'
        records.append(f'NX769J CDM id=7 us=125 v=1 p={role} a={bits} d={bits} f={bits} l={bits}')
    return ('\n'.join(records)+'\n').encode()


def expected(rows, lo, hi, duration):
    """Independent reduction of arm, effective deadline, dispatch and status."""
    active = [v for v in rows if v[4] not in (4, 5)]
    fired = [v for v in active if v[4]]

    def due(v):
        return max(v[1], v[2])

    def lag(v):
        return max(0, v[3]-due(v))

    def within(t):
        return lo <= t < hi

    def mask(times):
        return sum(1 << i for i in {t//76800 for t in times if t < duration})

    inside = [v for v in fired if within(v[3])]
    last = max(inside, key=lambda v: v[3], default=None)
    peak = max(fired, key=lag, default=None)
    states = Counter(v[4] for v in rows)
    return dict(n=len(rows), pending=states[0], sent=states[1], busy=states[2], error=states[3],
                cancel=states[4], replaced=states[5], immediate=sum(due(v) == v[1] for v in rows),
                overdue=sum(not v[4] and due(v) < duration for v in active),
                early=sum(v[3] < due(v) for v in fired), delayed=sum(lag(v) >= 19200 for v in fired),
                peak=lag(peak) if peak else 0, at=peak[3] if peak and lag(peak) else 0,
                masks=dict(armed=mask(v[1] for v in rows), due=mask(due(v) for v in active),
                           fired=mask(v[3] for v in fired),
                           delayed=mask(v[3] for v in fired if lag(v) >= 19200)),
                gap=dict(arm=sum(within(v[1]) for v in rows), due=sum(within(due(v)) for v in active),
                         fire=len(inside), sent=sum(v[4] == 1 for v in inside),
                         delayed=sum(lag(v) >= 19200 for v in inside),
                         last_age=hi-last[3] if last else 0, last_lag=lag(last) if last else 0))


def trials():
    random = Random(376377)
    for seq in range(88):
        duration = random.randint(9200000, 19660800)
        hi, gap, swap = 7088160, 677549, 1007
        rows = []
        if seq == 0:
            duration = 12454982
            for role in (0, 1):
                for i in range(80):
                    arm = 6+i*153600
                    rows.append((role, arm, arm+50000, arm+50080, 1))
            for i, t in enumerate((hi-gap-1, hi-gap, hi-1, hi, hi+1, 76800*64, 76800*128, 76800*160)):
                rows.append((i % 2, t-30000, t-19200, t, 1))
            rows.extend([(1, 5, 10, 15, 4), (1, 15, 15, 19, 5), (0, 21, 0, 21, 1),
                         (0, 21, 50000000, 0, 0)])
        elif seq >= 2:
            if seq % 9 == 0:
                swap = hi = gap = 0
            for _ in range(512 if seq == 2 else random.randrange(2, 512)):
                arm = random.randint(5, duration-1)
                state = random.randint(0, 5)
                due = random.randint(max(0, arm-30000), arm+8000000)
                done = random.randint(arm, duration-1) if state else 0
                rows.append((random.randrange(2), arm, due, done, state))
        yield (376008+seq, 769200000+seq*24000000, duration, swap, hi, gap, len(rows)), rows


class TimerJoin(unittest.TestCase):
    def test_selected_window_echoes_and_corruption(self):
        data = fixture()
        other = b'NX769J CDT id=8 us=1 v=1 reject=1\n'
        echoed = b''.join(b'[ 0.000125]: '+line+b'\r\n' for line in data.splitlines())
        result = timer.decode(data+echoed+other, 7, 125, ticks=1920000, swap=333, begin=21000, gap=20489)
        self.assertEqual(result['roles'][0]['gap']['last_lag'], 20000)
        self.assertEqual((result['full'].bit_count(), result['boundary'].bit_count()), (4, 2))
        for old, new in ((b'v=1 ticks=', b'v=2 ticks='), (b'gap=7411/', b'gap=400800/'),
                         (b'start=5 ', b'start=7412 '), (b'n=1 swap=', b'n=513 swap='),
                         (b'CDE id=7', b'CDE id=8'), (b'us=125 v=1 p=1', b'us=126 v=1 p=1'),
                         (b'20000/120000', b'19999/120000'), (b'280800/20000', b'280800/20001'),
                         (b'1/1/1/1/1/', b'1/1/1/1/0/'), (b'0/1/0/0/0/0', b'0/0/0/0/0/0'),
                         (b' f='+b'0'*63+b'2', b' f='+b'0'*64), (b'v=1 p=0 a=', b'v=1 p=0 a=f')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                timer.decode(data.replace(old, new, 1), 7, 125)
        for bad in (data*3, data[:-1], data+other.replace(b'id=8', b'id=7'),
                    data+data.replace(b'swap=333', b'swap=334'), data.replace(b'CDT', b'XXX')):
            with self.assertRaises(ValueError):
                timer.decode(bad, 7, 125)
        for key, value in dict(swap=334, ticks=1920001, gap=20490, begin=21002).items():
            with self.subTest(field=key), self.assertRaises(ValueError):
                timer.decode(data, 7, 125, **{key: value})

    def test_closed_capture(self):
        for enabled in (False, True):
            with self.subTest(job_phases=enabled), TemporaryDirectory() as tmp:
                run = Path(tmp)
                capture(run, DATA+fixture()+(LINE if enabled else b''), enabled)
                saved = jobs.report(run)
                path = run/'logs/jobs.json'
                path.write_text(json.dumps(saved))
                build = run/'logs/gpu-build.json'
                flags = dict(json.loads(build.read_bytes()), ca_messages=True, runnable=True,
                             ca_format=2, ca_clock=True)
                for key in ('ca_clock', 'ca_format', 'runnable', 'ca_messages'):
                    build.write_text(json.dumps({k: v for k, v in flags.items() if k != key}))
                    with self.assertRaises(ValueError):
                        timer.report(run)
                build.write_text(json.dumps(flags))
                result = timer.report(run)['windows'][0]
                self.assertEqual((result['begin_us'], result['swap'], result['moving_peak']), (21000, 333, True))
                self.assertEqual(result['overlap'][0], dict(full_bins=4, ipc_bins=3, fired_bins=1,
                                                            both_bins=1, delayed_bins=1))
                self.assertEqual(result['overlap'][1]['both_bins'], 0)
                gm = json.loads((run/'logs/gpu-window.json').read_text())['candidate']['gestures'][0]['methods']
                cab = timer.messages.decode_bins(fixture(), 7, 125, 100)
                for old, new in ((b'GREADY', b'DISABLED'), (b'b=19500', b'b=19501'),
                                 (b'gap=7411/', b'gap=7000/'), (b'drop=0', b'drop=1'),
                                 (b'swap=333 gap=', b'swap=334 gap=')):
                    with self.subTest(old=old), self.assertRaises(ValueError):
                        timer.window_report((DATA+fixture()).replace(old, new), 7, gm, cab, saved['peaks'][0])
                with self.assertRaises(ValueError):
                    timer.window_report(DATA+fixture(), 7, gm, dict(cab, ticks=1920001), saved['peaks'][0])
                saved['peaks'][0]['gap_floor_us'] += 1
                path.write_text(json.dumps(saved))
                with self.assertRaises(ValueError):
                    timer.report(run)

    def test_absent_scheduling_bound_has_no_gap(self):
        raw = fixture().replace(b'GREADY', b'DISABLED').replace(b'swap=333 gap=7411/400800', b'swap=0 gap=0/0')
        raw = raw.replace(b'gap=1/1/1/1/1/280800/20000', b'gap=0/0/0/0/0/0/0')
        cab = timer.messages.decode_bins(raw, 7, 125, 100)
        gm = dict(start_us=125, duration_ms=100, dropped=0)
        peak = dict(id=7, swap=333, gap_floor_us=20489, interval=None)
        result = timer.window_report(DATA+raw, 7, gm, cab, peak)
        self.assertIsNone(result['overlap'])
        self.assertIsNone(result['begin_us'])
        self.assertEqual(result['n'], 1)


class TimerBuild(unittest.TestCase):
    def test_selection_and_pins(self):
        self.assertFalse(clock.enabled({}))
        self.assertFalse(clock.enabled(dict(ENV, NX769J_CA_CLOCK='0')))
        self.assertTrue(clock.enabled(ENV))
        self.assertEqual(clock.inputs()['version'], 1)
        self.assertEqual(BUILD['CA']['inputs']()['version'], 2)
        for key in ENV:
            with self.subTest(key=key), self.assertRaises(ValueError):
                clock.enabled(dict(ENV, **{key: '2'}))
        with patch.object(clock, 'PATCH_SHA', '0'*64), self.assertRaises(ValueError):
            clock.inputs()
        with patch.object(clock, 'INPUTS', {'Nx769jCaClock.inc': '0'*64}), self.assertRaises(ValueError):
            clock.inputs()
        for value in (dict(ca_clock=clock.inputs()), dict(ca_messages=dict(version=1), ca_clock=clock.inputs()),
                      dict(ca_messages=BUILD['CA']['inputs'](), ca_clock={})):
            with self.assertRaises(ValueError):
                BUILD['verify_ca_clock'](Path('.'), Path('.'), value)

    def test_exact_slot_and_disabled_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root/'private'
            out.mkdir()
            stock = ['first.o', str(root/'osfmk/DEVELOPMENT/mk_timer.o'), 'last.o']
            private = [stock[0], str(out/'mk_timer.o'), stock[-1]]
            verify = BUILD['verify_clock_slot']
            verify(root, out, stock, stock, False)
            verify(root, out, stock, private, True)
            verify(root, out, ['old.o'], ['old.o'], False)
            for selected, entries in ((True, stock), (False, private), (True, private[1:]),
                                      (True, private+private), (False, stock[:1]), (True, ['other/mk_timer.o'])):
                with self.subTest(entries=entries), self.assertRaises(ValueError):
                    verify(root, out, stock, entries, selected)
            (out/'mk_timer.c').touch()
            with self.assertRaises(ValueError):
                verify(root, out, stock, stock, False)

    @unittest.skipUnless(XNU, 'set NX769J_XNU_WORK to the prepared 24A446 source')
    def test_overlay_and_recipe(self):
        xnu = Path(XNU).resolve()
        original = xnu/'osfmk/kern/mk_timer.c'
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            src = clock.stage(original, out)
            obj = out/'mk_timer.o'
            with self.assertRaises(FileExistsError):
                clock.stage(original, out)
            source = src.read_text()
            self.assertEqual(source.count('nxcd_disarm(&timer->nx_clock_tag, NXCD_CANCEL)'), 2)
            self.assertEqual(source.count('nxcd_disarm(&timer->nx_clock_tag, NXCD_REPLACED)'), 1)
            self.assertIn('sizeof(struct mk_timer) == 168', source)
            self.assertIn('Z_ZERO | Z_WAITOK | Z_NOFAIL', source)
            self.assertLess(source.index('nxcd_transition(nx_tag, NXCD_DISPATCHING'),
                            source.index('uint64_t nx_at = nx_tag'))
            stock = xnu.parents[1]/BUILD['OBJECT_ROOT']/'osfmk/DEVELOPMENT/mk_timer.o.json'
            if stock.is_file():
                rec = json.loads(stock.read_text().strip().rstrip(','))
            else:
                args = ['cc', '-xc', str(original), '-o', 'mk_timer.o', '--target=arm64e-apple-ios27.0',
                        '-D', 'NX769J_RESIDENT_IO=1', '-include', 'meta_features.h']
                rec = dict(file=str(original), output='mk_timer.o', arguments=args)
            with patch.dict(os.environ, ENV):
                command = BUILD['compile_command'](rec, src, obj)
                self.assertEqual(command[2:5], [str(src), '-o', str(obj)])
                self.assertIn('-DNX769J_CA_CLOCK=1', command)
                self.assertEqual([x for x in command if x.startswith('-W')],
                                 [x for x in rec['arguments'] if x.startswith('-W')])
                for extra in (['-DNX769J_CA_CLOCK=0'], ['-D', 'NXCD_HOST=1'], ['-iquote', str(out)],
                              ['-include', 'wrong.h'], ['--target=arm64-apple-ios17.0']):
                    with self.subTest(extra=extra), self.assertRaises(ValueError):
                        BUILD['compile_command'](dict(rec, arguments=rec['arguments']+extra), src, obj)
                with patch.dict(os.environ, NX769J_CA_CLOCK='0'), self.assertRaises(ValueError):
                    BUILD['compile_command'](rec, src, obj)
                (out/'Nx769jCaClock.inc').write_bytes((clock.HEADERS/'Nx769jCaClock.inc').read_bytes())
                with self.assertRaisesRegex(ValueError, 'shadowed'):
                    BUILD['compile_command'](rec, src, obj)

    @unittest.skipUnless(OBJECTS, 'set NX769J_CA_CLOCK_OBJECTS for a staged 24A446 build')
    def test_actual_object(self):
        out = Path(OBJECTS).resolve()
        info = json.loads((out/'resident-objects.json').read_bytes())
        tree = Path(info['tree'])
        BUILD['verify_ca_clock'](tree, out, info)
        self.assertEqual(BUILD['verify'](tree, out), out/'link.filelist')
        stock = tree/BUILD['OBJECT_ROOT']/'osfmk/DEVELOPMENT/mk_timer.o'
        with self.assertRaises(ValueError):
            clock.audit(stock, stock)

    @unittest.skipUnless(CC, 'requires a host C compiler and pthreads')
    def test_dispatch_boundaries_and_concurrency(self):
        with TemporaryDirectory() as tmp:
            exe = Path(tmp)/'clock'
            src = clock.HEADERS/'tests/CaClock.c'
            subprocess.run([CC, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                            *shlex.split(os.environ.get('CFLAGS', '')), '-UNDEBUG', '-I', clock.HEADERS,
                            src, '-o', exe], check=True, timeout=30)
            data = subprocess.check_output([exe], timeout=15)
            self.assertEqual(data.count(b'reject=1'), 8)
            self.assertEqual(data.count(b' n=512 swap=15 '), 24)
            cases = list(trials())
            wire = ''.join(' '.join(map(str, item))+'\n' for header, rows in cases for item in [header, *rows])
            output = subprocess.check_output([exe, 'replay'], input=wire.encode(), timeout=15)
            lines = output.splitlines(keepends=True)
            self.assertEqual(len(lines), len(cases)*5)
            for i, ((ident, start, ticks, swap, hi, gap, n), rows) in enumerate(cases):
                batch = b''.join(lines[5*i:5*i+5])
                args = dict(begin=(start+hi)*5//96, gap=gap*5//96) if swap else {}
                got = timer.decode(batch*2, ident, start*5//96, ticks=ticks, swap=swap, **args)
                self.assertEqual(got['n'], n)
                for role in (0, 1):
                    values = [r for r in rows if r[0] == role]
                    self.assertEqual(got['roles'][role], expected(values, hi-gap, hi, ticks))


if __name__ == '__main__':
    unittest.main()
