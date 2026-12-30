#!/usr/bin/env python3
"""Host checks for the NX769J multi-action UEFI menu source."""
import runpy
import tomllib
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'firmware/menu/Nx769jMenu.inc'
SELECTOR = ROOT / 'firmware/menu/selector.patch'
POWER = ROOT / 'firmware/menu/power-on.patch'


class MenuSourceTest(unittest.TestCase):
    def test_layout_accepts_six_rows(self):
        text = MENU.read_text(encoding='utf-8')
        for token in (
                '#define NX_XNU_DESCRIPTION L"XNU  /  24A446  /  D94AP"',
                'NxFrame (UNIXNU_UI *Ui, UNIXNU_CONFIG *Config)',
                'mNxRows = MIN ((UINTN)Config->EntryCount, (UINTN)6);',
                'Ui->VisibleRows = mNxRows;',
                'Ui->FooterTop = Y + (41 + 40 * mNxRows) * S;',
                'if (Index >= mNxRows) {',
                'AsciiStrCmp (Entry->Id, "twrp")',
                'AsciiStrCmp (Entry->Id, "edl")',
                'AsciiStrCmp (Entry->Id, "reset")',
                'AsciiStrCmp (Entry->Id, "shutdown")',
                'AsciiStrCmp (Entry->Id, "fastboot")',
                'NX_EDL_DETAIL L"NX769J EDL  /  saved boot mode"'):
            self.assertIn(token, text)
        for stale in ('Ui->VisibleRows = 2;', 'iOS 16.5', '20F66', 'Index < 2',
                      'VIRT_WDT', 'DualBootBootHoldStep', 'NX_UFSHC_PA'):
            self.assertNotIn(stale, text)

    def test_selector_patch_matches_generic_schema(self):
        text = SELECTOR.read_text(encoding='utf-8')
        for token in (
                '(Config->EntryCount >= 2)',
                '(Config->EntryCount <= 6)',
                '(Config->Entries[0].Type == UniXNUEntryXnu)',
                '(Config->Entries[1].Type == UniXNUEntryAction)',
                'NxFrame (Ui, Config);',
                'Index < Ui->VisibleRows'):
            self.assertIn(token, text)
        for stale in ('Config->EntryCount == 2', 'UniXNUActionReset', 'Index < 2'):
            self.assertNotIn(stale, text)

    def test_power_patch_matches_power_on_actions(self):
        text = POWER.read_text(encoding='utf-8')
        for token in (
                '#define NX_ANDROID_DESCRIPTION L"Start HyperOS"',
                '#define NX_ANDROID_DETAIL L"Tango kernel  /  active Android slot"',
                '(Config->Entries[1].Action == UniXNUActionBootAndroid)'):
            self.assertIn(token, text)
        for stale in ('Config->EntryCount == 2', 'Entries[0].Action == UniXNUActionReset'):
            self.assertNotIn(stale, text)

    def test_houji_generic_path_has_no_nx789j_hardware_policy(self):
        text = MENU.read_text(encoding='utf-8') + SELECTOR.read_text(encoding='utf-8') + POWER.read_text(encoding='utf-8')
        for stale in ('VIRT_WDT', 'SetWatchdogTimer', 'DualBootKeyDebounceAllow',
                      'DualBootBootHoldStep', 'NX_UFSHC_PA', 'LoadXnupFromLun4VendorBootA'):
            self.assertNotIn(stale, text)

    def test_power_menu_emits_current_actions(self):
        scripts = str(ROOT / 'scripts')
        sys.path.insert(0, scripts)
        try:
            builder = runpy.run_path(str(ROOT / 'scripts/build-power-on-image.py'))
        finally:
            sys.path.remove(scripts)
        first = {
            'id': 'xnu', 'title': 'UniXNU - iOS 27', 'type': 'xnu',
            'path': 'Payloads/kernel.macho', 'args': '-v', 'version': 1,
        }
        spec = tomllib.loads(builder['power_menu'](first, 8, recovery=True))
        self.assertEqual([entry['id'] for entry in spec['entry']], ['xnu', 'android', 'twrp', 'edl'])
        self.assertEqual([entry.get('action') for entry in spec['entry'][1:]],
                         ['boot-android', 'boot-recovery', 'edl'])
        three = tomllib.loads(builder['power_menu'](first, 8, recovery=False))
        self.assertEqual([entry['id'] for entry in three['entry']], ['xnu', 'android', 'edl'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
