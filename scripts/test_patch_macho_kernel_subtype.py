#!/usr/bin/env python3
import struct
import unittest
from pathlib import Path
import runpy

tool = runpy.run_path(str(Path(__file__).resolve().parent / 'patch-macho-kernel-subtype.py'))


def fixture(subtype=tool['CPU_SUBTYPE_ARM64E']):
    data = bytearray(32)
    struct.pack_into('<8I', data, 0, tool['MH_MAGIC_64'], tool['CPU_TYPE_ARM64'], subtype,
                     tool['MH_EXECUTE'], 0, 0, 0, 0)
    return bytes(data)


class KernelSubtypeTests(unittest.TestCase):
    def test_patches_only_the_cpu_subtype(self):
        source = fixture()
        result = tool['patch'](source)
        self.assertEqual(struct.unpack_from('<I', result, 8)[0], tool['CPU_SUBTYPE_ARM64E_KERNEL'])
        self.assertEqual(source[:8], result[:8])
        self.assertEqual(source[12:], result[12:])

    def test_rejects_wrong_kind_or_architecture(self):
        wrong = bytearray(fixture())
        struct.pack_into('<I', wrong, 4, 7)
        with self.assertRaisesRegex(ValueError, 'arm64e'):
            tool['patch'](bytes(wrong))
        with self.assertRaises(ValueError):
            tool['patch'](b'')

    def test_kernel_subtype_is_idempotent(self):
        patched = tool['patch'](fixture())
        self.assertEqual(tool['patch'](patched), patched)


if __name__ == '__main__':
    unittest.main()
