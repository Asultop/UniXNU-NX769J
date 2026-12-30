"""Synthetic rollover, MINI integrity and restart tests. Never open a port."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

if __package__:
    from . import nx769j_calendar_rollover as audit
else:
    import nx769j_calendar_rollover as audit

US = audit.US
DAY = int(datetime(2026, 12, 27, 8, tzinfo=timezone.utc).timestamp())
ZONE = -480


def frame(n, seconds, widget=27, icon=27, labels='named'):
    return (n, seconds * US, 100 + n, widget, icon, labels)


def walls(epoch=DAY):
    return [(10*US, (epoch-10)*US), (30*US, (epoch+10)*US)]


def proof():
    return dict(screen='home', action='desktop', seq=4, sample_us=27*US,
                whitelist=[[i, [0, 0, 0, 0]] for i in range(1, 5)])


def samples():
    anchor = dict(board='nx769j', version=1, raw=10000, utc=DAY-20)
    events = [(US, b'', f"CLOCK apid=51 status=0 raw=10000 efi=4 zone=0 source=pmic-offset utc={DAY-20}".encode())]
    rows = []
    for i, sec in enumerate((10, 20, 30), 1):
        utc = DAY-20+sec
        ticks = (sec+1)*19200000
        line = f'[{sec+1}.000000]: NX769J RTC n={i} apid=51 status=0 raw={10000+sec} ticks={ticks} hz=19200000'.encode()
        rows.append(audit.clock.sample(line, utc*10**9, sec*10**9))
        events.extend([((sec+1)*US, line, b''), ((sec+1)*US+1, b'', f'WALL n={i} seconds={utc} usec=1'.encode())])
    return events, rows, anchor


def mini():
    body = bytes(288)
    lines = []
    for y in range(320):
        header = struct.pack('<IIQIIII', 1, 2, 10000000, y, 1, 144, 320)
        crc = zlib.crc32(header+body)
        lines.append(f'NX769J MINI V1 1 2 10000000 {y} {crc:08x} {body.hex()}\n'.encode())
    return audit.BOOT_LEASE + b''.join(lines)


class Rollover(unittest.TestCase):
    def test_same_boot_change_requires_two_independent_days(self):
        frames = [frame(1, 14, 26, 26), frame(2, 24)]
        result = audit.classify(frames, walls(), ZONE, True)
        self.assertEqual(result['rollover_pair'], [1, 2])
        for subset in ([frames[0]], [frames[1]], []):
            self.assertIsNone(audit.classify(subset, walls(), ZONE, True)['rollover_pair'])
        self.assertIsNone(audit.classify(frames, walls(), ZONE, False)['rollover_pair'])

    def test_repeated_sunday_cannot_prove_a_monday(self):
        result = audit.classify([frame(1, 14), frame(2, 24)], walls(DAY+86400), ZONE, True)
        self.assertEqual(result['status'], 'midnight_unresolved')
        self.assertEqual(result['counts'], {'date_match': 1, 'widget_mismatch': 1})
        self.assertIsNone(result['rollover_pair'])

    def test_old_widget_and_current_icon(self):
        result = audit.classify([frame(1, 24, 21, 27, 'waiting')], walls(), ZONE, True)
        self.assertEqual(result['counts'], {'widget_mismatch': 1})
        self.assertEqual(result['samples'][0]['icon'], 27)

    def test_ambiguous_unknown_and_out_of_range(self):
        frames = [frame(1, 9, 26, 26), frame(2, 19), frame(3, 23, None), frame(4, 24, 27, 26)]
        out = audit.classify(frames, walls(), ZONE, True)
        self.assertFalse(out['samples'][0]['bracketed'])
        self.assertEqual([s['state'] for s in out['samples']],
                         ['date_match','midnight_uncertain','unknown_widget','icon_mismatch'])
        self.assertIsNone(out['rollover_pair'])
        self.assertIsNone(audit.classify([frames[0], frame(2, 24)], walls(), ZONE, True)['rollover_pair'])
        self.assertIn('outside_reference_month', audit.classify([frame(1, 25)], walls(DAY+31*86400),
                                                               ZONE, True)['counts'])

    def test_missing_frame_or_labels_do_not_qualify(self):
        for last in [frame(3, 24), frame(2, 24, 27, None), frame(2, 24, 27, 27, 'waiting')]:
            out = audit.classify([frame(1, 14, 26, 26), last], walls(), ZONE, True)
            self.assertIsNone(out['rollover_pair'])

    def test_collector_midnight_does_not_change_the_display_day(self):
        frames = [frame(i, 23+i) for i in range(1, 5)]
        pacific = audit.classify(frames, walls(DAY+14*3600), ZONE, True)
        shanghai = audit.classify(frames, walls(DAY+14*3600), 480, True)
        self.assertEqual(pacific['status'], 'no_midnight_in_wall_samples')
        self.assertTrue(audit.check_home(proof(), pacific)['date_consistent'])
        self.assertFalse(audit.check_home(proof(), shanghai)['date_consistent'])
        self.assertFalse(pacific['zone_verified'])
        self.assertFalse(shanghai['zone_verified'])

    def test_proof_does_not_override_bad_dates_or_wrong_stamp(self):
        frames = [frame(i, 23+i) for i in range(1, 5)]
        out = audit.classify(frames, walls(), ZONE, True)
        self.assertFalse(audit.check_home(dict(proof(), sample_us=28*US), out)['date_consistent'])
        self.assertFalse(audit.check_home(proof(), audit.classify(frames, walls(), ZONE, False))['date_consistent'])
        for invalid in [proof()['whitelist'][1:], [[], [], [], []], [1, 2, 3, 4]]:
            with self.assertRaisesRegex(ValueError, 'Nonconsecutive'):
                audit.check_home(dict(proof(), whitelist=invalid), out)

    def test_time_source_and_independent_host_limit(self):
        events, rows, anchor = samples()
        self.assertTrue(audit.timeline(events, rows, anchor)[1]['qualified'])
        for row in rows:
            row['utc_ns'] += 2100000000
        result = audit.timeline(events, rows, anchor)[1]
        self.assertFalse(result['qualified'])
        self.assertEqual(result['host_minus_rtc_max_abs_ms'], 2100)

    def test_reject_clock_discontinuity_or_reordered_pairs(self):
        events, rows, anchor = samples()
        for bad in [events[:-1], events + events, [*events[:1], *events[3:], *events[1:3]]]:
            with self.assertRaises(ValueError):
                audit.timeline(bad, rows, anchor)
        events[-1] = (31*US+1, b'', f'WALL n=3 seconds={DAY+15} usec=1'.encode())
        with self.assertRaisesRegex(ValueError, 'WALL'):
            audit.timeline(events, rows, anchor)

    def test_mini_crc_and_partial_capture(self):
        raw = mini()
        frames, _, _ = audit.decode(raw)
        self.assertEqual(frames, [(1, 10000000, 2, None, None, None)])
        frames, _, stats = audit.decode(raw[:-620])
        self.assertFalse(frames)
        self.assertEqual(stats['incomplete'], 1)
        with self.assertRaisesRegex(ValueError, 'MINI'):
            audit.decode(raw[:-2]+b'1\n')
        with self.assertRaisesRegex(ValueError, 'one boot'):
            audit.decode(raw+raw)
        self.assertTrue(audit.decode(raw+b'NX769J WD RESET host\n')[2]['observer_fault'])

    def test_restart_binding_and_closed_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            d, install = root/'restart', root/'installed'
            for path in (d/'handset-cdc', d/'logs', install/'handset-cdc', install/'candidate'):
                path.mkdir(parents=True)
            events, rows, anchor = samples()
            f = d/'handset-cdc'
            raw = b'fixture'
            (f/'cdc.raw').write_bytes(raw)
            (f/'rtc.jsonl').write_text('\n'.join(map(json.dumps, rows)))
            rec = dict(restart=True, bytes=len(raw), reason='complete', binding='1'*64)
            (f/'record.json').write_text(json.dumps(rec))
            (install/'handset-cdc/record.json').write_text(json.dumps(dict(rec, restart=False)))
            (install/'candidate/manifest.json').write_text(json.dumps(dict(inputs=dict(
                target='ios-27.0.1-24A446',clock_reference=anchor))))
            (f/'restart.json').write_text(json.dumps(dict(binding='2'*64, reset='only')))
            with self.assertRaisesRegex(ValueError, 'binding'):
                audit.audit(d, installed=install)
            (f/'restart.json').write_text(json.dumps(dict(binding='1'*64, reset='only')))
            lines = [sha256((f/name).read_bytes()).hexdigest()+'  /handset-cdc/'+name for name in ('record.json','cdc.raw')]
            (d/'logs/closed.sha').write_text('\n'.join(lines))
            with patch.object(audit, 'decode', return_value=([], events, {'observer_fault': False})):
                self.assertEqual(audit.audit(d, installed=install)['status'], 'midnight_unresolved')
            (f/'cdc.raw').write_bytes(b'invalid')
            with self.assertRaisesRegex(ValueError, 'seal'):
                audit.audit(d, installed=install)


if __name__ == '__main__':
    unittest.main()
