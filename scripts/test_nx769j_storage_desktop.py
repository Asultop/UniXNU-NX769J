"""Host checks for the volatile iOS 27 SpringBoard fixture."""
from pathlib import Path
import runpy
import tempfile
import unittest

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
