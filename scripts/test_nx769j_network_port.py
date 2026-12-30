# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host qualification tests for the staged NX769J network port."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_network_port as port
else:
    import nx769j_network_port as port

ROOT = Path(__file__).resolve().parents[1]


class NetworkPortTests(unittest.TestCase):
    def test_expected_board_values(self):
        header = (ROOT / 'package/Nx769jWifiBoard.h').read_text(encoding='utf8')
        for token in ('Base = 0x16b000', 'Gcc = 0x11e000', 'CmdDbBase = 0x81c60000',
                      '{"ldob15", 1800000}', '{"smpi4", 940000}'):
            self.assertIn(token, header)
        self.assertEqual(port.EXPECTED['wifi']['pci_id'], '17cb:1107')
        self.assertEqual(port.EXPECTED['usb']['sid'], 0x40)
        self.assertEqual(port.EXPECTED['modem']['ipa_hw_version'], 0x18)

    def test_reference_digests(self):
        refs = port.check_reference()
        self.assertEqual(set(refs), {'caihong', 'nx789j'})
        for rows in refs.values():
            for row in rows:
                self.assertTrue(row['present'], row['path'])
                self.assertGreater(row['bytes'], 1000)
                self.assertEqual(len(row['sha256']), 64)

    def test_component_abi_contract(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        source = ROOT / 'package/tests/NetworkAbi.c'
        includes = [ROOT / 'drivers/Ath12kWifi/include', ROOT / 'drivers/QcaBluetooth/include']
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'network-abi'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            *(f'-I{p}' for p in includes), str(source), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=5)

    def test_wifi_profile_generation(self):
        dtb = ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb'
        if not dtb.is_file():
            self.skipTest('saved NX769J vendor DTB is not present')
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / 'wifi'
            subprocess.run([sys.executable, str(ROOT / 'scripts/prepare-nx769j-wifi-inputs.py'),
                            str(dtb), '--output', str(output)], check=True,
                           capture_output=True, text=True, timeout=30)
            report = json.loads((output / 'board-inputs.json').read_text(encoding='utf8'))
            self.assertEqual(report['chip'], 'WCN7850')
            self.assertEqual(report['pci_id'], '17cb:1107')
            self.assertEqual(len(report['rails']), 8)
            self.assertEqual(len(report['phy_sequence']), 114)
            self.assertEqual(report['pins'], {
                'wlan_en': 16, 'bt_en': 17, 'sw_ctrl': 18, 'wlan_sw_ctrl': 19,
                'perst': 94, 'clkreq': 95, 'wake': 96,
            })
            profile = (output / 'Nx769jWifiProfile.inc').read_text(encoding='utf8')
            self.assertEqual(profile.count('{"'), 8)
            self.assertEqual(profile.count('{0x'), 114)

    def test_usb_phy_and_abi_build(self):
        dtb = ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb'
        if not dtb.is_file():
            self.skipTest('saved NX769J vendor DTB is not present')
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / 'usb'
            subprocess.run([sys.executable, str(ROOT / 'scripts/build-nx769j-usb.py'),
                            '--output', str(output), '--dtb', str(dtb)], check=True,
                           capture_output=True, text=True, timeout=30)
            report = json.loads((output / 'report.json').read_text(encoding='utf8'))
            self.assertTrue(report['phy']['sequence_match'])
            self.assertEqual(report['phy']['qmp_writes'], 165)
            self.assertEqual(report['phy']['repeater_tuning'], 'none')
            self.assertEqual(report['abi']['xdci']['slots'], 280)
            self.assertEqual(report['abi']['xhci']['slots'], 323)
            for name in ('OriginalUsbXDCIABI.h', 'OriginalUsbXHCIABI.h'):
                text = (output / name).read_text(encoding='utf8')
                self.assertIn('originalPrivate', text)
                self.assertIn('static_assert', text)
        source = (ROOT / 'package/usb/QcomDwc3.cpp').read_text(encoding='utf8')
        self.assertIn('kTcsr = 0x01ff1000', source)
        self.assertIn('qmpInit(false, false)', source)
        self.assertIn('29u * 0x1000u', source)
        self.assertIn('kQcomRepeaterTuneCount', source)
        self.assertNotIn('return retimerInit(reverse) && qmpInit(reverse);', source)

    def test_current_stock_inputs(self):
        dtbs = [
            ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb',
            ROOT / 'out/ufs-r20/twrp/test-rerun/entry-debug2/abl.dtb',
        ]
        images = [
            Path(r'D:\FastBOOT\NX769J\Official\9008\bluetooth.img'),
            Path(r'D:\FastBOOT\NX769J\HyperOS4\Firmware\Firmware\bluetooth.img'),
        ]
        if not all(path.is_file() for path in [*dtbs, *images]):
            self.skipTest('saved NX769J stock inputs are not present')
        report = port.build_report(dtbs, images)
        self.assertEqual(report['status']['device_tree'], 'verified')
        self.assertEqual(report['status']['bluetooth_firmware'], 'verified')
        self.assertFalse(report['hardware_verified'])
        self.assertEqual({row['family'] for row in report['bluetooth_images']},
                         {'official-9008', 'hyperos4'})
        self.assertTrue(all(row['requests'] == 58 for row in report['bluetooth_images']))

    def test_bad_bluetooth_fails_closed(self):
        with TemporaryDirectory() as tmp:
            bad = Path(tmp) / 'bluetooth.img'
            bad.write_bytes(b'not a pinned image')
            report = port.build_report([], [bad])
            self.assertEqual(report['status']['device_tree'], 'failed')
            self.assertEqual(report['status']['bluetooth_firmware'], 'failed')
            self.assertIn('Unrecognized', report['bluetooth_images'][0]['error'])

    def test_implementation_boundaries(self):
        plan = port.IMPLEMENTATION
        self.assertEqual(plan['baseband']['stages'][0], 'mpss-pas')
        self.assertIn('Mav25 ABI', plan['baseband']['nonportable'])
        self.assertIn('locked Linux/FreeBSD/wpa_supplicant inputs', plan['wifi']['blocked_by'])
        self.assertNotIn('NX769J PadWifiProfile equivalent', plan['wifi']['blocked_by'])
        self.assertEqual(plan['bluetooth']['stages'][-1], 'discovery')

    def test_source_inventory_shape(self):
        source = port.source_inventory()
        expected = {'ath12k': (265, 868498), 'qca_bluetooth': (46, 292850), 'qcom_dwc3': (10, 95045)}
        self.assertEqual(set(source), set(expected))
        for name, row in source.items():
            with self.subTest(driver=name):
                self.assertTrue(row['present'])
                self.assertEqual((row['files'], row['bytes']), expected[name])
                self.assertTrue(row['identity_ok'], row['path'])
                self.assertEqual(len(row['commit']), 40)
                self.assertEqual(row['tree_sha256'], port.SOURCE_PINS[name]['tree_sha256'])

    def test_bluetooth_git_manifest(self):
        # Independent of the inventory's traversal, ordering and digest format.
        names = subprocess.check_output(
            ['git', 'ls-tree', '-rz', '--name-only', 'HEAD:drivers/QcaBluetooth'], cwd=ROOT)
        paths = sorted(names.rstrip(b'\0').split(b'\0'))
        self.assertEqual(len(paths), 46)
        manifest = hashlib.sha256()
        for path in paths:
            raw = (ROOT / 'drivers/QcaBluetooth' / path.decode()).read_bytes()
            self.assertNotIn(b'\r', raw, path)
            manifest.update(path + b'\0' + hashlib.sha256(raw).digest())
        self.assertEqual(manifest.hexdigest(),
                         'fa077e8fedd575ff9536b81a01d9b4a7c90b1d3b9ed2ad0abc9dc22319107664')

    def test_inventory_excludes_generated_files_and_links(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'Ath12kWifi'
            source.mkdir()
            # Deliberately different from ASCII and flattened path order.
            entries = [('a/z.h', b'\x00\xff'), ('a.c', b'a\n'), ('Z.c', b'z\n')]
            digest = hashlib.sha256()
            for name, data in entries:
                (source / name).parent.mkdir(exist_ok=True)
                (source / name).write_bytes(data)
                digest.update(struct.pack('>I', len(name)) + name.encode() +
                              struct.pack('>Q', len(data)) + data)
            for subdir in ('out', 'build', 'deps', '.git', '.cache', 'a/__pycache__', 'a/.pytest_cache'):
                (source / subdir).mkdir()
                (source / subdir / 'generated.c').write_bytes(b'ignored')
            (source / 'legacy.pyc').write_bytes(b'ignored')
            (source / 'other.c').symlink_to(source / 'a.c')
            (source / 'linked').symlink_to(source / 'a', target_is_directory=True)
            (source / 'broken').symlink_to(root / 'missing')
            alias = root / 'alias'
            alias.symlink_to(source, target_is_directory=True)
            pins = {name: {'path': name, 'commit': '0' * 40, 'tree_sha256': digest.hexdigest()}
                    for name in ('Ath12kWifi', 'alias', 'absent')}
            with patch.object(port, 'ROOT', root), patch.object(port, 'SOURCE_PINS', pins):
                report = port.source_inventory()
            row = report['Ath12kWifi']
            self.assertTrue(row['identity_ok'])
            self.assertEqual((row['files'], row['bytes']), (3, 6))
            for name in ('alias', 'absent'):
                self.assertFalse(report[name]['present'])
                self.assertFalse(report[name]['identity_ok'])
                self.assertIsNone(report[name]['tree_sha256'])

    def test_tree_identity_refreshes_without_timestamp_change(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            item = root / 'board.c'
            item.write_bytes(b'a\n')
            original = port.tree_identity(root)
            info = item.stat()
            item.write_bytes(b'b\n')
            os.utime(item, ns=(info.st_atime_ns, info.st_mtime_ns))
            self.assertNotEqual(port.tree_identity(root), original)
            item.write_bytes(b'a\r\n')
            self.assertNotEqual(port.tree_identity(root), original)
            item.write_bytes(b'a\n')
            self.assertEqual(port.tree_identity(root), original)
            item.rename(root / 'renamed.c')
            self.assertNotEqual(port.tree_identity(root), original)


if __name__ == '__main__':
    unittest.main()
