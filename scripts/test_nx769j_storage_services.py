#!/usr/bin/env python3
"""Host checks for the NX769J Settings storage service path."""
import importlib.util
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts/patch-launchd-device-tree.py'
spec = importlib.util.spec_from_file_location('launchd_device_tree', SCRIPT)
launchd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launchd)


class LaunchdDeviceTreeTests(unittest.TestCase):
    def test_removes_only_selected_gate(self):
        table = {'LaunchDaemons': {
            'space.plist': {'Label': 'com.apple.spaceattributiond', '_LimitLoadToDeviceTree': ['filesystems:e-apfs'], 'Keep': 1},
            'wifi.plist': {'Label': 'com.apple.wifid', '_LimitLoadToDeviceTree': ['wlan']},
        }, 'Other': {'unchanged': True}}
        patched, changed = launchd.patch(table, ['com.apple.spaceattributiond'])
        self.assertEqual(changed, ['space.plist'])
        self.assertNotIn('_LimitLoadToDeviceTree', patched['LaunchDaemons']['space.plist'])
        self.assertEqual(patched['LaunchDaemons']['space.plist']['Keep'], 1)
        self.assertEqual(patched['LaunchDaemons']['wifi.plist']['_LimitLoadToDeviceTree'], ['wlan'])
        self.assertEqual(patched['Other'], table['Other'])
        self.assertIn('_LimitLoadToDeviceTree', table['LaunchDaemons']['space.plist'])

    def test_cli_writes_a_binary_cache(self):
        table = {'LaunchDaemons': {
            'space.plist': {'Label': 'com.apple.spaceattributiond', '_LimitLoadToDeviceTree': ['filesystems:e-apfs']},
        }}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'launchd.plist'
            output = Path(directory) / 'patched.plist'
            source.write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), str(output),
                                     'com.apple.spaceattributiond'], check=True, capture_output=True, text=True)
            self.assertIn('space.plist', result.stdout)
            patched = plistlib.loads(output.read_bytes())
            self.assertNotIn('_LimitLoadToDeviceTree', patched['LaunchDaemons']['space.plist'])

    def test_missing_or_duplicate_jobs_fail(self):
        with self.assertRaisesRegex(ValueError, 'expected one launchd job'):
            launchd.patch({'LaunchDaemons': {}}, ['com.apple.spaceattributiond'])
        duplicate = {'LaunchDaemons': {
            'one': {'Label': 'com.apple.spaceattributiond', '_LimitLoadToDeviceTree': []},
            'two': {'Label': 'com.apple.spaceattributiond', '_LimitLoadToDeviceTree': []},
        }}
        with self.assertRaisesRegex(ValueError, 'found 2'):
            launchd.patch(duplicate, ['com.apple.spaceattributiond'])


class RepositoryContractTests(unittest.TestCase):
    def test_board_requests_space_attribution_gate_removal(self):
        board = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf-8'))
        self.assertEqual(board['payload']['runtime']['launchd_job_device_tree'],
                         ['com.apple.spaceattributiond'])
        self.assertNotIn('e-apfs', (ROOT / 'dts/nx769j.dts').read_text(encoding='utf-8'))

    def test_storage_driver_marks_block_devices_internal_before_publish(self):
        source = (ROOT / 'package/storage/Nx769jRootMedia.h').read_text(encoding='utf-8')
        for required in ('serviceMatching("IOBlockStorageDevice")',
                         '"Protocol Characteristics"',
                         '"Physical Interconnect"',
                         '"Physical Interconnect Location"',
                         '"Apple Fabric"',
                         '"Internal"',
                         'gIOPublishNotification'):
            self.assertIn(required, source)
        install = source.index('nxStorageTraitsInstall();')
        ufs = source.index('IOService *storageDriver = native_ufs_source_create();')
        self.assertLess(install, ufs)

    def test_runtime_patch_targets_space_attribution_only(self):
        patch = (ROOT / 'unixnu-patches/0004-runtime-launchd-device-tree.patch').read_text(encoding='utf-8')
        self.assertIn('job_device_tree', patch)
        self.assertIn("del matches[0]['_LimitLoadToDeviceTree']", patch)
        self.assertIn("script('addon-add-dir.py', addon, candidate, 'xpc', cache.parent)", patch)
        self.assertNotIn('com.apple.wifid', patch)


if __name__ == '__main__':
    unittest.main(verbosity=2)
