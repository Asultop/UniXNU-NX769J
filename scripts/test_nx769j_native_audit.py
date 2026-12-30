#!/usr/bin/env python3
"""Check standalone audit rejects the fileset-oriented artifact and malformed metadata."""
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
AUDIT=runpy.run_path(str(ROOT/'scripts/audit-nx769j-native-kernel.py'))['audit']
FIXTURE=runpy.run_path(str(ROOT/'scripts/test_nx769j_native_loader.py'))['threaded_fixture']

class NativeAuditTests(unittest.TestCase):
    def test_symbols_and_threaded_metadata(self):
        blob=FIXTURE()
        # Add LC_SYMTAB after the existing commands and a zero-initialized
        # 88-byte native key storage symbol in the writable segment.
        struct.pack_into('<II',blob,16,4,536)
        struct.pack_into('<6I',blob,544,2,24,900,1,916,18)
        struct.pack_into('<Q',blob,232,88)
        blob[800:888]=bytes(88)
        struct.pack_into('<IBBHQ',blob,900,1,0xf,2,0,0xfffffff007005000)
        blob[916:934]=b'\0_native_pac_keys\0\0'
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'kernel';path.write_bytes(blob)
            report=AUDIT(path)
            self.assertTrue(report['requires_kernel_self_relocation'])
            self.assertFalse(report['runtime_qualified'])
            self.assertEqual(report['native_pac_storage']['bytes'],88)
            for offset in (0,4,8,12,20,36,152,544,556):
                bad=bytearray(blob);struct.pack_into('<I',bad,offset,0xffffffff);path.write_bytes(bad)
                with self.subTest(offset=offset),self.assertRaises((ValueError,struct.error)):
                    AUDIT(path)
            bad=bytearray(blob);bad[800]=1;path.write_bytes(bad)
            with self.assertRaisesRegex(ValueError,'uninitialized'):AUDIT(path)

if __name__=='__main__':unittest.main()
