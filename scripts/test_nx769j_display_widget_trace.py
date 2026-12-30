"""Synthetic, offline CDC evidence checks. No device or original records required."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_widget_trace as trace


MOVE = b'NX769J WIDGET LS ready=1 apps=0 moved=2 status=0'
ROOT = b'NX769J LSFS mode=1 slot=0 real=0 raw=1000001 out=1000000 full=1'
MOUNT = b'NX769J HFSX request dev=/dev/nxvar id=16777218 root=16777217 ro=1'
CAL = b'NX769J LSFS mode=1 slot=1 real=0 raw=1000000 out=1000000 full=1'


def capture(*events):
    data = bytearray(trace.BOOT_LEASE)
    for index, body in enumerate(events):
        data.extend(f'[   {35 + index}.123456]: '.encode() + body + b'\r\n')
        data.extend(body + b'\r\n')
    return bytes(data)


class WidgetTrace(unittest.TestCase):
    def test_projection_vs_raw_and_echoes(self):
        real = ROOT.replace(b'real=0', b'real=1').replace(b'out=1000000', b'out=1000001')
        raw = capture(MOUNT, MOVE, ROOT, real, CAL, CAL.replace(b'slot=1', b'slot=2'))
        result = trace.analyze(raw.replace(b'out=10', b'out=\r\nNX769J WD ACK 12345678\r\n10'))
        self.assertTrue(result['checkpoints']['widget_ls']['data']['pair_isolated'])
        self.assertEqual(result['checkpoints']['widget_ls']['us'], 36123456)
        self.assertEqual(len(result['lsfs']), 4)
        self.assertTrue(result['root_projection_observed'])
        self.assertEqual(result['root_file_matches'], {'MobileCal': True, 'Weather': True})
        self.assertEqual(result['fullpath_matches'], {'root_file': True, 'MobileCal': True, 'Weather': True})
        self.assertFalse(result['unexpected_changes'])
        self.assertFalse(result['live_parent_verified'])
        self.assertFalse(result['timeline_reload_verified'])
        self.assertNotIn('historical', result)

    def test_observation_and_missing_root(self):
        raw = capture(MOUNT, ROOT.replace(b'out=1000000', b'out=1000001'), CAL)
        result = trace.analyze(raw.replace(b'mode=1', b'mode=2'))
        self.assertFalse(result['root_projection_observed'])
        self.assertEqual(result['root_file_matches'], {'MobileCal': False})
        result = trace.analyze(capture(MOUNT, ROOT.replace(b'slot=0', b'slot=7'), CAL))
        self.assertIsNone(result['root_projection_observed'])
        self.assertEqual(result['root_file_matches'], {})
        self.assertEqual(result['lsfs'][0]['data']['name'], 'substituted_volume_root')
        self.assertTrue(trace.analyze(capture(MOUNT, CAL.replace(b'out=1000000', b'out=2000000')))
                        ['unexpected_changes'])
        bad_path = trace.analyze(capture(ROOT, CAL.replace(b'full=1', b'full=2')))
        self.assertTrue(bad_path['root_file_matches']['MobileCal'])
        self.assertFalse(bad_path['fullpath_matches']['MobileCal'])

    def test_partial_pair_bad_records_and_mixed_boot(self):
        failed = MOVE.replace(b'moved=2 status=0', b'moved=1 status=5')
        report = trace.analyze(capture(failed, b'NX769J WIDGET LS rollback error=5 cause=13',
                                       ROOT.replace(b'slot=0', b'slot=9')))
        self.assertFalse(report['checkpoints']['widget_ls']['data']['pair_isolated'])
        self.assertEqual(report['checkpoints']['rollback']['data'], dict(error=5, cause=13))
        self.assertTrue(report['malformed'])
        for raw in (capture(ROOT) * 2, b'invalid', capture(MOVE, failed),
                    capture(ROOT, CAL.replace(b'mode=1', b'mode=2')),
                    capture(ROOT, ROOT.replace(b'out=1000000', b'out=1000001'))):
            with self.assertRaises(ValueError):
                trace.analyze(raw)
        report = trace.analyze(capture(MOUNT) + ROOT)
        self.assertTrue(report['transport']['truncated_tail'])
        self.assertFalse(report['lsfs'])

    def test_service_evidence_is_scoped_and_timestamped(self):
        mcm = (b'NX769J MCM rx=0 n=296 cmd=-1 cls=-1 set=1 err=0 status=-1 type=-1 code=-1 '
               b'session=-1 explicit=-1 primary=0')
        var = b'NX769J VAR proc=lsd pid=103 sc=92 op=3f errno=45'
        result = trace.analyze(capture(
            mcm, mcm.replace(b'err=0 status=-1', b'err=1 status=7'),
            mcm.replace(b'rx=0', b'rx=1').replace(b'cmd=-1 cls=-1', b'cmd=39 cls=4'),
            var, var, b'SWEET SURF: chronod sel 21',
            b'NX769J GPU jobs CalendarWidget submit 0 last 0/0 retire 0 last 0/0 drop 0 last 0/0',
            b'SWEET SURF: CalendarWidgetExtension create id 5',
            b'NX769J exit pid=103 name=lsd status=0x5 reason=2/0x5',
            b'WeatherWidget[232] Corpse allowed 1 of 5', b'OtherWeatherWidget[233] Corpse allowed 1 of 5',
            b'/private/secret/path/CalendarWidgetExtension.appex',
            b'NX769J exit pid=104 name=lsd2 status=0x1 reason=2/0x5'))
        self.assertEqual(result['mcm']['sampled']['lsd_reply'], 2)
        self.assertEqual(len(result['mcm']['reply_errors']), 1)
        self.assertEqual(result['mcm']['class4']['rx1_class4_cmd39']['count'], 1)
        self.assertEqual(result['syscall_errors'][0]['count'], 2)
        self.assertEqual(result['processes']['chronod']['first_us'], 40123456)
        self.assertIn('CalendarWidgetExtension', result['processes'])
        self.assertEqual(result['gpu_last']['CalendarWidget']['counts']['submit'], 0)
        self.assertEqual([row['name'] for row in result['corpses']], ['WeatherWidget'])
        self.assertEqual([row['name'] for row in result['exits']], ['lsd'])
        self.assertNotIn('secret', json.dumps(result))

    def test_sample_limits_and_late_renames(self):
        request = (b'NX769J MCM rx=1 n=296 cmd=39 cls=2 set=0 err=0 status=-1 type=-1 code=-1 '
                   b'session=-1 explicit=-1 primary=0')
        missing = b'NX769J VAR proc=lsd pid=103 sc=220 op=0 errno=2'
        events = [request] * 40 + [missing] * 72 + [
            b'NX769J VAR proc=lsd pid=103 sc=488 op=2 errno=0',
            b'NX769J VAR proc=lsd pid=103 sc=92 op=3f errno=45']
        result = trace.analyze(capture(*events))
        self.assertTrue(result['mcm']['windows']['mcm_request']['quota_reached'])
        self.assertEqual(result['mcm']['windows']['mcm_request']['last_us'], 74123456)
        self.assertTrue(result['syscall_windows']['lsd']['enoent_or_eexist']['quota_reached'])
        self.assertFalse(result['syscall_windows']['lsd']['other_error']['quota_reached'])
        self.assertEqual(result['lsd_successful_renames'],
                         [dict(us=147123456, pid=103, syscall=488, flags='0x2')])

    def test_late_render_markers_do_not_prove_home_or_widget_activation(self):
        result = trace.analyze(capture(
            b'NX769J HFSX Data path=/private/var stage=4 status=0',
            b'NX769J PREG id=1000 type=5 uid=501',
            b'NX769J SpringBoard activation pid=30',
            b'NX769J PRESENT offers=1 completions=1 copies=1 panel_hz=120',
            b'NX769J IOKIT SpringBoard open svc=AGXAccelerator cls=AGXAccelerator type=16711 res=0x0',
            b'NX769J GOP phase=other copy=4 us=40123123 last_logo_us=40100000',
            b'SWEET FB: backboardd sel 6 in 3/0 out 0/0 -> 0xe00002d5',
            b'panic(cpu 3 caller 0x0): test'))
        self.assertEqual(result['checkpoints']['data_mount']['data']['stage'], 4)
        self.assertEqual(result['stages']['springboard_activation']['pid'], 30)
        self.assertEqual(result['stages']['last_present']['completions'], 1)
        self.assertEqual(result['stages']['springboard_open_AGXAccelerator']['result'], '0x0')
        self.assertEqual(result['stages']['first_gop_other']['sample_us'], 40123123)
        self.assertEqual(result['backboard_fb_errors']['sel6_0xe00002d5']['count'], 1)
        self.assertTrue(result['transport']['panic'])
        self.assertFalse(result['timeline_reload_verified'])

    def test_requires_matching_closed_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'cdc.raw'
            record = file.with_name('record.json')
            raw = capture(ROOT)
            file.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, 'Missing final'):
                trace.closed_raw(file)
            good = dict(reason='complete', returned='COM10', bytes=len(raw), rx=dict(bytes_read=len(raw)))
            for bad in (dict(reason='running'), dict(bytes=len(raw)+1), dict(rx=dict(bytes_read=1))):
                record.write_text(json.dumps({**good, **bad}))
                with self.assertRaises(ValueError):
                    trace.closed_raw(file)
            record.write_text(json.dumps(good))
            summary = {}
            self.assertEqual(trace.closed_raw(file, summary), raw)
            self.assertEqual(summary['stop'], 'complete')
            older = file.stat().st_mtime - 10
            os.utime(record, (older, older))
            with self.assertRaisesRegex(ValueError, 'Stale'):
                trace.closed_raw(file)


if __name__ == '__main__':
    unittest.main()
