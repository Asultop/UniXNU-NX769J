#!/usr/bin/env python3
"""Host contract checks for current menu integration into the NX769J FD."""
import runpy
import struct
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / 'firmware/charger/build-ram-loader.py'
INTEGRATOR = ROOT / 'firmware/menu/integrate-fd.py'


def minimal_pe(machine=0xaa64, magic=0x20b):
    image = bytearray(0x200)
    image[:2] = b'MZ'
    struct.pack_into('<I', image, 0x3c, 0x80)
    image[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', image, 0x84, machine, 1, 0, 0, 0, 0xf0, 0x22)
    struct.pack_into('<H', image, 0x98, magic)
    return bytes(image)


class MenuFdIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.integrator = runpy.run_path(str(INTEGRATOR))
        cls.builder = BUILDER.read_text(encoding='utf-8')

    def test_current_menu_replacement_contract(self):
        self.assertEqual(self.integrator['FD_BYTES'], 3145728)
        self.assertEqual(self.integrator['MENU_GUID'], '9b665204-a133-47a2-9396-9e2b370a4e25')
        self.assertEqual(self.integrator['LOADER_GUID'], '1b64af87-8415-4b57-9b16-680d70913b9f')
        self.assertEqual(self.integrator['EXPECTED_ROOT_FILES'], 2)
        self.assertEqual(self.integrator['EXPECTED_NESTED_FILES'], 42)
        self.assertEqual(self.integrator['EXPECTED_LOADED_FILES'], 40)
        self.integrator['validate_pe'](minimal_pe())

    def test_pe_validation_rejects_wrong_target(self):
        with self.assertRaisesRegex(ValueError, 'AArch64'):
            self.integrator['validate_pe'](minimal_pe(machine=0x8664))
        with self.assertRaisesRegex(ValueError, 'PE32'):
            self.integrator['validate_pe'](minimal_pe(magic=0x10b))

    def test_loader_no_longer_hard_pins_r24_or_accepts_an_old_menu(self):
        for stale in ('2b292c520b07782a6d2b9737b02732cc7488193335af1dfbe7b2c064d1143459',
                      'Expected the R24 normal FD'):
            self.assertNotIn(stale, self.builder)
        for required in ("MENU = '9b665204-a133-47a2-9396-9e2b370a4e25'",
                         "for option in ('core', 'mu', 'base', 'menu', 'out'):",
                         'def validate_base(bt, base):',
                         'bt.replace_loader(base, menu, MENU)',
                         "report['menu'] = menu_report",
                         "parser.add_argument('--record-kernel'",
                         'record_kernel=None',
                         '(wifi_kernel or record_kernel).read_bytes()'):
            self.assertIn(required, self.builder)


if __name__ == '__main__':
    unittest.main(verbosity=2)
