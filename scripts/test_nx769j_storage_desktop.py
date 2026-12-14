"""Host checks for the volatile iOS 27 SpringBoard fixture."""
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch

seed = runpy.run_path(str(Path(__file__).with_name('build-nx769j-storage-desktop.py')))


class DesktopSeedTest(unittest.TestCase):
    def test_reject_unknown_input_and_existing_output_before_attach(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            base, output = path / 'seed', path / 'out'
            base.write_bytes(bytes(1155184))
            with self.assertRaisesRegex(ValueError, 'original NX769J'):
                seed['build'](path, base, output)
            self.assertFalse(output.exists())
            output.write_bytes(b'previous')
            with self.assertRaises(FileExistsError):
                seed['build'](path, base, output)
            self.assertEqual(output.read_bytes(), b'previous')

    def test_reject_wrong_volume_before_touching_preferences(self):
        valid = dict(VolumeName='OwnerData', VolumeUUID=seed['VOLUME'], Writable=True)
        for bad in (dict(VolumeName='Data'), dict(VolumeUUID='unknown'), dict(Writable=False),
                    dict(APFSVolumeRoles=['Data'])):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'roleless'):
                seed['preferences'](None, {**valid, **bad}, write=True)

    def test_preferences_match_ram_build(self):
        values = seed['PROFILE']
        self.assertTrue(values['com.apple.purplebuddy']['SetupFinishedAllSteps'])
        self.assertTrue(values['com.apple.purplebuddy']['SetupDone'])
        self.assertTrue(values['com.apple.springboard']['SBDisableAutoDim'])
        self.assertNotIn('BKNoWatchdogs', values['com.apple.springboard'])
        migration = values['com.apple.migration']
        self.assertEqual(migration['LastSystemVersion'], '24A446')
        self.assertEqual(migration['DMUserDataDisposition']['buildVersion'], '24A446')

    def test_lite_policy_is_opt_in_and_preserves_ui(self):
        for write in (True, False):
            volume = dict(VolumeName='OwnerData', VolumeUUID=seed['VOLUME'], Writable=write)
            with patch.dict(seed['preferences'].__globals__) as namespace:
                install = namespace['install'] = Mock()
                seed['preferences'](None, volume, write=write)
                self.assertEqual(install.call_count, 4)
                install.reset_mock()
                seed['preferences'](None, volume, write=write, lite=True)
                args = install.call_args.args
                self.assertEqual(install.call_count, 5)
                self.assertEqual(args[1:3], ('db/com.apple.xpc.launchd', 'disabled.plist'))
                self.assertEqual(args[4:], (0, 0o644, seed['plistlib'].FMT_XML, write))
                self.assertEqual(len(args[3]), 16)
                self.assertTrue(args[3]['com.apple.locationd'])
                self.assertTrue(all(v is True for v in args[3].values()))
                for name in ('thermalmonitord', 'watchdogd', 'iconservicesagent', 'lsd',
                             'installd', 'backboardd', 'SpringBoard', 'PosterBoard'):
                    self.assertNotIn('com.apple.' + name, args[3])
