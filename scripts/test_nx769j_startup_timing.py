"""Offline 24A446 timing regressions. No ports or image decoders."""
import json
import unittest

if __package__:
    from .nx769j_startup_timing import BOOT_LEASE, analyze
else:
    from nx769j_startup_timing import BOOT_LEASE, analyze


MAP = b'dyld[1]: dyld cache mapped system-wide: customer, auth GOTs: unmapped\n'
WD = (b'\r\nNX769J WD CPU1 seen=0x0000000000000010 left_ms=0x0000000000001000'
      b' fault=0x0000000000000000 peak_dC=0x0000000000000100 thermal=0x0000000000000000\r\n')
DROP = b'\r\nNX769J EARLY dropped=0x000000000000026f\r\n'


def line(t, text):
    return f'[{t//1000000:5d}.{t%1000000:06d}]: '.encode() + text + b'\n'


def nx(t, text):
    return line(t, b'NX769J ' + text)


ROOT = b'ROOTIO n=7 blocks=101 read_ms=4 verify_ms=21 total_ms=27 failed=0'
VOL = b'ROOTVOL n=7 blocks0=1 blocks1=100 failed0=0 failed1=0'
CS = b'CS4K n=7 bytes=16384 read_ms=24 hash_ms=23 full_blocks=1 page_checks=3 ready_blobs=1'
PAR = b'CSPAR bytes=1048577 submitted=2 canceled=0 completed=2 error=0'
PROBES = (nx(20, b'COLDAPP vget=0 lookup=0 same=1 attr=0 expected=0x0fffffff000874fd actual=0x0fffffff000874fd')
          + nx(21, b'APPDIR bundles=52 info=1 pages=4 status=0')
          + nx(22, b'LS archive ready=1 apps=0 status=0'))
PRE = (BOOT_LEASE + PROBES + nx(30, b'HFSX Data path=/private/var stage=4 status=0')
       + line(34, b'load_init_program: attempting to load /sbin/launchd')
       + line(38, b'shared_region: 0x1 [2(launchd)] check_np(0x1)')
       + line(40, b'shared_region: 0x1 [1(launchd)] check_np(0x1)')
       + nx(45, ROOT) + nx(46, VOL) + nx(47, CS) + nx(50, PAR) + b'NX769J ' + PAR + b'\n')
POST = (line(54, b'other line') + line(56, b'launchd[11] triggered unnest of range test')
        + line(58, b'launchd[1] triggered unnest of range test')
        + nx(60, b'PREG id=99 type=4 uid=4294967295')
        + nx(61, b'PREG id=1000 type=6 uid=501') + nx(62, b'PREG id=1000 type=5 uid=501')
        + b'NX769J SpringBoard activation pid=37\n'
        + nx(65, b'PRESENT offers=1 completions=0 copies=0 panel_hz=120')
        + nx(70, b'GOP phase=logo copy=1 us=69')
        + nx(80, b'PRESENT offers=2 completions=2 copies=2 panel_hz=120'))
FULL = PRE + MAP + POST


class StartupTiming(unittest.TestCase):
    def test_sha2_worker_counters(self):
        self.assertNotIn('sha2', analyze(FULL)['probes'])
        first = b'SHA2 pages=48 slots=11 fallback=3 pass=f07 failed=0'
        last = b'SHA2 pages=99 slots=21 fallback=4 pass=7f7f failed=0'
        report = analyze(PRE + nx(51, first) + MAP + POST + nx(100, last))
        self.assertEqual(report['status'], 'observed')
        self.assertEqual(report['probes']['sha2_before_map']['slots'], 11)
        self.assertEqual(report['probes']['sha2']['pass_mask'], 0x7f7f)
        for value, issue in ((last[:-1]+b'8', 'sha2_provider_mismatch'),
                             (last[:-1], 'malformed_SHA2'),
                             (last.replace(b'99', b'39'), 'sha2_counter_regression'),
                             (last.replace(b'7f7f', b'707'), 'sha2_counter_regression')):
            self.assertIn(issue, analyze(PRE + nx(51, first) + MAP + POST + nx(100, value))['issues'])

    def test_lookahead_requires_measured_window_and_settlement(self):
        row = nx(49, b'CSPIPE chunks=2 ahead=1 canceled=0 read=80 hash=96 overlap=40 wall=144 error=0')
        old = CS.replace(b'bytes=16384', b'bytes=1064960')
        settled = nx(81, CS.replace(b'n=7', b'n=9').replace(b'bytes=16384', b'bytes=2113536')
                     .replace(b'full_blocks=1', b'full_blocks=129'))
        raw = FULL.replace(CS, old).replace(nx(50, PAR), row + nx(50, PAR)) + settled
        io = analyze(raw)['io_before_map']
        self.assertEqual((io['pending_samples'], io['failed_samples']), (1, 0))
        self.assertFalse(io['latest']['cs_bytes_match'])
        self.assertTrue(io['latest']['cs_one_chunk_pending'])
        for bad in (raw.replace(row, b''), raw.replace(settled, b''),
                    raw.replace(b'bytes=1064960', b'bytes=2113536'),
                    raw.replace(b'full_blocks=129', b'full_blocks=128'),
                    raw.replace(b'wall=144', b'wall=10'), raw.replace(b'wall=144 error=0', b'wall=144 error=5')):
            self.assertIn('io_inconsistent', analyze(bad)['issues'])

    def test_read_hash_overlap(self):
        text = b'CSPIPE chunks=2 ahead=1 canceled=0 read=19200 hash=28800 overlap=9600 wall=38400 error=0'
        row = nx(51, text)
        result = analyze(PRE + row * 2 + b'NX769J ' + text + b'\n' + MAP + POST + nx(87, text))
        report = result['cspipe_before_map']
        self.assertEqual(result['status'], 'observed')
        self.assertEqual((report['records'], report['chunks'], report['ahead']), (1, 2, 1))
        self.assertEqual(report['us'], dict(read=1000, hash=1500, overlap=500, wall=2000))
        for old, new in ((b'wall=38400', b'wall=38399'), (b'overlap=9600', b'overlap=25000'),
                         (b'error=0', b'error=5'), (b'ahead=1', b'ahead=2')):
            report = analyze(PRE + row.replace(old, new) + MAP + POST)
            self.assertIn('cspipe_inconsistent', report['issues'])
        self.assertIsNone(analyze(FULL)['cspipe_before_map'])

    def test_untimed_pid1_marker(self):
        result = analyze(PRE + MAP.replace(b'cache', b'ca'+WD+b'che') + POST)
        self.assertEqual(result['status'], 'observed')
        self.assertTrue(result['transport']['clean_capture'])
        self.assertEqual(result['stages']['dyld_pid1'], dict(lower_us=50, upper_us=54, timed=False))
        self.assertEqual(result['durations']['pid1_check_to_dyld_us'], [10, 14])
        self.assertEqual(result['durations']['launchd_exec_to_pid1_unnest_us'], 24)
        self.assertEqual(result['stages']['first_preg_us'], 60)
        self.assertEqual(result['stages']['personal_preg_us'], 62)
        self.assertEqual(result['stages']['first_gop_copy_us'], 69)
        self.assertEqual(result['stages']['positive_present_report_us'], 80)
        self.assertEqual(result['stages']['springboard'], dict(lower_us=62, upper_us=65, timed=False))

    def test_unrelated_pids_and_false_markers(self):
        for value in (MAP.replace(b'[1]', b'[11]'), b'prefix ' + MAP,
                      MAP.replace(b'system-wide', b'system-wide-other'), b''):
            with self.subTest(value=value):
                result = analyze(PRE+value+POST)
                self.assertIn('dyld_pid1', result['missing'])
                self.assertIsNone(result['io_before_map'])
                self.assertIsNone(result['cspar_before_map'])

    def test_timestamp_and_missing_bounds(self):
        result = analyze(PRE + line(53, MAP.strip()) + POST)
        self.assertEqual(result['durations']['pid1_check_to_dyld_us'], [13, 13])
        self.assertIn('dyld_pid1_bounds', analyze(BOOT_LEASE+MAP+POST)['missing'])
        self.assertIn('dyld_pid1_bounds', analyze(PRE+MAP)['missing'])
        self.assertIn('multiple_pid1_maps', analyze(PRE+MAP+MAP+POST)['issues'])
        self.assertIsNone(analyze(PRE+MAP+MAP+POST)['cspar_before_map'])
        self.assertIn('dyld_pid1_clock_regression', analyze(PRE+MAP+line(49, b'x'))['issues'])
        self.assertIn('pid1_stage_order', analyze(PRE+line(1, MAP.strip())+POST)['issues'])

    def test_counters_and_missing_pairs(self):
        result = analyze(PRE+nx(51, PAR)+MAP+POST+nx(90, PAR)+nx(92, CS))
        self.assertEqual(result['io_before_map']['pairs'], 1)
        self.assertEqual(result['cspar_before_map']['records'], 2)
        self.assertEqual(result['cspar_before_map']['expected_chunks'], 4)
        bad = analyze(FULL.replace(b'CS4K n=7', b'CS4K n=8'))
        self.assertIn('paired_io', bad['missing'])
        self.assertIsNone(bad['io_before_map']['latest'])
        bad = analyze(FULL.replace(b'blocks1=100', b'blocks1=99'))
        self.assertIn('io_inconsistent', bad['issues'])
        bad = analyze(PRE+nx(51, ROOT.replace(b'blocks=101', b'blocks=0'))+MAP+POST)
        self.assertEqual(bad['io_before_map']['conflicts'], 1)
        bad = analyze(FULL.replace(b'full_blocks=1', b'full_blocks=2'))
        self.assertFalse(bad['io_before_map']['latest']['cs_bytes_match'])
        self.assertIn('io_inconsistent', bad['issues'])
        self.assertIn('rootvol', analyze(FULL.replace(nx(46, VOL), b''))['optional_missing'])

    def test_parallel_arithmetic_and_empty_evidence(self):
        for field in (b'error=1', b'completed=1', b'canceled=1', b'submitted=1'):
            key = field.split(b'=')[0]+b'='
            old = next(x for x in PAR.split() if x.startswith(key))
            self.assertIn('cspar_inconsistent', analyze(FULL.replace(old, field))['issues'])
        result = analyze(PRE.split(nx(50, PAR))[0]+MAP+POST)
        self.assertIsNone(result['cspar_before_map'])
        self.assertIn('cspar', result['optional_missing'])

    def test_probe_failures(self):
        self.assertTrue(analyze(FULL)['probes']['coldapp']['full_id_verified'])
        for old, new, issue in [(b'bundles=52', b'bundles=51', 'appdir_failed'),
                                (b'actual=0x0fffffff', b'actual=0x00000000', 'coldapp_failed'),
                                (b'archive ready=1', b'shadow ready=0', 'ls_failed')]:
            self.assertIn(issue, analyze(FULL.replace(old, new))['issues'])
        old = analyze(FULL.replace(PROBES, nx(23, b'COLDAPP vget=2 lookup=0 same=0')))
        self.assertIn('coldapp_failed', old['issues'])
        self.assertIn('appdir', old['optional_missing'])
        self.assertIn('malformed_probe', analyze(FULL.replace(b'vget=0', b'vget='))['issues'])
        self.assertIn('malformed_APPDIR', analyze(FULL.replace(b'info=1', b'info='))['issues'])

    def test_missing_first_copy_and_out_of_order_reports(self):
        bad = analyze(FULL.replace(b'copy=1 us=69', b'copy=2 us=69'))
        self.assertIn('first_gop_copy_us', bad['missing'])
        bad = analyze(FULL.replace(b'copy=1 us=69', b'copy=1 us=71'))
        self.assertIn('first_gop_copy_us', bad['missing'])
        self.assertIn('positive_present_report_us', analyze(FULL.replace(b'completions=2', b'completions=3'))['missing'])

    def test_observer_split_across_input_chunk(self):
        start = MAP.index(b'cache') + 1
        pad = b'x' * (256*1024-len(PRE)-start-10) + b'\n'
        data = PRE+pad+MAP[:start]+WD+MAP[start:]+POST
        self.assertEqual(analyze(data)['durations']['pid1_check_to_dyld_us'], [10, 14])

    def test_drops_are_individual_and_malformed_rows_are_separate(self):
        raw = FULL + DROP*2 + b'\r\nNX769J EARLY dropped=0x12\r\nNX769J EARLY d100fee\r\n'
        result = analyze(raw)
        self.assertEqual(result['transport']['drop_reports'], 2)
        self.assertEqual(result['transport']['overwritten_bytes_lower_bound'], 1246)
        self.assertEqual(result['transport']['partial_drop_markers'], 2)
        self.assertIn('capture_gap', result['issues'])
        self.assertNotIn('dyld_pid1', analyze(PRE+MAP.replace(b'cache', b'ca'+DROP+b'che')+POST)['stages'])
        self.assertFalse(analyze(FULL + b'[')['transport']['clean_capture'])

    def test_faults_and_lease_boundary(self):
        for fault in (b'panic(cpu 2 caller', WD.replace(b'CPU1', b'RESET stale').replace(
                b' left_ms=0x0000000000001000', b''), b'\r\nNX769J EARLY panic\r\n'):
            self.assertEqual(analyze(FULL+fault)['status'], 'fault')
        self.assertEqual(analyze(FULL+FULL)['status'], 'invalid_lease')
        self.assertEqual(analyze(MAP)['status'], 'invalid_lease')

    def test_only_allowlisted_service_labels_and_no_payload(self):
        extra = (line(91, b'PrivateService[82] Corpse allowed 1 of 5')
                 + line(92, b'linkd[84] Corpse allowed 2 of 5')
                 + line(93, b'Failed to send exception EXC_CORPSE_NOTIFY. error code: 5 for pid 84')
                 + b'NX769J MINI V1 private_pixels\nNX769J FB V3 private_frame\n')
        result = analyze(FULL+extra)
        self.assertEqual(result['corpses'][0], dict(service='linkd', pid=84, allowed=1, notify_failures=1))
        self.assertNotIn('private', json.dumps(result).lower())


if __name__ == '__main__':
    unittest.main()
