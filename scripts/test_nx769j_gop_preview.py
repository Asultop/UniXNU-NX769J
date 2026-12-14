"""D94AP post-copy preview transport and integrity tests."""
import contextlib
import io
from pathlib import Path
import runpy
import struct
import unittest
import zlib

from nx769j_cdc_boot import BOOT_LEASE
from nx769j_gop_preview import HEIGHT, WIDTH, previews, rgb888


def line(seq=1, copy=4, y=0, color=0xf800):
    raw = struct.pack('<H', color) * WIDTH
    crc = zlib.crc32(struct.pack('<III', seq, copy, y) + raw)
    return f'\nNX769J FB {seq} {copy} {y} {crc:08x} {raw.hex()}\n'.encode()


class PreviewTests(unittest.TestCase):
    def test_ack_mid_row_and_duplicates(self):
        rows = b''.join(line(y=i) for i in reversed(range(HEIGHT))) + line()
        raw = BOOT_LEASE + rows[:97] + b'\r\nNX769J WD ACK a0b1c2d3\r\n' + rows[97:]
        self.assertEqual(list(previews(raw)), [(1, 4, b'\x00\xf8' * WIDTH * HEIGHT)])
        self.assertEqual(rgb888(bytes.fromhex('00f8e0071f00')), bytes.fromhex('ff000000ff000000ff'))

    def test_rejects_mixed_frames_bad_pixels_and_bad_metadata(self):
        for invalid in (line(copy=5), line(color=1), line(y=HEIGHT), line().replace(b' 4 ', b' 3 ', 1),
                        line()[:-3] + b'00\n', line()[:-2] + b'\n', BOOT_LEASE):
            with self.assertRaises(ValueError):
                list(previews(BOOT_LEASE + line() + invalid))
        with self.assertRaises(ValueError):
            list(previews(line()))

    def test_incomplete_frame_not_published(self):
        raw = BOOT_LEASE + line() + b''.join(line(seq=2, copy=7, y=i) for i in range(HEIGHT))
        with contextlib.redirect_stdout(io.StringIO()):
            complete = list(previews(raw))
        self.assertEqual([(seq, copy) for seq, copy, _ in complete], [(2, 7)])


class ObserverMilestoneTests(unittest.TestCase):
    verdicts = staticmethod(runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts'])
    ready = b'interface=1 driver=1 registered=1 active=1\n'

    def rows(self, body):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            rows = self.verdicts(BOOT_LEASE + body)
        self.assertEqual(output.getvalue(), '')
        return {name: state for name, state, detail in rows}

    def test_observer_uses_embedded_frames_not_the_legacy_sidecar(self):
        frame = b''.join(line(y=y) for y in range(HEIGHT))
        ack = b'\r\nNX769J WD ACK 01234567\r\n'
        rows = self.rows(frame[:91] + ack + frame[91:])
        self.assertEqual(rows['cdc frames'], 'PASS')
        self.assertEqual((rows['power gauge'], rows['GPU']), ('INFO', 'INFO'))
        self.assertNotIn('gauge scan', rows)
        self.assertEqual(self.rows(line())['cdc frames'], 'PARTIAL')
        self.assertEqual(self.rows(frame + line(seq=2))['cdc frames'], 'PARTIAL')
        self.assertEqual(self.rows(frame[:-3] + b'00\n')['cdc frames'], 'FAIL')
        self.assertEqual(self.rows(frame + BOOT_LEASE), {'first light': 'FAIL'})

    def test_touch_requires_its_own_driver_and_actual_activity(self):
        keys = b'NX769J HID ' + self.ready
        touch = b'NX769J HID touch ' + self.ready
        chip = (b'NX769J TOUCH chip BERLIN patch 9916R...\n'
                b'NX769J TOUCH ic info 177 bytes: drv 18 sen 40, touch data 0x10308\n'
                b'NX769J TOUCH running: irq level 1\n')
        polls = b'NX769J TOUCH polls 5000 frames 5 contacts 2 downs 1 bad 0/0 resets 0 last 12,23 irq 1\n'
        report = b'NX769J HID report=3 contacts=1 status=0x0 accepted=1 refused=0\n'
        rows = self.rows(keys + chip + polls + report + touch)
        self.assertEqual((rows['HID keys'], rows['HID touch'], rows['Goodix polling']), ('PASS',) * 3)
        self.assertEqual(rows['touch reports'], 'PARTIAL')
        base = keys + chip + touch + polls
        self.assertEqual(self.rows(base + report)['touch reports'], 'PASS')
        for bad in (base.replace(touch, b''), base.replace(b'downs 1', b'downs 0'), base.replace(b'9916R', b'other'),
                    base + touch.replace(b'active=1', b'active=0')):
            self.assertEqual(self.rows(bad + report)['touch reports'], 'PARTIAL')
        self.assertEqual(self.rows(base + report.replace(b'refused=0', b'refused=1'))['touch reports'], 'PARTIAL')

    def test_direct_key_callbacks_need_genuine_pairs_after_registration(self):
        driver = b'NX769J HID ' + self.ready
        edges = b''.join(f'NX769J KEYS {name} {edge} ts {2*i+j+1} callback yes\n'.encode()
                         for i, name in enumerate(('power', 'volume up', 'volume down'))
                         for j, edge in enumerate(('down', 'up')))
        self.assertEqual(self.rows(driver + edges + edges)['side keys'], 'PASS')
        self.assertEqual(self.rows(edges + driver)['side keys'], 'PARTIAL')
        for bad in (edges.replace(b'power up', b'recovery power up'), edges.replace(b'yes', b'no', 1)):
            self.assertEqual(self.rows(driver + bad)['side keys'], 'PARTIAL')
        self.assertEqual(self.rows(driver + edges + b'NX769J KEYS parked after 8 faults\n')['side keys'], 'FAIL')

    def test_copy_is_not_a_verified_preview(self):
        counters = b'NX769J GOP totals swaps=3 refused=0 copies=3 retired=3 blanks=0 errors=0\n'
        rows = self.rows(counters)
        self.assertEqual((rows['GOP transfers'], rows['cdc frames']), ('PASS', 'PARTIAL'))
        self.assertEqual(self.rows(counters.replace(b'errors=0', b'errors=1'))['GOP transfers'], 'FAIL')
        self.assertEqual(self.rows(counters.replace(b'copies=3', b'copies=0'))['GOP transfers'], 'PARTIAL')
