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
        responses = [b'console\r\nNX769J EDL READY 01234', b'56789abcdef\r\n', response]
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

    def test_new_edl_after_detach(self):
        writes = []
        self.run_exchange([[self.cdc], [self.cdc], [self.edl]], writes=writes)
        self.assertEqual(writes, [b'NX769J EDL PREPARE\n', b'NX769J EDL GO 0123456789abcdef\n'])

    def test_foreign_or_existing_edl_does_not_mask_device_error(self):
        foreign = port('COM8', self.api['EDL'], '1-5')
        with self.assertRaisesRegex(RuntimeError, 'SCM SET'):
            self.run_exchange([[self.cdc, self.edl], [foreign, self.edl]], b'\r\nNX769J EDL ERROR SCM SET\r\n')

    def test_edl_cannot_be_used_as_sender(self):
        with self.assertRaisesRegex(RuntimeError, 'Expected one'):
            self.run_exchange([[self.edl]])
