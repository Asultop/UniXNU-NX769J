from contextlib import redirect_stdout
from io import StringIO
import importlib.util
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def port(name, identity, location='1-2'):
    return SimpleNamespace(device=name, vid=identity[0], pid=identity[1], location=location,
                           serial_number='NX769J-20F66' if identity[0] == 0x1209 else None)


@unittest.skipUnless(importlib.util.find_spec('serial'), 'pyserial is required for CDC control')
class RequestEdlTest(unittest.TestCase):
    def setUp(self):
        self.api = runpy.run_path(str(Path(__file__).with_name('request-nx769j-edl.py')))
        self.cdc = port('COM7', self.api['CDC'])
        self.edl = port('COM6', self.api['EDL'])

    def run_exchange(self, inventories, response=b'', writes=None):
        responses = [b'console\r\nNX769J EDL READY 01234', b'56789abcdef\r\n']
        responses.extend(response if isinstance(response, list) else [response])
        class Link:
            in_waiting = 128
            def __init__(self, **kwargs): pass
            def open(self): pass
            def close(self): pass
            def read(self, count): return responses.pop(0) if responses else b''
            def write(self, data):
                if writes is not None: writes.append(data)
                return len(data)
        with patch.object(self.api['serial'], 'Serial', Link), \
             patch.object(self.api['list_ports'], 'comports', side_effect=inventories):
            self.api['request_edl'](timeout=1)

    def test_24a446_console(self):
        self.cdc.serial_number = 'NX769J-24A446'
        self.run_exchange([[self.cdc], [self.cdc], [self.edl]])

    def test_new_edl_after_detach(self):
        writes = []
        self.run_exchange([[self.cdc], [self.cdc], [self.edl]], writes=writes)
        self.assertEqual(writes, [b'NX769J EDL PREPARE\n', b'NX769J EDL GO 0123456789abcdef\n'])

    def test_foreign_or_existing_edl_does_not_mask_device_error(self):
        foreign = port('COM8', self.api['EDL'], '1-5')
        with self.assertRaisesRegex(RuntimeError, 'SCM SET'):
            self.run_exchange([[self.cdc, self.edl], [foreign, self.edl]], b'\r\nNX769J EDL ERROR SCM SET\r\n')

    def test_missing_console_location_stops_before_open(self):
        self.cdc.location = None
        with self.assertRaisesRegex(RuntimeError, 'USB location'):
            self.run_exchange([[self.cdc]])

    def test_unknown_or_different_edl_location_does_not_confirm_reset(self):
        for location in (None, '1-5'):
            with self.subTest(location=location):
                self.edl.location = location
                with self.assertRaisesRegex(RuntimeError, 'PSCI RESET RETURNED'):
                    self.run_exchange([[self.cdc], [self.edl]], [
                        b'\r\nNX769J EDL REQUESTED\r\n',
                        b'\r\nNX769J EDL ERROR PSCI RESET RETURNED\r\n',
                    ])

    def test_console_reattachment_after_reset(self):
        writes = []
        with self.assertRaisesRegex(RuntimeError, 'console reappeared at USB 1-2'):
            self.run_exchange([[self.cdc], [self.cdc], [], [self.cdc]],
                              b'\r\nNX769J EDL REQUESTED\r\n', writes)
        self.assertEqual(len(writes), 2)

    def test_fragmented_call_is_logged_before_reattachment(self):
        output = StringIO()
        def inventories():
            yield [self.cdc]
            # On Windows the next inventory can take until the console is gone.
            self.assertIn('CALL 0000000084000009', output.getvalue())
            yield [self.edl]
        with redirect_stdout(output):
            self.run_exchange(inventories(), [
                b'\r\nNX769J EDL SMC 00000000c4000012 00000000ffffffff\r\nNX769J EDL CA',
                b'LL 0000000084000009 0000000000000000\r\n',
            ])
        lines = output.getvalue().splitlines()
        self.assertEqual(lines[1:3], ['SMC 00000000c4000012 returned 00000000ffffffff',
                                      'CALL 0000000084000009 arg1 0000000000000000'])

    def test_edl_cannot_be_used_as_sender(self):
        with self.assertRaisesRegex(RuntimeError, 'Expected one'):
            self.run_exchange([[self.edl]])
