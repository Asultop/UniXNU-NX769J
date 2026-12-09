#!/usr/bin/env python3
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name('build-nx769j-software-aes.py')
SPEC = importlib.util.spec_from_file_location('build_nx769j_software_aes', SCRIPT)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class CompileCommandTest(unittest.TestCase):
    def test_replaces_source_output_and_adds_component_headers(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / 'patched' / 'NativeAES.cpp'
            output = directory / 'NativeAES.o'
            record = {
                'file': '/tree/drivers/Original.cpp',
                'arguments': ['clang', '-c', '/tree/drivers/Original.cpp', '-o', 'Original.o', '-Wall'],
            }

            command = BUILDER.compile_command(record, source, output)

            self.assertEqual(command[command.index('-c') + 1], str(source))
            self.assertEqual(command[command.index('-o') + 1], str(output))
            self.assertIn('-I', command)
            self.assertIn(str(BUILDER.SOURCE_DIR), command)
            self.assertNotIn('/tree/drivers/Original.cpp', command)
            self.assertNotIn('Original.o', command)

    def test_rejects_a_record_without_the_source_argument(self):
        with self.assertRaises(SystemExit):
            BUILDER.compile_command({'file': 'Original.cpp', 'arguments': ['clang', '-c']},
                                    Path('patched.cpp'), Path('patched.o'))


if __name__ == '__main__':
    unittest.main()
