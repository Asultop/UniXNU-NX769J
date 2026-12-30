"""Closed-run fixtures for swap source depth and first timing attribution."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_depth import BOOT_LEASE, ca_readback, from_run, measure
from nx769j_display_pacing import BEGIN, analyze


CONTACT = (b'NX769J TL p id=7 phase=1 x=50 y=5 us=1000\n'
           b'NX769J TL p id=7 phase=2 x=40 y=5 us=5000\n'
           b'NX769J TL p id=7 phase=3 x=40 y=5 us=90000\n')
OWNER = b'NX769J GC compositor pid=61\n'
NOTE = b'NX769J CA v=1 pid=61 trigger=1 startup=6 lookup=0 index=200 effective=on\n'
PANEL = (b'NX769J PANEL paired target=120 result=ok packets=38 '
         b'first=30/251000 final=31/251000 published=120 trig=0\n')


def post(i, src=None, *, swap=None, begin=None, ident=7):
    q = 1500 + i*10000
    b = q - 900 if begin is None else begin
    s = i + 100 if swap is None else swap
    tail = '' if src is None else f' src={src}'
    return (f'NX769J TL b id={ident} swap={s} begin={b} end={q-5} q={q} '
            f'observed=0 jobs=0 cp=0{tail}\n').encode()


def latch(i):
    return (f'NX769J TL l n={i+20} frame={50+i} us={i*10000+3900} '
            f'fence=100 gpu=2200 copy=0 swap={i*10000+1500}\n').encode()


def source(*ids):
    rows = b''.join(post(i, src) for i, src in enumerate(ids))
    return measure(CONTACT + rows, [7])['gestures'][0]['source']


class DisplayDepth(unittest.TestCase):
    def test_old_and_new_capture_groups_and_pacing(self):
        old, new = post(0), post(0, 3)
        self.assertEqual(BEGIN.groups, 8)
        self.assertEqual(BEGIN.match(old).groups(), BEGIN.match(new).groups())
        raw = CONTACT + old + latch(0) + post(1) + latch(1)
        self.assertEqual(analyze(raw), analyze(raw.replace(old, new)))
        self.assertIsNone(source(None, None, None, None)['at_least_three'])

    def test_four_swap_window_returns_to_ping_pong(self):
        s = source(11, 12, 13, 11, 12, 11, 12)
        self.assertEqual(s['windows_by_distinct'], {'1': 0, '2': 1, '3': 3, '4': 0})
        self.assertEqual(s['at_least_three'], 3)
        self.assertEqual(s['last_four_distinct'], 2)
        self.assertEqual(source(11, 12, 13, 14)['last_four_distinct'], 4)
        self.assertEqual(source(11, 11, 11, 11)['last_four_distinct'], 1)
        self.assertIsNone(source(11, 12, 13)['last_four_distinct'])

    def test_missing_source_and_swap_gap_reset(self):
        for src in (None, 0):
            self.assertEqual(source(1, 2, 3, src, 1, 2, 3)['windows'], 0)
        raw = CONTACT + post(0, 1) + post(1, 2) + post(2, 3) + post(3, 1, swap=104)
        s = measure(raw, [7])['gestures'][0]['source']
        self.assertEqual((s['windows'], s['swap_gaps']), (0, 1))
        wraps = b''.join(post(i, i+1, swap=n) for i, n in enumerate((4294967294, 4294967295, 0, 1)))
        self.assertEqual(measure(CONTACT + wraps, [7])['gestures'][0]['source']['windows'], 1)

    def test_timing_with_a_swap_already_in_progress(self):
        rows = post(0, 11) + latch(0) + post(1, 12) + latch(1)
        r = measure(CONTACT + rows + rows, [7])['gestures'][0]
        self.assertEqual(r['source']['posts'], 2)
        self.assertEqual(r['first_enqueue']['down_to_begin_us'], -400)
        self.assertEqual(r['first_enqueue']['moves_before_begin'], 0)
        self.assertEqual(r['first_enqueue']['down_to_latch_us'], 2900)
        new = r['first_new_begin']
        self.assertEqual(new['swap'], 101)
        self.assertEqual(new['down_to_begin_us'], 9600)
        self.assertEqual(new['moves_before_begin'], 1)
        self.assertEqual(new['begin_to_end_us'], 895)
        self.assertEqual(new['end_to_enqueue_us'], 5)
        self.assertEqual(new['down_to_enqueue_us'], 10500)
        self.assertEqual(new['enqueue_to_latch_us'], 2400)
        self.assertEqual(new['down_to_latch_us'], 12900)

    def test_no_substitution_after_an_unknown_event(self):
        for data in (post(0, begin=0)+post(1), post(0)+post(1, swap=108)):
            self.assertIsNone(measure(CONTACT + data, [7])['gestures'][0]['first_new_begin'])
        g = measure(CONTACT + post(0) + post(1) + latch(1), [7])['gestures'][0]
        self.assertIsNone(g['first_enqueue']['down_to_latch_us'])

    def test_damaged_evidence(self):
        for data in (post(0, 1) + post(0, 2), post(1) + post(0), post(0, 'bad'),
                     post(0, 1 << 32), post(0, 1, begin=1500), post(0, 3, ident=8),
                     post(0) + latch(1), post(0) + latch(0).replace(b'copy=0', b'copy=1')):
            with self.subTest(data=data), self.assertRaises(ValueError):
                measure(CONTACT + data, [7])
        for ids in ([], [7, 7], [True], [8]):
            with self.assertRaises(ValueError):
                measure(CONTACT + post(0), ids)

    def test_ca_is_a_readback_not_a_depth(self):
        self.assertIsNone(ca_readback(OWNER)['effective'])
        self.assertTrue(ca_readback(OWNER + NOTE + NOTE)['effective'])
        self.assertFalse(ca_readback(OWNER + NOTE.replace(b'=on', b'=off'))['effective'])
        no_getter = NOTE.replace(b'lookup=0', b'lookup=3').replace(b'=on', b'=unknown')
        self.assertIsNone(ca_readback(OWNER + no_getter)['effective'])
        missing = no_getter.replace(b'lookup=3 index=200', b'lookup=2 index=4294967295')
        self.assertIsNone(ca_readback(OWNER + missing)['effective'])
        for bad in (NOTE.replace(b'pid=61', b'pid=60'), NOTE.replace(b'index=200', b'index=1'),
                    NOTE.replace(b'=on', b'=unknown'), NOTE + no_getter, NOTE[:-4]):
            with self.assertRaises(ValueError):
                ca_readback(OWNER + bad)

    def test_closed_run_keeps_dpu_ca_and_sources_separate(self):
        raw = BOOT_LEASE + PANEL + OWNER + NOTE + CONTACT
        raw += b''.join(post(i, 1+i%2) for i in range(4))
        raw += b'NX769J DIRECT resident=1 panel_hz=120 mask=3\n'
        for i in range(3):
            raw += (f'NX769J DIRECT confirmed={1+i} slot={i} frame={9+i} us={15000+i*8333} '
                    f'post_us={10000+i*8333} panel_hz=120 intervals={i} fps_milli=0\n').encode()
        with TemporaryDirectory() as td:
            root = Path(td)
            cdc, logs = root/'handset-cdc', root/'logs'
            cdc.mkdir()
            logs.mkdir()
            (cdc/'cdc.raw').write_bytes(raw)
            record = cdc/'record.json'
            record.write_text(json.dumps(dict(reason='complete', returned='ok', bytes=len(raw))))
            saved = logs/'gpu-window.json'
            saved.write_text(json.dumps(dict(candidate=dict(sha256=sha256(raw).hexdigest(), hz=120, ids=[7]))))
            r = from_run(root)
            self.assertTrue(r['ca_option']['effective'])
            self.assertTrue(r['dpu']['three_pages_observed'])
            self.assertEqual(r['source'], dict(posts=4, with_source=4, windows=1, at_least_three=0))
            self.assertEqual(r['gestures'][0]['source']['at_least_three'], 0)
            self.assertIsNone(r['early_retirement_qualified'])
            saved.write_text(json.dumps(dict(sha256='wrong', hz=120, ids=[7])))
            with self.assertRaises(ValueError):
                from_run(root)
            record.write_text('{}')
            with self.assertRaises(ValueError):
                from_run(root, [7])


if __name__ == '__main__':
    unittest.main()
