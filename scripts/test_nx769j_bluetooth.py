# SPDX-License-Identifier: BSD-2-Clause-Patent
"""NX769J Bluetooth firmware inventory and optional QcaBluetooth replay."""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import nx769j_bluetooth as bt
else:
    import nx769j_bluetooth as bt


def tlv(kind, payload):
    return bytes([kind]) + len(payload).to_bytes(3, 'little') + payload


def tag(key, size):
    return struct.pack('<HHII', key, size, 0, 0) + bytes(size)


class BluetoothFirmware(unittest.TestCase):
    def test_publish_retries_transient_lock_only(self):
        root, output = Mock(), Mock()
        output.exists.return_value = output.is_symlink.return_value = False
        busy = PermissionError()
        busy.winerror = 5
        root.rename.side_effect = [busy, None]
        with patch.object(bt.time, 'sleep') as sleep:
            bt.publish_stage(root, output)
            sleep.assert_called_once()
            root.rename.side_effect = [busy]
            output.exists.side_effect = [False, True]
            with self.assertRaises(FileExistsError):
                bt.publish_stage(root, output)
            self.assertEqual(root.rename.call_count, 3)
            output.exists.side_effect = None
            root.rename.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                bt.publish_stage(root, output)
            self.assertEqual(root.rename.call_count, 4)

    def test_request(self):
        for suffix, expected in [('0204', '204'), ('0205', '205'), ('104', '104'), ('0c', '0c')]:
            self.assertEqual(bt.request_name('hmtnv20.b' + suffix), 'qca/hmtnv20.b' + expected)
        for name in ('../hmtnv20.bin', 'hmtnv20.bffff', 'hmtnv20.b00', 'hmtnv20.b12345',
                     'hmtnv20.b1', 'hmtnv21.bin', 'hmtnv20.bin.b204', 'hmtbtfw10.tlv\n'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bt.request_name(name)

    def test_policy(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'policy'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(root / 'package/tests/BluetoothPolicy.c'),
                            str(root / 'package/BluetoothFirmware.c'), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=5)

    def test_tag_boundaries(self):
        tags = tag(2, 6) + tag(17, 6) + tag(27, 12)
        bt.check_tlv('hmtnv20.bin', tlv(2, tags))
        for data in (b'', tlv(1, tags), tlv(2, tags)[:-1], tlv(2, tags[:-1]), tlv(2, tags[18:]),
                     tlv(2, tags + tag(17, 6)), tlv(2, tag(2, 5) + tags[18:]), tlv(2, tags + b'\0')):
            with self.assertRaises(ValueError):
                bt.check_tlv('hmtnv20.bin', data)
        for payload in (bytes(23), bytes(10) + b'\x04' + bytes(13)):
            with self.assertRaises(ValueError):
                bt.check_tlv('hmtbtfw20.tlv', tlv(1, payload))

    def test_ambiguous_board(self):
        nvm = tlv(2, tag(2, 6) + tag(17, 6) + tag(27, 12))
        files = {'hmtbtfw20.ver': b'test\n', 'hmtnv20.b0204': nvm, 'hmtnv20.b204': nvm}
        profile = {'20': dict(version='test', files={}, board_files=2)}
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            bt.inventory(files, profile)

    def test_board_digest(self):
        nvm = tlv(2, tag(2, 6) + tag(17, 6) + tag(27, 12))
        boards = {'hmtnv20.b0205': nvm, 'hmtnv20.b0204': nvm}
        pins = {'20': dict(version='test', files={}, board_files=2,
                           boards_sha256=bt.board_digest(boards, reversed(boards)))}
        files = {'hmtbtfw20.ver': b'test\n', **boards}
        self.assertEqual(len(bt.inventory(files, pins)), 2)
        for name, data in [('hmtnv20.b0206', nvm), ('hmtnv20.b204', nvm),
                           ('hmtnv20.b0204', nvm[:-1] + b'\x01')]:
            changed = files.copy()
            changed.pop('hmtnv20.b0204')
            changed[name] = data
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Board NVM digest'):
                bt.inventory(changed, pins)

    def test_reject_unpinned_input(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bad.img'
            out = Path(tmp) / 'out'
            for size in (1, 4194304):
                path.write_bytes(bytes(size))
                with self.assertRaisesRegex(ValueError, 'Unrecognized'):
                    bt.stage(path, out)
                self.assertFalse(out.exists())

    def images(self):
        if 'NX769J_FIRMWARE' not in os.environ:
            self.skipTest('set NX769J_FIRMWARE to replay both Bluetooth images')
        root = Path(os.environ['NX769J_FIRMWARE'])
        return [root / subdir / 'bluetooth.img' for subdir in ('Official/9008', 'HyperOS4/Firmware/Firmware')]

    def test_real_images(self):
        with TemporaryDirectory() as tmp:
            for family, image in zip(('official-9008', 'hyperos4'), self.images()):
                before = bt.identity(image.read_bytes())
                out = Path(tmp) / family
                report = bt.stage(image, out)
                self.assertEqual(report['family'], family)
                self.assertFalse(report['hardware_verified'])
                self.assertEqual(len(report['requests']), 58)
                self.assertEqual(report['requests']['qca/hmtnv20.b204']['file'], 'hmtnv20.b0204')
                for entry in report['requests'].values():
                    raw = (out / 'firmware/qca' / entry['file']).read_bytes()
                    self.assertEqual(entry, {'file': entry['file'], **bt.identity(raw)})
                with self.assertRaises(FileExistsError):
                    bt.stage(image, out)
                self.assertEqual(before, bt.identity(image.read_bytes()))

    def test_locked_qca(self):
        compiler = shutil.which('clang') or shutil.which('gcc') or shutil.which('cc')
        if 'QCA_BLUETOOTH_SOURCE' not in os.environ or not compiler:
            self.skipTest('set QCA_BLUETOOTH_SOURCE with prepared Linux sources and a C compiler')
        qca = Path(os.environ['QCA_BLUETOOTH_SOURCE'])
        lock = json.loads((qca / 'tools/source-lock.json').read_bytes())
        for source, digest in lock['files'].items():
            self.assertEqual(bt.sha256((qca / 'out/linux' / Path(source).name).read_bytes()).hexdigest(), digest)
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'replay'
            source = Path(__file__).resolve().parents[1] / 'package/tests/BluetoothFirmware.c'
            firmware = Path(__file__).resolve().parents[1] / 'package/BluetoothFirmware.c'
            flags = ['-std=c11', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                     '-Wno-unused-parameter', '-Wno-sign-compare']
            if Path(compiler).name.startswith('clang'):
                flags.append('-fsanitize=address,undefined')
            else:
                flags.append('-Wno-misleading-indentation')
            subprocess.run([compiler, *flags,
                            *['-I' + str(qca / part) for part in ('include', 'src', 'shim', 'out/linux')],
                            str(source), str(firmware), str(qca / 'src/qbt_core.c'),
                            str(qca / 'src/qbt_linux.c'), '-o', str(exe)],
                           check=True)
            for i, image in enumerate(self.images()):
                out = Path(tmp) / str(i)
                report = bt.stage(image, out)
                args = [item for key, entry in report['requests'].items()
                        for item in (key, (out / 'firmware/qca' / entry['file']).as_posix())]
                result = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assertIn('Validated 58 firmware requests', result.stdout)


if __name__ == '__main__':
    unittest.main()
