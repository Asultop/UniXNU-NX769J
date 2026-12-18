#!/usr/bin/env python3
import tempfile
import unittest
from pathlib import Path
import runpy

tool = runpy.run_path(str(Path(__file__).resolve().parent / 'patch-linux-ptrauth.py'))


class LinuxXnuCompatTests(unittest.TestCase):
    def test_patches_only_expected_headers_idempotently(self):
        with tempfile.TemporaryDirectory() as name:
            tree = Path(name)
            header = tree / '.cache/fakeroot/System/Library/Frameworks/Kernel.framework/Headers/os/base.h'
            header.parent.mkdir(parents=True)
            header.write_bytes(tool['OLD'] + b'\n')
            header.chmod(0o444)
            service = tree / '.cache/xnu-work/iokit/IOKit/IOService.h'
            service.parent.mkdir(parents=True)
            service.write_text('class IOService {\n' + tool['IO_ANCHOR'] + '};\n', encoding='utf-8')
            script = tree / 'scripts/build-xnu-4k-baseline.sh'
            script.parent.mkdir(parents=True)
            script.write_bytes(tool['OLD'])

            self.assertEqual(tool['patch_headers'](tree), 1)
            self.assertEqual(tool['patch_io_service'](tree), 1)

            self.assertEqual(tool['patch_headers'](tree), 0)
            self.assertEqual(tool['patch_io_service'](tree), 0)

            self.assertEqual(header.read_bytes(), tool['NEW'] + b'\n')
            self.assertIn(tool['IO_DECL'].strip(), service.read_text(encoding='utf-8'))
            self.assertEqual(script.read_bytes(), tool['OLD'])

    def test_rejects_ambiguous_anchor(self):
        with tempfile.TemporaryDirectory() as name:
            tree = Path(name)
            service = tree / 'IOService.h'
            service.write_text('class IOService {};\n', encoding='utf-8')
            self.assertEqual(tool['patch_io_service'](tree), 0)
            service.write_text(tool['IO_ANCHOR'] * 2, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'anchor'):
                tool['patch_io_service'](tree)


if __name__ == '__main__':
    unittest.main()
