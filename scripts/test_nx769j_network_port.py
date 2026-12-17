# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host qualification tests for the staged NX769J network port."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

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
        self.assertEqual(set(source), {'ath12k', 'qca_bluetooth', 'qcom_dwc3'})
        for row in source.values():
            self.assertIn('present', row)
            self.assertEqual(row['files'], len([p for p in (ROOT / row['path']).rglob('*') if p.is_file()])
                             if row['present'] else 0)
            if row['present']:
                self.assertTrue(row['identity_ok'], row['path'])
                self.assertEqual(len(row['commit']), 40)
                expected = next(pin['tree_sha256'] for pin in port.SOURCE_PINS.values()
                                if pin['path'] == row['path'])
                self.assertEqual(row['tree_sha256'], expected)


if __name__ == '__main__':
    unittest.main()
