#!/usr/bin/env python3
"""Host checks for the resident IOHIDFamily embed path."""
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ResidentHidTest(unittest.TestCase):
    def test_headerpad_is_a_minimum_in_both_passes(self):
        reserve = runpy.run_path(str(ROOT/'scripts/embed-nx769j-resident-hid.py'))['reserve_load_commands']
        small = ['clang++','-Wl,-headerpad,152','-Wl,-pie']
        full = ['clang++','-Wl,-headerpad,1000','-Wl,-pie']
        self.assertEqual(reserve(small),full)
        self.assertEqual(small[1],'-Wl,-headerpad,152')
        self.assertEqual(reserve(full),full)
        larger = ['-Wl,-headerpad,0x2000']
        self.assertEqual(reserve(larger),larger)
        for invalid in ([], small+larger, ['-Wl,-headerpad,-10'], ['-Wl,-headerpad,xyz']):
            with self.assertRaises(ValueError):
                reserve(invalid)

    def test_resident_touch_uses_native_hid_report_3(self):
        keys = (ROOT / 'scripts/build-nx769j-keys.py').read_text()
        display = (ROOT / 'scripts/build-nx769j-native-display.py').read_text()
        self.assertIn('--empty-section=__DATA,__mod_init_func', keys)
        self.assertIn('__GLOBAL__sub_I_NativeHidInput.cpp', keys)
        resident = (ROOT / 'package/drivers/Nx769jResidentIo.c').read_text()
        family = (ROOT / 'package/hid/Nx769jHidFamily.c').read_text()
        native = (ROOT / 'package/keys/NativeHidInput.cpp').read_text()
        goodix = (ROOT / 'package/touch/GoodixTouch.cpp').read_text()
        self.assertIn("XNU_RESIDENT_IO", keys)
        self.assertIn('NativeHidInput.cpp', keys)
        self.assertIn('NX769J_RESIDENT_HID=1', display)
        self.assertIn('#ifndef NX769J_RESIDENT_HID', resident)
        self.assertIn('nx769j_hid_family_boot', family)
        self.assertIn('nx769j_hid_family_prepare', family)
        self.assertIn('nx769j_hid_family_construct', family)
        self.assertIn('nx769j_hid_family_start', family)
        self.assertIn('nx769j_hid_family_prepare', native)
        self.assertIn('preModLoad(g_kernel_kmod_info.name)', native)
        self.assertIn('nx769j_hid_family_construct', native)
        self.assertIn('publishHidPersonalities', native)
        self.assertIn('gIOCatalogue->addDrivers', native)
        self.assertIn('NX769J Digitizer', (ROOT / 'package/hid/Nx769jHidPersonalities.h').read_text())
        self.assertIn('report[0] != 3', native)
        self.assertIn('if (started) return;', goodix)
        self.assertIn('sign_call', family)
        self.assertIn('ptrauth_key_asia', family)
        self.assertLess(native.index('nx769j_hid_family_construct'),
                        native.index('nx769j_hid_family_start'))

    def test_embed_hides_family_constructors_and_keeps_fileoff_congruent(self):
        embed = (ROOT / 'scripts/embed-nx769j-resident-hid.py').read_text()
        self.assertIn('__hid_init_fn', embed)
        self.assertIn('__hid_term_fn', embed)
        self.assertIn('place_fileoff', embed)
        self.assertIn('S_MOD_INIT_FUNC_POINTERS', embed)
        self.assertIn('Keep __PRELINK_INFO.__info', embed)
        self.assertNotIn("'__PRELINK_INFO'", embed.split('EMPTY_PRELINK', 1)[1].split('}', 1)[0])
        series = (ROOT / 'patches/xnu-12377/series').read_text().splitlines()
        self.assertIn('nx769j-resident-hid-map.patch', series)
        self.assertGreater(series.index('nx769j-resident-hid-map.patch'),
                           series.index('nx769j-resident-fullpath.patch'))
        patch = (ROOT / 'patches/xnu-12377/nx769j-resident-hid-map.patch').read_text()
        self.assertIn('__CA_CONST', patch)
        self.assertIn('__HIDFIX', patch)
        self.assertIn('trunc_page', patch)
        self.assertIn('arm_vm_page_granular_RWNX', patch)
        self.assertIn('nx769j-resident-root-replace.patch', series)
        self.assertEqual(series.index('nx769j-resident-root-replace.patch'),
                         series.index('nx769j-resident-media.patch') + 1)
        root = (ROOT / 'patches/xnu-12377/nx769j-resident-root-replace.patch').read_text()
        self.assertIn('kIOServiceRootMediaParentInvalid == gIOServiceRootMediaParent', root)
        self.assertIn('return false;', root)


if __name__ == '__main__':
    unittest.main()
