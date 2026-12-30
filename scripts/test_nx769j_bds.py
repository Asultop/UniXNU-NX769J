"""Negative cases and optional replay of the reviewed split board image."""
from pathlib import Path
import os
import runpy
import sys
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nx769j_bds as bds


class Bds(unittest.TestCase):
    def test_selection_is_explicit(self):
        fake = object()
        with self.assertRaisesRegex(ValueError, 'Missing BDS'):
            bds.verify(fake, b'', {}, True)
        for note in (bds.receipt(), {}, None):
            with self.assertRaisesRegex(ValueError, 'Unexpected BDS'):
                bds.verify(fake, b'', {'single_fv_menu': note}, False)
        changed = dict(bds.receipt(), menu_seconds=0)
        with self.assertRaisesRegex(ValueError, 'Missing BDS'):
            bds.verify(fake, b'', {'single_fv_menu': changed}, True)

    def test_unknown_pe_and_fd(self):
        with self.assertRaisesRegex(ValueError, 'executable'):
            bds.advance_if_idle(b'MZ' + bytes(401918))
        with self.assertRaisesRegex(ValueError, 'FD extent'):
            bds.inspect(None, bytes(4096), bds.BEFORE)

    @unittest.skipUnless(os.environ.get('NX769J_BDS_SOURCE'), 'provide an archived R370 split run')
    def test_board_roundtrip(self):
        run = Path(os.environ['NX769J_BDS_SOURCE'])
        base = run.parent.parent / 'candidates/r93b-fv-load/boot.img'
        menu = run.parent / 'r197-final/Nx769jPowerOnMenu.efi'
        original = (run / 'candidate/boot.img').read_bytes()
        self.assertEqual(bds.digest(original),
                         '6bb5aa7ed51d81f522e510e35b457e0a52ca13906bfc355954886aeeed4b3cab')
        packed = zlib.decompress(original[4096:], 31)
        fd = packed[0x28200c0:0x2b200c0]
        core = run / 'core'
        sys.path.insert(0, str(core / 'scripts'))
        self.addCleanup(sys.path.remove, str(core / 'scripts'))
        from unixnu import boot_template as bt
        builder = runpy.run_path(str(HERE / 'build-nx769j-resident-image.py'))
        bds.verify(bt, fd, {}, False)
        updated, receipt = builder['bind_firmware'](
            core, base.read_bytes(), (run/'loader.efi').read_bytes(),
            menu.read_bytes(), single_fv_menu=True)
        bds.verify(bt, updated, receipt, True)
        with self.assertRaisesRegex(ValueError, 'BdsDxe'):
            bds.verify(bt, fd, receipt, True)
        with self.assertRaisesRegex(ValueError, 'stock'):
            bds.verify(bt, updated, {}, False)
        with patch.object(bds, 'MANAGER', bds.MENU), self.assertRaisesRegex(ValueError, 'Boot Manager'):
            bds.verify(bt, updated, receipt, True)
        def modules(blob):
            return bt.fv_files(bt.compressed_volume(blob)[4], 8)[2]
        changes = []
        for before, after in zip(modules(fd), modules(updated), strict=True):
            self.assertEqual(before[:2], after[:2])
            if before[2] != after[2]:
                changes.append(before[1])
        self.assertEqual(changes, [bds.BDS])


if __name__ == '__main__':
    unittest.main()
