"""R87 wire-contract and actual C stream regressions. No handset access."""
from pathlib import Path
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

if __package__:
    from . import nx769j_hot as hot
else:
    import nx769j_hot as hot


def response(seq, payload=b'', status=0):
    return struct.pack('<4s4I', b'HOTR', status, seq, len(payload), zlib.crc32(payload)) + payload


class Wire:
    """Serial peer with fragmented I/O and an independently framed reply."""
    def __init__(self, reply=b'', write_limit=7, read_limit=3):
        self.incoming = bytearray(reply)
        self.sent = bytearray()
        self.write_limit = write_limit
        self.read_limit = read_limit

    def write(self, data):
        n = min(len(data), self.write_limit)
        self.sent.extend(data[:n])
        return n

    def read(self, size):
        n = min(size, self.read_limit)
        data = bytes(self.incoming[:n])
        del self.incoming[:n]
        return data


class Board(Wire):
    """A peer exercising capability gating and applied-vs-accepted semantics."""
    def __init__(self, legacy=False, acknowledge=True):
        super().__init__(write_limit=13, read_limit=11)
        self.pending = bytearray()
        self.ops = []
        self.legacy = legacy
        self.acknowledge = acknowledge
        self.applied = 0
        self.value = 0
        self.upload = bytearray()

    def write(self, data):
        n = super().write(data)
        self.pending.extend(data[:n])
        if len(self.pending) < 20:
            return n
        magic, op, seq, length, crc = struct.unpack('<4s4I', self.pending[:20])
        total = 20 + length
        wire_size = total + (total % 64 == 0)
        if len(self.pending) < wire_size:
            return n
        assert magic == b'HOT1'
        payload = bytes(self.pending[20:total])
        assert zlib.crc32(payload) == crc
        if wire_size != total:
            assert self.pending[total] == 0
        del self.pending[:wire_size]
        self.ops.append((op, seq, payload))
        result, status = b'', 0
        if op == 0x7692:
            status = 45 if self.legacy else 0
            result = struct.pack('<4I', 0x76900001 if self.legacy else 0x76900002,
                                 1, 524288, 4096)
        elif op in (1, 0x7690):
            result = struct.pack('<4I', 0x76900001, 1, self.applied, self.value)
        elif op == 2:
            assert payload == struct.pack('<IQ', 0, 4) + b'nx769j/ui.profile\0'
            self.upload.clear()
        elif op == 3:
            self.upload.extend(payload)
            result = struct.pack('<I', len(self.upload))
        elif op == 4:
            assert len(self.upload) == 4
            assert payload == struct.pack('<I', zlib.crc32(self.upload))
            if self.acknowledge:
                self.applied, self.value = seq, struct.unpack('<I', self.upload)[0]
        elif op == 5:
            assert payload == struct.pack('<QI', 0, 4) + b'nx769j/ui.profile\0'
            result = struct.pack('<QI', 4, self.value)
        elif op == 11:
            assert payload == bytes(i & 255 for i in range(len(payload)))
            result = struct.pack('<I', len(payload))
        elif op == 12:
            count, = struct.unpack('<I', payload)
            result = bytes(i & 255 for i in range(count))
        else:
            raise AssertionError(f'unexpected op {op}')
        self.incoming.extend(response(seq, result, status))
        return n


class HostStreamTests(unittest.TestCase):
    def test_partial_writes_and_fragmented_large_reply(self):
        data = bytes(range(256)) * 33
        link = Wire(response(42, data))
        self.assertEqual(hot.exchange(link, 12, 42, b'\x00\x21\x00\x00'), data)
        self.assertEqual(link.sent[:20], struct.pack('<4s4I', b'HOT1', 12, 42, 4,
                                                    zlib.crc32(b'\x00\x21\x00\x00')))

    def test_exact_packet_request_adds_one_terminator(self):
        payload = bytes(i & 255 for i in range(492))
        link = Wire(response(7, b'ok'))
        self.assertEqual(hot.exchange(link, 11, 7, payload), b'ok')
        self.assertEqual(len(link.sent), 513)
        self.assertEqual(link.sent[-1], 0)
        self.assertEqual(link.sent[20:512], payload)

    def test_full_speed_request_also_ends_with_a_short_packet(self):
        for count in (44, 108):
            payload = bytes(i & 255 for i in range(count))
            link = Wire(response(7))
            hot.exchange(link, 11, 7, payload)
            self.assertEqual(len(link.sent), 21 + count)
            self.assertEqual(link.sent[-1], 0)

    def test_corrupt_and_stale_replies_are_rejected(self):
        good = response(9, b'data')
        for reply in (response(10, b'data'), b'FAIL' + good[4:], good[:-1] + b'X'):
            with self.subTest(reply=reply):
                with self.assertRaises((ValueError, OSError)):
                    hot.exchange(Wire(reply), 1, 9)

    def test_unbounded_lengths_rejected_before_payload_io(self):
        link = Wire()
        with self.assertRaises(ValueError):
            hot.exchange(link, 11, 1, b'x' * 524289)
        self.assertEqual(link.sent, b'')
        oversized = struct.pack('<4s4I', b'HOTR', 0, 1, 524289, 0)
        with self.assertRaises((ValueError, OSError)):
            hot.exchange(Wire(oversized), 1, 1)

    def test_short_reply_and_zero_write_time_out(self):
        with self.assertRaises((TimeoutError, OSError)):
            hot.exchange(Wire(response(1, b'data')[:-1]), 1, 1, timeout=0.01)
        with self.assertRaises((TimeoutError, OSError)):
            hot.exchange(Wire(write_limit=0), 1, 1, timeout=0.01)

    def test_legacy_board_never_receives_stream_payload(self):
        for operation in (lambda b: hot.put_profile(b, 'hold'), hot.get_profile,
                          lambda b: hot.benchmark(b, 'rx', 4096)):
            board = Board(legacy=True)
            with self.assertRaises((RuntimeError, ValueError, OSError)):
                operation(board)
            self.assertEqual([op for op, _, _ in board.ops], [0x7692])

    def test_put_requires_applied_finish_sequence(self):
        board = Board()
        with patch.object(hot.time, 'sleep'):
            result = hot.put_profile(board, 'hold')
        finish_seq = next(seq for op, seq, _ in board.ops if op == 4)
        self.assertEqual(result['applied'], finish_seq)
        self.assertEqual(result['profile'], 'hold')
        self.assertEqual(result['applied'], board.applied)
        self.assertEqual(hot.get_profile(board)['profile'], 'hold')

    def test_transport_finish_without_xnu_ack_is_failure(self):
        board = Board(acknowledge=False)
        with patch.object(hot.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                hot.put_profile(board, 'hold')
        self.assertEqual(board.value, 0)

    def test_finish_sequence_cannot_reuse_an_old_ack(self):
        board = Board()
        # CAPS=100, initial STATUS=101, proposed FINISH=104.
        board.applied = 104
        with patch.object(hot, '_sequence', return_value=100), patch.object(hot.time, 'sleep'):
            result = hot.put_profile(board, 'base')
        self.assertNotEqual(result['applied'], 104)
        self.assertEqual(result['applied'], board.applied)

    def test_get_disagrees_with_status(self):
        class Inconsistent(Board):
            def write(self, data):
                n = super().write(data)
                if self.ops and self.ops[-1][0] == 5 and self.incoming:
                    _, seq, _ = self.ops[-1]
                    self.incoming[:] = response(seq, struct.pack('<QI', 4, 4))
                return n
        with self.assertRaises(ValueError):
            hot.get_profile(Inconsistent())

    def test_capabilities_reject_unexpected_board_contract(self):
        for data in (struct.pack('<4I', 0x76900002, 1, 524288, 512),
                     struct.pack('<4I', 0x76900002, 2, 524288, 4096),
                     struct.pack('<4I', 0x78900002, 1, 524288, 4096)):
            with self.subTest(data=data), patch.object(hot, '_sequence', return_value=2):
                with self.assertRaises(ValueError):
                    hot.capabilities(Wire(response(2, data)))

    def test_stream_cli_requires_explicit_opt_in_before_device_access(self):
        script = Path(__file__).with_name('nx769j_hot.py')
        for args in (['bench-rx'], ['bench-tx'], ['get-profile'], ['put-profile', 'base']):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, '-B', str(script), *args],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertIn('requires --stream', result.stderr)

    def test_both_benchmark_directions_verify_boundary_sizes(self):
        for size in (1, 44, 108, 492, 512, 4076, 4095, 4096, 4097,
                     8193, 65516, 262144, 524268, 524288):
            for direction in ('rx', 'tx'):
                with self.subTest(size=size, direction=direction):
                    result = hot.benchmark(Board(), direction, size)
                    self.assertEqual(result['bytes'], size)
                    self.assertEqual(result['direction'], direction)
                    self.assertGreaterEqual(result['elapsed_s'], 0)

    def test_corrupt_tx_pattern_fails_even_with_valid_crc(self):
        class WrongPattern(Board):
            def write(self, data):
                n = super().write(data)
                if self.ops and self.ops[-1][0] == 12 and self.incoming:
                    _, seq, _ = self.ops[-1]
                    self.incoming[:] = response(seq, b'X' * 512)
                return n
        with self.assertRaises((ValueError, OSError)):
            hot.benchmark(WrongPattern(), 'tx', 512)


@unittest.skipUnless(shutil.which('cc'), 'requires a host C compiler')
class NativeStreamTests(unittest.TestCase):
    def run_fixture(self, sanitize):
        root = Path(__file__).resolve().parents[1]
        cc = shutil.which('cc')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'hot-stream'
            flags = ['-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-g'] if sanitize else []
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-DNX769J_DUAL_CDC=1', '-Ipackage/usb', *flags,
                            'package/usb/Dwc3.c', 'package/tests/Nx769jHotStream.c',
                            '-o', str(exe)], cwd=root, check=True, timeout=60)
            subprocess.run([str(exe)], check=True, timeout=30,
                           env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=1:halt_on_error=1',
                                'UBSAN_OPTIONS': 'halt_on_error=1'})

    def test_actual_parser(self):
        self.run_fixture(False)

    def test_actual_parser_with_sanitizers(self):
        self.run_fixture(True)


if __name__ == '__main__':
    unittest.main()
