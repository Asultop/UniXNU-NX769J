"""Offline fixtures for 24A446 Resident scanout. No device or saved tree needed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_direct_audit import BOOT_LEASE, analyze


def log(body):
    return ('NX769J ' + body + '\r\n').encode()


def flip(n, slot, us=None):
    return log(f'DIRECT confirmed={n} slot={slot} frame={n+100} us={us or n*10000} '
               'post_us=100 panel_hz=120 intervals=0 fps_milli=0')


def proof(seq, slot, digest='badcafe'):
    pixel = log(f'PIXEL seq={seq} slot={slot} samples=2790 bad=0 x=4294967295 y=4294967295 '
                f'src=123 dst={digest} expect={digest}')
    before = log(f'SCAN seq={seq} slot={slot} latched=0 hash={digest} equal=1')
    return pixel + before + before.replace(b'latched=0', b'latched=1')


def timing(n):
    us = n * 10000
    return (log(f'TL l n={n} frame={n+100} us={us} fence=50 gpu=200 copy=0 swap={us-400}') +
            log(f'TL d n={n} enter={us-350} fenced={us-300} ready={us-100} posted={us-80}'))


BOOT = BOOT_LEASE + log('EFI PERF start_us=15 total_us=7') + log('EFI ENTRY entry_ticks=513')
START = log('DIRECT resident=1 panel_hz=120 mask=3')
QUEUE = log('QUEUE swaps=8 retired=7 full=0 timeouts=0 wakes=17 missed=0')
COST = log('COST seq=8 us=31234 q=3 cold=0 compile=0 lock=0 drain=0 scheduled=0 shadow=0 writer=5 timeout=0')
POSTS = log('DIRECT posts=3 confirmed=3 pending=0')
PAUSE = log('DIRECT paused front=2 pending=-1 lease=-1')
RESTORE = log('DIRECT restored frame=105 off=0')
RESUME = log('DIRECT resumed slot=0')
FLIPS = flip(1, 0) + flip(2, 1) + flip(3, 2)
BASE = START + FLIPS + proof(7, 0) + proof(8, 1) + proof(9, 2) + timing(3) + QUEUE + COST + POSTS


class DirectAudit(unittest.TestCase):
    def test_boot_replay_keeps_each_capture_separate(self):
        shutdown = BOOT + proof(11, 2) + QUEUE + log('DIRECT posts=12 confirmed=12 pending=0')
        r = analyze(BOOT + BASE, shutdown)
        self.assertEqual(r['summary']['status'], 'consistent_samples')
        self.assertEqual(r['summary']['matched'], 4)
        self.assertEqual(r['summary']['observed_confirmed_high'], 12)
        a = r['files']['cdc']['segments'][0]
        self.assertTrue(a['direct']['three_pages_observed'])
        self.assertTrue(a['scan_rotation']['three_pages_observed'])
        self.assertEqual(a['queue']['max_outstanding_sample'], 1)
        self.assertFalse(a['pixels']['independent_flush_write_observed'])
        self.assertEqual(a['timeline']['paired_ranges'], [[3, 3]])
        self.assertFalse(r['files']['shutdown']['segments'][0]['direct']['three_pages_observed'])
        for bad in [shutdown.replace(b'513', b'514'), BOOT + shutdown, BOOT + BASE]:
            with self.assertRaises(ValueError):
                analyze(BOOT + BASE, bad)

    def test_echo_and_observer_do_not_create_samples(self):
        echoed = b''.join(b'[    1.234500]: ' + row + row for row in BASE.splitlines(True))
        i = echoed.index(b'hash=') + 7
        r = analyze(echoed[:i] + b'\r\nNX769J WD ACK 12345678\r\n' + echoed[i:])
        self.assertEqual(r['summary']['matched'], 3)
        self.assertEqual(r['summary']['confirmed_slot_rows'], 3)
        self.assertEqual(r['summary']['timeline_pairs'], 1)
        self.assertEqual(r['summary']['status'], 'consistent_samples')
        for loss in (b'\r\nNX769J EARLY dropped=0x10\r\n', b'NX769J WD RESET stale'):
            with self.assertRaises(ValueError):
                analyze(BASE + loss)

    def test_ready_inside_exact_echo(self):
        row = log('PRESENT offers=3 completions=3 copies=3 panel_hz=120')
        stamp = b'[   12.345678]: '
        ready = b'\r\nNX769J EDL READY 0123456789abcdef\r\n'
        for ending in (b'\n', b'\r\n'):
            line = row.rstrip() + ending
            for cut in (line.index(b's=3 panel'), line.index(b'20')):
                part = analyze(BASE + stamp + line + line[:cut] + ready + line[cut:])['files']['cdc']
                self.assertEqual(part['diagnostics']['edl_ready_echoes'], 1)
                self.assertEqual(part['diagnostics']['echoes'], 1)
                self.assertEqual(part['segments'][0]['present']['samples'], 1)
                self.assertEqual(part['incomplete'], [])
        cut = row.index(b's=3 panel')
        left, right = row[:cut], row[cut:]
        for prior, body in (
                (b'', left + ready + right),
                (row, left + ready + right),
                (stamp + row + b'other\n', left + ready + right),
                (stamp + row, stamp + left + ready + right),
                (stamp + row, left[:-1] + ready + right),
                (stamp + row, left + ready + right[1:]),
                (stamp + row, left + ready + right.rstrip()),
                (stamp + row, left + ready + right.replace(b'120', b'121')),
                (stamp + row, left + ready + ready + right),
                (stamp + row, left + ready.replace(b'f\r', b'\r') + right),
                (stamp + row, left + ready.replace(b'\r\n', b'\n') + right)):
            with self.subTest(prior=prior, body=body):
                report = analyze(BASE + prior + body)
                diag = report['files']['cdc']['diagnostics']
                self.assertNotIn('edl_ready_echoes', diag)
                self.assertEqual(diag['malformed_PRESENT'], 1)
                self.assertEqual(report['summary']['status'], 'partial')

    def test_stopping_inside_exact_shutdown_echo(self):
        stamp = b'[  217.289375]: '
        row = log('LEASE issue=0 timing=1705 reply=1705 reserved=0 asked=0 done=0 fail=0 off=0')
        token = b'00000000f8c5a89d'
        ready = b'\r\nNX769J EDL READY ' + token + b'\r\n'
        stop = b'\r\nNX769J EDL STOPPING ' + token + b'\r\n'
        receipt = b'\r\nNX769J EDL QUIESCED ' + token + b' 0000000000091e5b\r\n'
        split = row.index(b'off=0')
        echo = row[:split] + stop + row[split:]
        good = ready + stamp + row + echo + receipt
        result = analyze(BOOT + BASE, BOOT + good)
        part = result['files']['shutdown']
        self.assertEqual(part['diagnostics']['edl_stopping_echoes'], 1)
        self.assertEqual(part['segments'][0]['lease']['samples'], 1)
        self.assertEqual(result['summary']['status'], 'consistent_samples')
        self.assertEqual(analyze(BASE + good)['summary']['status'], 'partial')
        for change in (good.replace(ready, b''), good.replace(receipt, b''),
                       good.replace(ready, ready + ready), good.replace(stop, stop + stop),
                       good.replace(receipt, receipt + receipt),
                       good.replace(stop, stop.replace(token, b'00000000f8c5a89f')),
                       good.replace(token, b'00000000f8c5a89c'), good.replace(b'91e5b', b'92e3b'),
                       good.replace(echo, stamp + echo), good.replace(echo, echo[:-3] + b'1\n'),
                       good.replace(echo, row[:split] + stop + row[split+1:]),
                       good.replace(stamp + row, b''), good.replace(stamp + row, stamp + row + b'x\n'),
                       good.replace(ready, b'') + ready, receipt + good.replace(receipt, b'')):
            with self.subTest(change=change):
                result = analyze(BOOT + BASE, BOOT + change)
                self.assertNotIn('edl_stopping_echoes', result['files']['shutdown']['diagnostics'])
                self.assertNotEqual(result['summary']['status'], 'consistent_samples')

    def test_ready_cannot_turn_a_truncated_number_into_a_sample(self):
        row = log('PRESENT offers=3 completions=3 copies=3 panel_hz=120')
        cut = row.index(b'20')
        ready = b'\r\nNX769J EDL READY 0123456789abcdef\r\n'
        for tail in (ready + b'0\n', ready + b'21\n', ready[:-4] + b'\r\n20\n', ready):
            report = analyze(BASE + b'[   12.345678]: ' + row + row[:cut] + tail)
            part = report['files']['cdc']
            self.assertEqual(report['summary']['status'], 'partial')
            self.assertEqual(part['diagnostics']['malformed_PRESENT'], 1)
            self.assertEqual(part['segments'][0]['present']['samples'], 1)
            self.assertEqual(part['segments'][0]['present']['last']['panel_hz'], 120)

    def test_preview_does_not_supply_missing_bytes(self):
        # An intact second copy cannot fill a gap in the first transmission.
        for prefix, preview, suffix in (
                (b'NX769J COST seq=', b'NX769J MINI V1 ', b'1234 q=3'),
                (b'NX769J COST seq=8 us=3', b'NX769J FB V3 ', b'compile=0')):
            wire = b'[   12.345678]: ' + prefix + b'\n' + preview + b'\n' + COST[COST.index(suffix):] + COST
            report = analyze(BASE + wire)
            self.assertEqual(report['files']['cdc']['diagnostics']['malformed_COST'], 1)
            self.assertEqual(report['summary']['status'], 'partial')

    def test_sparse_confirmations_are_not_rotation(self):
        sparse = flip(1, 0) + flip(62, 1) + flip(123, 2)
        r = analyze(BASE.replace(FLIPS, sparse).replace(POSTS, b'') + timing(5))
        self.assertFalse(r['summary']['three_pages_observed'])
        self.assertEqual(r['summary']['status'], 'partial')
        a = r['files']['cdc']['segments'][0]
        self.assertEqual(a['timeline']['paired_ranges'], [[3, 3], [5, 5]])
        self.assertEqual([x['first'] for x in a['direct']['runs']], [1, 62, 123])
        self.assertEqual(a['direct']['gaps'], [[2, 61], [63, 122]])
        self.assertEqual(analyze(b'')['summary']['status'], 'partial')

    def test_bad_rotation_and_conflicts(self):
        for data in (BASE.replace(flip(2, 1), flip(2, 2)), BASE + flip(1, 2),
                     BASE + timing(3).replace(b'fence=50', b'fence=51'),
                     BASE + proof(7, 0, 'e'), BASE + proof(8, 2),
                     BASE + COST.replace(b'q=3', b'q=4'), BASE + QUEUE.replace(b'swaps=8', b'swaps=5')):
            with self.subTest(suffix=data[-80:]):
                self.assertEqual(analyze(data)['summary']['status'], 'failed')
        self.assertEqual(analyze(BASE + proof(8, 2))['summary']['matched'], 2)
        self.assertEqual(analyze(BASE + flip(2, 2))['summary']['three_pages_observed'], False)

    def test_scan_pair_requires_slot_hash_and_order(self):
        p, before, after = proof(12, 0).splitlines(True)
        for value in (after.replace(b'slot=0', b'slot=1'), after.replace(b'equal=1', b'equal=0'),
                      after.replace(b'badcafe', b'0')):
            self.assertEqual(analyze(BASE + p + before + value)['summary']['status'], 'failed')
        for bad in (p + after + before, p.replace(b'bad=0', b'bad=3') + before + after,
                    p.replace(b'expect=badcafe', b'expect=0') + before + after,
                    proof(10, 1) + proof(11, 1)):
            self.assertEqual(analyze(BASE + bad)['summary']['status'], 'failed')
        for partial in (before + after, p + before, p + after, after, p + before + after.rstrip(),
                        log('FLUSH seq=12 slot=0 hash=badcafe'), p.replace(b'slot=0', b'slot=3')):
            r = analyze(BASE + partial)['summary']
            self.assertEqual(r['matched'], 3)
            self.assertEqual(r['status'], 'partial')
        r = analyze(BOOT + BASE + p + before, BOOT + after)
        self.assertEqual(r['summary']['matched'], 3)
        self.assertEqual(r['summary']['status'], 'partial')

    def test_fence_mismatch_and_timeout_channels(self):
        for bad in (BASE.replace(b'fenced=29700', b'fenced=29703'),
                    BASE.replace(b'frame=103 us=30000 fence=', b'frame=104 us=30000 fence='),
                    BASE.replace(b'copy=0', b'copy=1'), BASE.replace(b'timeouts=0', b'timeouts=2'),
                    BASE.replace(b'timeout=0', b'timeout=1'),
                    BASE + log('DIRECT off=timeout front=1 pending=2 lease=-1'),
                    BASE + log('TL w id=1 swap=3 enter=1 leave=5 blocked=1 ok=0'),
                    BASE + log('LEASE issue=0 timing=2 reply=2 reserved=0 asked=0 done=0 fail=1 off=0'),
                    BASE + log('GPU drain parked=1 result=1 issued=9 hardware=7 elapsed_ms=100')):
            self.assertEqual(analyze(bad)['summary']['status'], 'failed')
        self.assertEqual(analyze(BASE.replace(COST, b''))['summary']['status'], 'partial')
        self.assertEqual(analyze(BASE.replace(timing(3).splitlines(True)[1], b''))['summary']['status'],
                         'partial')
        with self.assertRaises(ValueError):
            analyze(BASE.replace(b'swaps=8', b'swaps=18446744073709551616'))

    def test_pause_preserves_the_old_pending_flip(self):
        pause = log('DIRECT paused front=2 pending=0 lease=1')
        pixel, before, after = proof(10, 0).splitlines(True)
        r = analyze(BASE + pixel + before + pause + flip(4, 0) + timing(4) + after
                    + RESTORE + log('DIRECT resumed slot=1')
                    + flip(5, 1) + flip(6, 2) + flip(7, 0))
        self.assertEqual(r['summary']['status'], 'consistent_samples')
        self.assertEqual(r['summary']['events'], dict(resident=1, paused=1, restored=1, resumed=1))
        segments = r['files']['cdc']['segments']
        self.assertEqual([s['mode'] for s in segments], ['active', 'paused', 'active'])
        self.assertEqual([s['direct']['three_pages_observed'] for s in segments], [True, False, True])
        self.assertEqual([s['pixels']['matched'] for s in segments], [3, 1, 0])
        for invalid in (flip(4, 1), flip(4, 0) + flip(5, 1), RESTORE + flip(4, 0)):
            self.assertEqual(analyze(BASE + pause + invalid + RESUME)['summary']['status'], 'failed')
        self.assertEqual(analyze(BASE + PAUSE + RESUME)['summary']['status'], 'partial')
        self.assertEqual(analyze(BASE + PAUSE)['summary']['status'], 'partial')

    def test_writer_only_pause_does_not_need_a_gop_post(self):
        pause = log('DIRECT paused front=-1 pending=-1 lease=0')
        staging = log('PRESENT offers=75 completions=61 fps_milli=345 panel_hz=60 waits=2 deferred=1 cpu=3 copy_us=7')
        r = analyze(BASE + pause + staging + RESUME + flip(4, 0))
        self.assertEqual(r['summary']['status'], 'consistent_samples')
        self.assertEqual(r['files']['cdc']['segments'][1]['staging']['last']['cpu'], 3)
        self.assertFalse(r['files']['cdc']['segments'][2]['direct']['three_pages_observed'])

    def test_permanent_off_never_returns(self):
        for extra in (RESUME, PAUSE + RESUME + RESUME, log('DIRECT fallback slot=0 status=0'),
                      PAUSE + log('DIRECT off=reply front=2 pending=-1 lease=0') + RESTORE + RESUME,
                      log('DIRECT paused front=0 pending=1 lease=0'),
                      log('DIRECT map failed slot=1'), log('GC failure stage=14 sequence=5')):
            self.assertEqual(analyze(BASE + extra)['summary']['status'], 'failed')

    def test_cli_checks_final_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cdc.raw'
            path.write_bytes(BOOT + BASE)
            receipt = path.with_name('record.json')
            command = [sys.executable, '-B', str(Path(__file__).with_name('nx769j_display_direct_audit.py')),
                       str(path)]
            for delta in (0, 1):
                receipt.write_text(json.dumps(dict(reason='complete', returned='COM1',
                                                   bytes=path.stat().st_size + delta)), encoding='utf-8')
                result = subprocess.run(command, capture_output=True, timeout=10)
                if not delta:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(json.loads(result.stdout)['files']['cdc']['receipt_checked'])
                else:
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(b'inconsistent CDC receipt', result.stderr)

    @unittest.skipUnless(os.environ.get('NX769J_R337_CDC'), 'optional sealed R337 capture')
    def test_sealed_r337(self):
        folder = Path(os.environ['NX769J_R337_CDC'])
        report = analyze((folder/'cdc.raw').read_bytes(), (folder/'shutdown.raw').read_bytes())
        self.assertEqual(report['summary']['status'], 'consistent_samples')
        self.assertEqual(report['summary']['events'], {'resident': 1})
        self.assertEqual(report['summary']['observed_confirmed_high'], 1344)
        self.assertEqual(report['summary']['matched'], 45)
        cdc = report['files']['cdc']['segments'][0]
        self.assertEqual(cdc['timeline']['paired_ranges'], [[32, 226], [292, 570]])
        self.assertEqual(cdc['timeline']['max_fence_us'], 24845)
        self.assertEqual(cdc['direct']['observations'], 25)
        self.assertEqual(cdc['timeouts'], dict(queue_max=0, cost_max=0, cost_samples=963))
        self.assertEqual(cdc['pixels']['matched'], 44)
        self.assertEqual(cdc['queue']['samples'], 24)
        end = report['files']['shutdown']['segments'][0]
        self.assertEqual(end['pixels']['matched'], 1)
        self.assertEqual(end['queue']['last']['retired'], 1348)
        self.assertEqual(end['lease']['last']['issue'], 1348)


if __name__ == '__main__':
    unittest.main()
