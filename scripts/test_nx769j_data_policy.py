#!/usr/bin/env python3
import hashlib
import json
import runpy
import struct
import tempfile
import unittest
from pathlib import Path

from pyfatfs.PyFat import PyFat
from pyfatfs.PyFatFS import PyFatFS

ROOT = Path(__file__).resolve().parents[1]
PATCH = runpy.run_path(str(ROOT / 'scripts/patch-adt-no-sep.py'))


def node(name, properties=(), children=()):
    return PATCH['encode_node'](name, properties, children)


class AdtNoSepTests(unittest.TestCase):
    def synthetic(self, filesystems=True, existing=False):
        children = [node('chosen', [('random-seed', bytes(16))]), node('defaults')]
        if filesystems:
            props = [('DoNotUseSEP', PATCH['PROPERTY_VALUE'])] if existing else [('e-apfs', b'')]
            nested = [node('fstab', [('fstab-type', b'apfs\0')])] if not existing else []
            children.append(node('filesystems', props, nested))
        return node('device-tree', [('compatible', b'D94AP\0')], children)

    def test_adds_flag_to_missing_root_node(self):
        original = self.synthetic(filesystems=False)
        patched = PATCH['patch_adt'](original)
        self.assertFalse(PATCH['has_policy'](original))
        self.assertTrue(PATCH['verify_adt'](patched))
        self.assertEqual(len(patched), len(original) + len(node('filesystems', [('DoNotUseSEP', PATCH['PROPERTY_VALUE'])])))
        self.assertEqual(struct.unpack_from('<I', patched, 4)[0],
                         struct.unpack_from('<I', original, 4)[0] + 1)

    def test_patches_existing_filesystems_node_without_children_loss(self):
        original = self.synthetic(filesystems=True, existing=False)
        patched = PATCH['patch_adt'](original)
        self.assertTrue(PATCH['verify_adt'](patched))
        self.assertIn(b'e-apfs', patched)
        self.assertIn(b'fstab', patched)
        self.assertLess(len(patched) - len(original), 64)

    def test_is_idempotent_and_rejects_nonzero_flag(self):
        once = PATCH['patch_adt'](self.synthetic(filesystems=False))
        self.assertEqual(PATCH['patch_adt'](once), once)
        bad = self.synthetic(filesystems=True, existing=False).replace(b'e-apfs\0', b'value\0\0')
        once = PATCH['patch_adt'](bad)
        bad = once.replace(PATCH['PROPERTY_VALUE'], bytes(4), 1)
        with self.assertRaises(ValueError):
            PATCH['patch_adt'](bad)

    def test_rejects_multiple_filesystems_and_truncation(self):
        root = node('device-tree', [('name', b'device-tree\0')],
                    [node('filesystems'), node('filesystems')])
        with self.assertRaises(ValueError):
            PATCH['patch_adt'](root)
        valid = self.synthetic()
        for cut in (0, 3, len(valid) - 1):
            with self.assertRaises(ValueError):
                PATCH['patch_adt'](valid[:cut])

    def test_payload_patch_preserves_file_set_and_updates_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, output = tmp / 'source.fat', tmp / 'output.fat'
            source.touch()
            fat = PyFat()
            fat.mkfs(str(source), PyFat.FAT_TYPE_FAT16, size=64 << 20, label='NX769JESP', volume_id=0x53484e47)
            fat.close()
            adt = self.synthetic(filesystems=False)
            with PyFatFS(str(source)) as volume:
                volume.makedirs('/EFI/UniXNU/Payloads')
                volume.writebytes('/EFI/UniXNU/Payloads/kernel.macho.adt', adt)
                names = set(volume.walk.files())
            report = tmp / 'source.json'
            output_report = tmp / 'output.json'
            report.write_text(json.dumps({
                'payload_bytes': source.stat().st_size,
                'payload_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'adt_sha256': hashlib.sha256(adt).hexdigest(),
                'kernel_args': 'nx-data=1',
            }))
            result = PATCH['patch_payload'](source, output, report, output_report)
            self.assertEqual(result['files'], sorted(names))
            self.assertEqual(result['output_adt_sha256'], hashlib.sha256(PATCH['patch_adt'](adt)).hexdigest())
            with PyFatFS(str(output), read_only=True) as volume:
                self.assertEqual(set(volume.walk.files()), names)
                self.assertTrue(PATCH['verify_adt'](volume.readbytes('/EFI/UniXNU/Payloads/kernel.macho.adt')))
            saved = json.loads(output_report.read_bytes())
            self.assertEqual(saved['adt_sha256'], result['output_adt_sha256'])
            self.assertEqual(saved['payload_sha256'], result['output_payload_sha256'])
            self.assertEqual(saved['kernel_args'], 'nx-data=1')

    def test_current_24a446_fat_needs_the_policy(self):
        fat = ROOT / 'out/uefi-action-stage2/current.fat'
        if not fat.is_file():
            self.skipTest('current 24A446 FAT is unavailable')
        with PyFatFS(str(fat), read_only=True) as volume:
            adt = volume.readbytes('/EFI/UniXNU/Payloads/kernel.macho.adt')
        self.assertFalse(PATCH['has_policy'](adt))
        self.assertTrue(PATCH['verify_adt'](PATCH['patch_adt'](adt)))


if __name__ == '__main__':
    unittest.main()
