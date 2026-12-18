#!/usr/bin/env python3
import struct
import tempfile
import unittest
from pathlib import Path
import runpy

tool = runpy.run_path(str(Path(__file__).resolve().parent / 'macho-object-edit.py'))


def fixture(symbol='__GLOBAL__sub_I_Test.cpp'):
    header_size = 32
    command_size = 152 + 24
    symoff = header_size + command_size
    strings = b'\0' + symbol.encode() + b'\0'
    stroff = symoff + 16
    data = bytearray(header_size + command_size + 16 + len(strings))
    struct.pack_into('<8I', data, 0, tool['MH_MAGIC_64'], 0x0100000C, 2, 1, 2, command_size, 0, 0)
    segment = 32
    struct.pack_into('<II16sQQQQIIII', data, segment, tool['LC_SEGMENT_64'], 152,
                     b'__DATA\0' + bytes(9), 0, 0, 0, len(data), 7, 3, 1, 0)
    section = segment + 72
    struct.pack_into('<16s16sQQIIIIIIII', data, section, b'__mod_init_func\0', b'__DATA\0' + bytes(9),
                     0x1000, 8, symoff, 3, symoff, 1, 0, 0, 0, 0)
    symtab = segment + 152
    struct.pack_into('<6I', data, symtab, tool['LC_SYMTAB'], 24, symoff, 1, stroff, len(strings))
    struct.pack_into('<IBBHQ', data, symoff, 1, 0x0e, 1, 0, 0x1000)
    data[stroff:stroff + len(strings)] = strings
    return bytes(data), section, symoff


class MachOObjectEditTests(unittest.TestCase):
    def test_empties_section_and_globalizes_symbol(self):
        blob, section, symbol = fixture()
        updated = tool['edit_object'](blob, ('__DATA', '__mod_init_func'), '__GLOBAL__sub_I_Test.cpp')
        self.assertEqual(struct.unpack_from('<Q', updated, section + 40)[0], 0)
        self.assertEqual(struct.unpack_from('<I', updated, section + 56)[0], 0)
        self.assertEqual(struct.unpack_from('<I', updated, section + 60)[0], 0)
        self.assertTrue(updated[symbol + 4] & tool['N_EXT'])

    def test_rejects_missing_or_ambiguous_targets(self):
        blob, _, _ = fixture()
        with self.assertRaisesRegex(ValueError, 'section'):
            tool['edit_object'](blob, ('__TEXT', '__text'), '__GLOBAL__sub_I_Test.cpp')
        with self.assertRaisesRegex(ValueError, 'symbol'):
            tool['edit_object'](blob, ('__DATA', '__mod_init_func'), '__missing')

    def test_bad_input_does_not_mutate_source(self):
        blob, _, _ = fixture()
        with self.assertRaisesRegex(ValueError, 'section'):
            tool['edit_object'](blob, ('__TEXT', '__text'), '__GLOBAL__sub_I_Test.cpp')
        self.assertEqual(blob, fixture()[0])


if __name__ == '__main__':
    unittest.main()
