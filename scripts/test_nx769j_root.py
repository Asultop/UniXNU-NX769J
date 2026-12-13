import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
import uuid

ROOT = runpy.run_path(str(Path(__file__).with_name('build-nx769j-root.py')))
UFS = runpy.run_path(str(Path(__file__).with_name('build-nx769j-sheng-ufs.py')))


class RootImageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.path = self.work / 'unixnu.img'
        self.env, self.volumes, self.inputs = {}, {}, {}
        key = b'VROOTKEY' + bytes(387)
        (self.work / 'trusted-key.bin').write_bytes(key)
        for i, name in enumerate(('OS', 'SystemOS'), 1):
            raw = bytes([i]) * (4096 * 128)
            table = hashlib.sha256(raw[:4096]).digest() * 128
            self.inputs[name], self.inputs[name + '.vroot'] = raw, table
            identity = uuid.UUID(int=i)
            sha = hashlib.sha256(raw).digest()
            hs = hashlib.sha256(table).digest()
            anchor = hashlib.sha256(key).digest()
            self.env['UNIXNU_ROOT_' + name.upper() + '_UUID'] = str(identity).upper()
            self.env['UNIXNU_ROOT_' + name.upper() + '_SHA256'] = sha.hex()
            self.volumes[name] = dict(image_bytes=len(raw), image_sha256=sha.hex(), hash_table_sha256=hs.hex())
            policy = struct.pack('<8s4I2Q16s32s32s32sQ', b'VROOT01\0', 1, 160, 4096, 0, len(raw), 128,
                                 identity.bytes, sha, hs, anchor, 1) + bytes(384)
            (self.work / (name + '.policy.bin')).write_bytes(policy)
            checked = dict(image_bytes=len(raw), image_sha256=sha.hex(), volume_uuid=str(identity).upper(),
                           blocks_verified=128, trusted_key_sha256=anchor.hex(), real_c_signature_and_block_verification=True)
            (self.work / (name + '.verification.json')).write_text(json.dumps(checked))
        self.total, self.rows = ROOT['layout'](self.volumes, ROOT['geometry']())
        self.header = ROOT['manifest'](self.total, self.rows)
        with self.path.open('wb') as f:
            f.write(self.header)
            for row in self.rows:
                f.seek(row['offset'])
                f.write(self.inputs[row['name']])
            f.truncate(self.total)
        self.report = dict(target_partition='unixnu', profile=ROOT['PROFILE'], image_bytes=self.total,
                           partition_bytes=32 << 30, windows=self.rows[:2], objects=self.rows[2:],
                           manifest_sha256=hashlib.sha256(self.header).hexdigest())
        (self.work / 'unixnu.json').write_text(json.dumps(self.report))

    def test_v2_layout(self):
        self.assertEqual(struct.unpack_from('<8sIIQ', self.header), (b'SHNGROOT', 2, 4, 5 << 20))
        for i, name in enumerate(('OS', 'SystemOS', 'OS.vroot', 'SystemOS.vroot')):
            row = struct.unpack_from('<32sQQII32s40s', self.header, 24 + 128 * i)
            self.assertEqual(row[0].strip(b'\0').decode(), name)
            self.assertEqual(row[1:5], ((i + 1) << 20, len(self.inputs[name]), 512 if i < 2 else 4096, 1 if i < 2 else 3))
            self.assertEqual(row[5], hashlib.sha256(self.inputs[name]).digest())
        self.assertEqual(ROOT['verify_image'](self.path, self.total, self.rows), hashlib.sha256(self.path.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            ROOT['layout'](self.volumes, self.total - 1)

    def test_detect_header_window_table_padding_and_length_changes(self):
        for at in (0, 4095, 8192, 1 << 20, 3 << 20, self.total - 1, self.total):
            with self.subTest(offset=at), self.path.open('r+b') as f:
                f.seek(at)
                old = f.read(1)
                f.seek(at)
                f.write(b'!')
                f.flush()
                with self.assertRaises(ValueError):
                    ROOT['verify_image'](self.path, self.total, self.rows)
                f.seek(at)
                f.write(old)
                f.truncate(self.total)

    def test_profile_mismatch_refused(self):
        self.assertIn('nxRootManifest', UFS['root_inputs'](self.work, self.env))
        for name in self.env:
            with self.subTest(pin=name), self.assertRaises(ValueError):
                UFS['root_inputs'](self.work, {**self.env, name: '0' * (32 if name.endswith('UUID') else 64)})
        self.report['target_partition'] = 'userdata'
        (self.work / 'unixnu.json').write_text(json.dumps(self.report))
        with self.assertRaises(ValueError):
            UFS['root_inputs'](self.work, self.env)

    def test_wrong_key_and_header_refused(self):
        for name in ('trusted-key.bin', 'SystemOS.policy.bin', 'OS.policy.bin'):
            path = self.work / name
            original = path.read_bytes()
            path.write_bytes(original[:70] + b'?' + original[71:])
            with self.subTest(file=name), self.assertRaises(ValueError):
                UFS['root_inputs'](self.work, self.env)
            path.write_bytes(original)


if __name__ == '__main__':
    unittest.main()
