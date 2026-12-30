#!/usr/bin/env python3
"""Host contract checks for packed NX769J menu argument edits."""
import runpy
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = runpy.run_path(str(ROOT / 'scripts/repack-nx769j-menu-args.py'))
TEXT = """version = 1
[boot]
default = "xnu"
[[entry]]
id = "xnu"
args = "-v abc=1 sheng-fb-gpu=1 fb-gpu=1 dpu-scanout=2"
[[entry]]
id = "android"
type = "action"
"""


class MenuArgumentEditTests(unittest.TestCase):
    def test_removes_exact_named_frontend_args_only(self):
        changed, removed = TOOL['edit_args'](TEXT, ['sheng-fb-gpu', 'fb-gpu'], [])
        self.assertEqual(removed, ['sheng-fb-gpu=1', 'fb-gpu=1'])
        self.assertIn('args = "-v abc=1 dpu-scanout=2"', changed)
        parsed = tomllib.loads(changed)
        self.assertEqual(parsed['entry'][0]['id'], 'xnu')
        self.assertEqual(len(parsed['entry']), 2)

    def test_rejects_missing_duplicate_and_malformed_edits(self):
        with self.assertRaisesRegex(ValueError, 'Expected one'):
            TOOL['edit_args'](TEXT, ['missing'], [])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            TOOL['edit_args'](TEXT, [], ['dpu-scanout=2'])
        with self.assertRaisesRegex(ValueError, 'At least one'):
            TOOL['edit_args'](TEXT, [], [])

    def test_can_add_one_unique_contract_token(self):
        changed, _ = TOOL['edit_args'](TEXT, [], ['gpu-presenter=off'])
        self.assertIn('dpu-scanout=2 gpu-presenter=off', tomllib.loads(changed)['entry'][0]['args'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
