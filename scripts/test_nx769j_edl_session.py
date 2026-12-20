"""Replay the two R40 protocol states without serial access or vendor binaries."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_edl_session as session
else:
    import nx769j_edl_session as session


HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('edl_loop', HERE / 'nx769j-9008-loop.py')
LOOP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LOOP)

WAIT = b'EVENT: \xd7\xb4 <-- SAHARA_WAIT_HELLO\r\n'
DIRECT = (WAIT + b'WARNING: boot_usb_rx_data:195 \xb3\xac\xca\xb1\r\n'
          b'[portstatus]firehose\r\nERROR: is_firehose:334 FIREHOSE MODE DETECTED.\r\n'
          b'ERROR: sahara_main:1140 Sahara protocol error\r\n')
UPLOAD = (WAIT + b'[portstatus]sahara\r\nSAHARA_HELLO_RESPONSE\r\nSAHARA_WAIT_DONE_RESP\r\n'
          b'Successfully uploaded all images\r\nSahara protocol completed\r\n')
CONFIG = b"INFO: TARGET SAID: 'INFO: Storage type set to value UFS'\r\n"
TRACE = (b'<response value="ACK" MemoryName="UFS" Version="1" /></data>\r\n'
         b'DEBUG: Got the ACK for the <configure>\r\n')


def port(device='COM10', location='1-2.2'):
    return SimpleNamespace(vid=0x05c6, pid=0x9008, device=device, location=location)


class SessionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.programmer = self.root / 'prog.elf'
        self.programmer.write_bytes(b'fixture')
        self.addCleanup(patch.stopall)
        patch.object(LOOP, 'PROGRAMMER_SHA256', LOOP.sha256(self.programmer)).start()
        self.ports = patch.object(LOOP, 'edl_ports', return_value=[port()]).start()
        self.runner = patch.object(LOOP.subprocess, 'run', side_effect=self.tool).start()
        self.attach = UPLOAD
        self.rc = 0
        self.configure = CONFIG
        self.trace = TRACE

    def tool(self, argv, *, cwd, stdout, stderr, timeout, check):
        self.assertEqual(stderr, subprocess.STDOUT)
        self.assertFalse(check)
        if Path(argv[0]).name == 'QSaharaServer.exe':
            self.assertEqual(argv[1:], ['-p', LOOP.port_path(port()), '-t', '8',
                                        '-s', '13:' + str(self.programmer)])
            self.assertEqual(timeout, 30)
            stdout.write(self.attach)
            if self.rc is None:
                raise subprocess.TimeoutExpired(argv, timeout)
            return subprocess.CompletedProcess(argv, self.rc)
        self.assertEqual(Path(argv[0]).name, 'fh_loader.exe')
        self.assertEqual(argv[1:], ['--port=' + LOOP.port_path(port()), '--memoryname=ufs',
                                    '--noprompt', '--mainoutputdir=' + str(cwd), '--configure'])
        self.assertEqual(timeout, 20)
        stdout.write(self.configure)
        (cwd / 'port_trace.txt').write_bytes(self.trace)
        return subprocess.CompletedProcess(argv, 0)

    def start(self, device=None):
        return session.attach_and_configure(LOOP, self.root, device or port(),
                                            self.programmer, self.root, location='1-2.2')

    def test_sahara_upload_and_configure(self):
        result = self.start()
        self.assertEqual(result['mode'], 'sahara-upload')
        self.assertEqual(result['uploaded_programmer_sha256'], LOOP.PROGRAMMER_SHA256)
        self.assertTrue(result['ufs_ack'])
        self.assertEqual(self.runner.call_count, 2)

    def test_board_installer_uses_the_checked_session(self):
        result = LOOP.attach_and_configure(self.root, port(), self.programmer, self.root,
                                           expected=LOOP.PROGRAMMER_SHA256)
        self.assertEqual(result['mode'], 'sahara-upload')
        self.assertTrue(result['ufs_ack'])

    def test_detect_resident_programmer(self):
        self.attach, self.rc = DIRECT, 1
        result = self.start(port(location='1-2.2:1.0'))
        self.assertEqual(result['mode'], 'firehose-direct')
        self.assertIsNone(result['uploaded_programmer_sha256'])
        self.assertEqual(self.runner.call_count, 2)
        self.assertEqual((self.root / 'attach/session.log').read_bytes(), DIRECT)

    def test_no_retry_for_generic_sahara_failure(self):
        self.attach, self.rc = WAIT + b'Sahara protocol error', 1
        with self.assertRaisesRegex(RuntimeError, 'failed rc=1'):
            self.start()
        self.assertEqual(self.runner.call_count, 1)

    def test_incomplete_upload_is_not_success(self):
        self.attach = UPLOAD.split(b'Sahara protocol completed')[0]
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            self.start()
        self.assertEqual(self.runner.call_count, 1)

    def test_timeout_even_with_direct_marker_stops(self):
        self.attach, self.rc = DIRECT, None
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.start()
        self.assertEqual(self.runner.call_count, 1)

    def test_mixed_or_incomplete_mode_detection(self):
        for item in (UPLOAD + DIRECT, DIRECT + b'[portstatus]sahara\r\n',
                     DIRECT + b'SAHARA_HELLO_RESPONSE', DIRECT + b'SAHARA_READ_DATA',
                     DIRECT.replace(b'[portstatus]firehose', b''),
                     DIRECT.replace(b'FIREHOSE MODE DETECTED.', b'')):
            with self.subTest(item=item):
                self.assertFalse(session.resident_firehose(item))

    def test_missing_or_negative_ack(self):
        for item in (b'', CONFIG, TRACE.replace(b'UFS', b'eMMC'), TRACE.replace(b'ACK', b'NAK'),
                     TRACE + TRACE, TRACE.split(b'DEBUG')[0]):
            with self.subTest(item=item), self.assertRaises(RuntimeError):
                session.verify_ufs(item)

    def test_configure_failure_does_not_retry(self):
        self.configure = b'ERROR: There is a chance your target is in SAHARA mode!!'
        with self.assertRaisesRegex(RuntimeError, 'fh_loader.exe failed'):
            self.start()
        self.assertEqual(self.runner.call_count, 2)

    def test_wrong_programmer(self):
        self.programmer.write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
            self.start()
        self.runner.assert_not_called()

    def test_wrong_usb_or_multiple_devices(self):
        with self.assertRaises(RuntimeError):
            self.start(port(location='1-2.3'))
        self.ports.return_value = [port(), port('COM11')]
        with self.assertRaises(RuntimeError):
            self.start()
        self.runner.assert_not_called()

    def test_device_changes_after_detection(self):
        self.attach, self.rc = DIRECT, 1
        self.ports.side_effect = [[port()], [port('COM11')]]
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.start()
        self.assertEqual(self.runner.call_count, 1)

    def test_disconnection_after_configure(self):
        self.ports.side_effect = [[port()], [port()], []]
        with self.assertRaisesRegex(RuntimeError, 'disappeared'):
            self.start()
        self.assertEqual(self.runner.call_count, 2)

    def test_never_reuse_old_session(self):
        old = self.root / 'attach'
        old.mkdir()
        (old / 'session.log').write_bytes(DIRECT)
        with self.assertRaises(FileExistsError):
            self.start()
        self.runner.assert_not_called()


if __name__ == '__main__':
    unittest.main()
