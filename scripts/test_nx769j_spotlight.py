"""Exercise the offline Spotlight updater decoder with synthetic CDC leases."""
import hashlib
import struct
import unittest
import zlib

if __package__:
    from .nx769j_spotlight import PAGING, REBOOT, decode
    from .test_nx769j_loader_timing import ENTRY, HEADER, LOADER, PERF, PRE, WORK
else:
    from nx769j_spotlight import PAGING, REBOOT, decode
    from test_nx769j_loader_timing import ENTRY, HEADER, LOADER, PERF, PRE, WORK


HEAD = HEADER + LOADER + PERF + WORK + PRE + ENTRY
QUERY = b'NX769J CLASS updater pid=111 set=0 regular=1 supported=0 value=0 error=0'
EXIT = b'NX769J exit pid=111 name=spotlightknowledged.updater status=0x9 reason=2/0x9'
CORPSE = b'spotlightknowledged.updater[111] Corpse allowed 1 of 5'


def row(second, message):
    return f'[{second:5}.000001]: '.encode() + message + b'\n'


class Spotlight(unittest.TestCase):
    def test_one_verified_preview_straddles_shutdown_greeting(self):
        data = bytes(range(144)) * 2
        crc = zlib.crc32(struct.pack('<IIQIIII', 35, 1682, 217130585, 63, 1, 144, 320) + data)
        wire = f'\nNX769J MINI V1 35 1682 217130585 63 {crc:08x} {data.hex()}\n'.encode()
        main = HEAD + row(70, QUERY)
        marker = b'\r\nNX769J EARLY kernel_bootstrap_thread\r\n'
        stop = wire[:512] + HEAD + marker + wire[512:] + row(80, EXIT)
        result = decode(main, stop)['streams']['shutdown']
        self.assertEqual(result['sha256'], hashlib.sha256(stop).hexdigest())
        self.assertEqual(result['verified_mini_prefix_bytes'], 512)
        self.assertEqual(result['exits'][0]['pid'], 111)
        for bad in (stop[1:], stop.replace(b' 63 ', b' 64 '), stop.replace(marker, b''),
                    stop.replace(marker, marker * 2), stop.replace(b' 63 ', b' 320 '),
                    stop.replace(b' 1682 ', b' 1683 '), stop.replace(b'00010203', b'00010205'),
                    stop.replace(b'34000000', b'34000001'), stop + HEAD):
            with self.assertRaises(ValueError):
                decode(main, bad)
        with self.assertRaises(ValueError):
            decode(stop)

    def test_timed_rows_only_and_interleaved_observer(self):
        split = QUERY.replace(b'updater', b'upda\r\nNX769J WD ACK 12341234\r\nter')
        result = decode(HEAD + row(55, split) + QUERY + b'\n' +
                        row(56, QUERY.replace(b'set=0 regular=1', b'set=1 regular=0')))
        self.assertEqual(result['timed_class_rows'], 2)
        self.assertEqual(result['streams']['main']['untimed_rows'], 1)
        self.assertEqual(result['streams']['main']['issues'], [])
        self.assertEqual(result['processes'], [
            dict(pid=111, first_us=55000001, last_us=56000001, get_regular=1, get_other=0,
                 set_regular=0, set_other=1, native_unsupported=2, native_errors=0)])

    def test_limit_across_pids_is_independent_of_indexing(self):
        rows = b''.join(row(50+i, QUERY if i % 2 else QUERY.replace(b'111', b'112'))
                        for i in range(24))
        trace = decode(HEAD + rows)
        self.assertTrue(trace['limit_observed'])
        self.assertEqual([item['get_regular'] for item in trace['processes']], [12, 12])
        self.assertEqual(trace['index_progress'], 'unmeasured')
        with self.assertRaisesRegex(ValueError, 'limit'):
            decode(HEAD + rows + row(75, QUERY))

    def test_unrelated_exits_and_resource_reports(self):
        other = [row(60, EXIT.replace(b'spotlightknowledged.updater', name))
                 for name in (b'biomed', b'Spotlight', b'spotlightknowledged.updater2',
                              b'RemindersSpotlightIndexExtension', b'spotlightknowledged')]
        trace = decode(HEAD + b''.join(other) + row(61, b'biomed[47] Corpse allowed 1 of 5') +
                       row(62, b'linkd[220] Corpse allowed 1 of 5'))
        self.assertEqual(trace['streams']['main']['exits'], [])
        self.assertEqual(trace['streams']['main']['corpses'], [])
        self.assertEqual(trace['timed_class_rows'], 0)
        self.assertEqual(trace['index_progress'], 'unmeasured')

    def test_kernel_markers_before_launchd(self):
        stop = HEAD + row(90, REBOOT) + row(91, PAGING) + row(92, EXIT)
        report = decode(HEAD + row(60, QUERY), stop)
        event, = report['streams']['shutdown']['exits']
        self.assertEqual((event['status'], event['reason_namespace'], event['reason_code']), (9, 2, 9))
        self.assertTrue(event['after_shutdown_markers'] and event['pid_seen_in_class_trace'])

    def test_unrelated_pid_and_early_exit_in_later_file(self):
        stop = HEAD + row(90, EXIT.replace(b'111', b'222')) + row(91, REBOOT) + row(92, PAGING)
        report = decode(HEAD + row(70, QUERY), stop)
        event, = report['streams']['shutdown']['exits']
        self.assertFalse(event['after_shutdown_markers'])
        self.assertFalse(event['pid_seen_in_class_trace'])

    def test_corpse_and_trap_are_visible(self):
        trace = decode(HEAD + row(70, CORPSE) +
                       row(71, EXIT.replace(b'status=0x9', b'status=0x5')) +
                       row(72, CORPSE.replace(b'allowed 1 of 5', b'failure, too many 5')))
        events = trace['streams']['main']
        self.assertEqual([x['allowed'] for x in events['corpses']], [True, False])
        self.assertEqual(events['exits'][0]['status'], 5)
        self.assertFalse(events['exits'][0]['after_shutdown_markers'])

    def test_malformed_noisy_and_unstamped_rows(self):
        trace = decode(HEAD + row(60, QUERY.replace(b'error=0', b'error=22')) +
                       row(61, QUERY[:-1]) + EXIT + b'\n' +
                       b'\r\nNX769J EARLY dropped=0x0000000000000020\r\n' + b'x')
        stream = trace['streams']['main']
        self.assertEqual(trace['processes'][0]['native_errors'], 1)
        self.assertEqual(trace['processes'][0]['native_unsupported'], 0)
        self.assertEqual(stream['exits'], [])
        self.assertEqual(stream['issues'], ['console_loss', 'malformed_updater_row',
                                           'unmatched_untimed_row'])
        self.assertTrue(stream['transport']['truncated_tail'])

    def test_mixed_or_ambiguous_leases_are_refused(self):
        main, stop = HEAD + row(70, QUERY), HEAD + row(80, EXIT)
        for a, b in ((main + main, None), (main, main), (stop, main),
                     (main, stop.replace(b'192000000', b'192000001')),
                     (main, stop.replace(b'34000000', b'34000001')),
                     (main, stop.replace(ENTRY, b'')), (HEAD, stop)):
            with self.subTest(first=len(a), second=len(b or b'')), self.assertRaises(ValueError):
                decode(a, b)


if __name__ == '__main__':
    unittest.main()
