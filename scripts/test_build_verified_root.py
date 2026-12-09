#!/usr/bin/env python3
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name('build-verified-root.py')
SPEC = importlib.util.spec_from_file_location('build_verified_root', SCRIPT)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class PolicySourceTest(unittest.TestCase):
    def test_missing_policy_directory_disables_verification(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, count = BUILDER.policy_source(Path(temporary) / 'missing')

        self.assertEqual(count, 0)
        self.assertIn('verified_root_policy_count = 0', source)

    def test_signed_policies_are_counted_and_emitted(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'trusted-key.bin').write_bytes(bytes(BUILDER.TRUSTED_KEY_BYTES))
            for name in ('OS', 'SystemOS'):
                (directory / f'{name}.policy.bin').write_bytes(b'VROOT01\0' + bytes(BUILDER.POLICY_BYTES - 8))

            source, count = BUILDER.policy_source(directory)

        self.assertEqual(count, 2)
        self.assertIn('verified_root_policies[2]', source)
        self.assertIn('verified_root_policy_count = 2', source)

    def test_rejects_malformed_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'trusted-key.bin').write_bytes(bytes(BUILDER.TRUSTED_KEY_BYTES))
            (directory / 'OS.policy.bin').write_bytes(b'VROOT02\0' + bytes(BUILDER.POLICY_BYTES - 8))

            with self.assertRaises(SystemExit):
                BUILDER.policy_source(directory)

    def test_rejects_policy_without_trusted_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'OS.policy.bin').write_bytes(b'VROOT01\0' + bytes(BUILDER.POLICY_BYTES - 8))

            with self.assertRaises(SystemExit):
                BUILDER.policy_source(directory)

    def test_rejects_trusted_key_without_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'trusted-key.bin').write_bytes(bytes(BUILDER.TRUSTED_KEY_BYTES))

            with self.assertRaises(SystemExit):
                BUILDER.policy_source(directory)


if __name__ == '__main__':
    unittest.main()
