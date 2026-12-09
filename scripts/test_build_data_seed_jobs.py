#!/usr/bin/env python3
import importlib.util
import plistlib
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name('build-data-seed.py')
SPEC = importlib.util.spec_from_file_location('build_data_seed', SCRIPT)
SEED = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SEED)


class DisabledJobsTest(unittest.TestCase):
    def test_default_does_not_create_launchd_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            mount = Path(temporary)

            SEED.write_disabled_jobs(mount, [])

            self.assertFalse((mount / SEED.LAUNCHD_DISABLED).exists())

    def test_explicit_jobs_are_written_as_true_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            mount = Path(temporary)
            labels = ['com.apple.watchdogd', 'com.example.test']

            SEED.write_disabled_jobs(mount, labels)

            overrides = plistlib.loads((mount / SEED.LAUNCHD_DISABLED).read_bytes())
            self.assertEqual(overrides, {label: True for label in labels})

    def test_empty_label_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(SystemExit):
                SEED.write_disabled_jobs(Path(temporary), [' '])


if __name__ == '__main__':
    unittest.main()
