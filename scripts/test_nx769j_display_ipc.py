"""Check role isolation and the closed DIRECT motion join for IPC timing."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_ipc as ipc
import nx769j_display_motion as motion
from test_nx769j_display_jobs import capture, jobs, DATA, LINE


TIMING = (b'NX769J CAX id=7 us=125 stop=100125 n=3/1 failed=0/0 valid=1\n'
          b'NX769J CAS id=7 i=0 t=9995/10000/10001 pair=0/0/0\n'
          b'NX769J CAS id=7 i=1 t=10031/10032/10033 pair=1/10/12\n'
          b'NX769J CAS id=7 i=2 t=16000/16010/16011 pair=0/0/0\n'
          b'NX769J CAR id=7 i=0 t=20800/21000\n')


class Messages(unittest.TestCase):
    def test_chained_255_byte_console_copies(self):
        stamp = b'[   30.000030]: '
        mask = b'0'*64
        group = b'NX769J CAH id=345 us=11 v=2 p=0 h=%d n=0 burst=0 t=0/0/0/0 a=%s b=%s o=%s'
        long = [group % (h, mask, mask, mask) for h in (0, 1)]
        long.append(b'NX769J CDM id=345 us=11 v=1 p=0 a=%s d=%s f=%s l=%s' % ((mask,)*4))
        bridge = stamp+b'NX769J CDT id=345 us=11\n'
        next_line = stamp+b'NX769J GM id=345 us=11\n'
        raw = b''.join(stamp+line+b'\n'+line[:255] for line in long)+next_line
        clean = b''.join(stamp+line+b'\n' for line in long)+next_line
        raw = raw.replace(stamp+long[-1], bridge+stamp+long[-1])
        clean = clean.replace(stamp+long[-1], bridge+stamp+long[-1])
        self.assertEqual(ipc.strip_short_echoes(raw), (clean, 3))
        row = long[0]
        for echo in (row[:254], row[:256], row[:254]+b'a', row[:255]+b'\n', row[:255]+b'garbage'):
            malformed = stamp+row+b'\n'+echo+next_line
            self.assertEqual(ipc.strip_short_echoes(malformed), (malformed, 0))
        for malformed in (row+b'\n'+row[:255]+next_line, stamp+row+b'\n'+row[:255],
                          stamp+row+b'\n'+row[:255]+next_line.replace(b'345', b'346'),
                          stamp+row[:-1]+b'\n'+row[:255]+next_line,
                          b'incomplete'+stamp+row+b'\n'+row[:255]+next_line):
            self.assertEqual(ipc.strip_short_echoes(malformed), (malformed, 0))

    def test_four_ms_masks(self):
        header = b'NX769J CAB id=7 us=125 v=2 stop=100125 ticks=1920000 w=76800 n=1/1 failed=0/0 valid=1\n'
        def group(rx, high):
            starts, ends, occupied = (2, 8, 14) if not high else (0, 0, 0)
            clocks = '1 burst=1 t=76800/230400/153600/153600' if not high else '0 burst=0 t=0/0/0/0'
            return (f'NX769J CAH id=7 us=125 v=2 p={rx} h={high} n={clocks} '
                    f'a={starts:064x} b={ends:064x} o={occupied:064x}\n').encode()
        groups = b''.join(group(d, k) for d in range(2) for k in range(2))
        raw = header + groups
        window = ipc.decode_bins(raw*2 + b'NX769J CAB id=6 us=1 v=2 reject=1\n', 7, 125, 100)
        self.assertIsNone(ipc.bin_overlap(window, 125, 16126))
        span = ipc.bin_overlap(window, 4124, 20126)
        self.assertEqual(span['full_bins'], 4)
        self.assertEqual(span['sends'], dict(touched=3, empty=1, high_touched=0, boundary_touched=0))
        self.assertEqual(ipc.bin_overlap(window, 4125, 16125)['full_bins'], 1)
        for bad in (groups, raw*3, raw[:-1], raw.replace(b'valid=1', b'valid=0'),
                    raw.replace(b'n=1/1', b'n=1/2'), raw.replace(b'1920000', b'1919000'),
                    raw.replace(b'230400', b'25000'), raw.replace(b'0e\n', b'0a\n'),
                    raw.replace(b'h=1', b'h=0'), raw.replace(b'0e\n', b'1e\n')):
            with self.assertRaises(ValueError):
                ipc.decode_bins(bad, 7, 125, 100)
        with self.assertRaisesRegex(ValueError, 'Mixed'):
            ipc.window_report(raw+TIMING, 7, {}, 100, 39000, [])

    def test_brackets_and_edges(self):
        data = ipc.decode(TIMING * 2, 7, 125, 100)
        self.assertIsNone(data['sends'][2]['same_sender'])
        self.assertEqual(data['sends'][1]['same_sender'],
                         dict(return_interval_floor_us=32, cpu_floor_us=[8, 12],
                              blocked_floor_us=[10, 14], runnable_non_cpu_floor_us=[6, 12]))
        self.assertEqual(ipc.between(data, 10000, 21000),
                         dict(sends=dict(inside=[1, 2], boundary=[0]),
                              receives=dict(inside=[], boundary=[0])))
        for span in [(125, 21000), (500, 100125), (21001, 21000)]:
            self.assertIsNone(ipc.between(data, *span))

    def test_invalid_or_partial(self):
        for old, new in [(b'failed=0/0', b'failed=1/0'), (b'n=3/1', b'n=129/1'),
                         (b'1/10/12', b'1/34/12'), (b'1/10/12', b'0/10/12'),
                         (b'i=2', b'i=5'), (b'10031', b'9999'), (b'9995', b'119'),
                         (b'21000', b'100126'), (b'100125', b'100124'), (b'valid=1', b'valid=0'),
                         (b'10033', b'18446744073709551616'), (b'us=125', b'us=126')]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                ipc.decode(TIMING.replace(old, new), 7, 125, 100)
        for raw in (TIMING + TIMING.replace(b'9995', b'9996'), TIMING[:-1], b'',
                    TIMING + b'NX769J CAX id=7 us=125 reject=1\n'):
            with self.assertRaises(ValueError):
                ipc.decode(raw, 7, 125, 100)

    def test_closed_motion(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            capture(run, DATA + LINE + TIMING)
            (run/'logs/jobs.json').write_text(json.dumps(jobs.report(run)))
            build = run/'logs/gpu-build.json'
            with self.assertRaisesRegex(ValueError, 'paired CA'):
                motion.report(run, ipc=True)
            build.write_text(json.dumps(dict(json.loads(build.read_bytes()), ca_messages=True, runnable=True)))
            result = motion.report(run, ipc=True)['gestures'][0]['ipc']
            self.assertEqual(result['unobserved_start_us'], 25)
            self.assertEqual(len(result['late_intervals']), 1)
            interval = result['late_intervals'][0]
            self.assertEqual((interval['swap'], interval['begin_us'], interval['periods']), (333, 21000, 3))
            self.assertEqual(interval['after_enqueue']['sends']['inside'], [0, 1, 2])
            self.assertEqual(interval['after_confirmation']['sends']['inside'], [1, 2])
            self.assertEqual(interval['after_confirmation']['receives']['boundary'], [0])
            self.assertNotIn('ipc', motion.report(run)['gestures'][0])


if __name__ == '__main__':
    unittest.main()
