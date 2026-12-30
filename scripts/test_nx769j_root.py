import hashlib
import io
import json
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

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

    def test_root_build_never_emits_the_data_region(self):
        device = self.work / 'device'
        profile = device / 'os-profiles' / ROOT['PROFILE']
        profile.mkdir(parents=True)
        (profile / 'profile.toml').write_text('[root]\n')
        (device / 'board.toml').write_bytes((ROOT['DEVICE'] / 'board.toml').read_bytes())
        for name in ('OS', 'SystemOS'):
            (self.work / name).write_bytes(self.inputs[name])

        def fake_sign(name, raw, pins, cache, kit, library, work, policies):
            work.mkdir()
            (work / 'hashes.bin').write_bytes(self.inputs[name + '.vroot'])
            return self.volumes[name]

        args = SimpleNamespace(output=self.work / 'new', os=self.work / 'OS',
                               systemos=self.work / 'SystemOS', kit=None, library=None,
                               data=None, userland_report=None)
        with patch.dict(ROOT['build'].__globals__, DEVICE=device, sign=fake_sign):
            ROOT['build'](args)
        report = json.loads((args.output / 'unixnu.json').read_bytes())
        raw = (args.output / 'unixnu.img').read_bytes()
        self.assertEqual(raw, self.path.read_bytes())
        self.assertEqual(report['image_bytes'], len(raw))
        self.assertEqual(report['image_sha256'], hashlib.sha256(raw).hexdigest())
        data = report['data']
        self.assertEqual((data['first_lba'], data['last_lba']), (120856320, 121904895))
        self.assertEqual((data['reserved_bytes'], data['size']), (12 << 30, 4 << 30))
        self.assertFalse(data['included_in_image'])
        self.assertNotIn('staging', data)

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

    def test_policy_refuses_images_extending_into_the_guard_or_data(self):
        for size in ((20 << 30) - (4 << 20) + 1, 32 << 30):
            report = {**self.report, 'image_bytes': size}
            (self.work / 'unixnu.json').write_text(json.dumps(report))
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, 'partition'):
                UFS['root_inputs'](self.work, self.env)
        self.report['objects'][1]['offset'] = 20 << 30
        (self.work / 'unixnu.json').write_text(json.dumps(self.report))
        with self.assertRaisesRegex(ValueError, 'read-only image'):
            UFS['root_inputs'](self.work, self.env)

    def test_wrong_key_and_header_refused(self):
        for name in ('trusted-key.bin', 'SystemOS.policy.bin', 'OS.policy.bin'):
            path = self.work / name
            original = path.read_bytes()
            path.write_bytes(original[:70] + b'?' + original[71:])
            with self.subTest(file=name), self.assertRaises(ValueError):
                UFS['root_inputs'](self.work, self.env)
            path.write_bytes(original)


class DataWindowTest(unittest.TestCase):
    """The writable Data window is the tail of unixnu and stays out of the manifest."""

    def volumes(self, size=4096 * 128):
        volumes = {}
        for i, name in enumerate(('OS', 'SystemOS'), 1):
            raw = bytes([i]) * size
            table = hashlib.sha256(raw[:4096]).digest() * (size // 4096)
            volumes[name] = dict(image_bytes=size, image_sha256=hashlib.sha256(raw).hexdigest(),
                                 hash_table_sha256=hashlib.sha256(table).hexdigest())
        return volumes

    def test_layout_reserves_the_tail(self):
        capacity, data = 32 << 30, 12 << 30
        total, rows = ROOT['layout'](self.volumes(), capacity, data)
        self.assertEqual([row['name'] for row in rows], ['OS', 'SystemOS', 'OS.vroot', 'SystemOS.vroot'])
        self.assertLessEqual(total, capacity - data)
        self.assertEqual((capacity - data) % (1 << 30), 0)

    def test_refuse_shifted_container(self):
        spec = dict(first_lba=115613440, lba_bytes=4096, data_bytes=10 << 30)
        with self.assertRaisesRegex(ValueError, 'direct Data window'):
            ROOT['direct_window'](spec, 32 << 30)

    def test_direct_container_checksums_uuid_and_role(self):
        role = runpy.run_path(str(Path(__file__).with_name('nx769j-storage-data-role.py')))
        header, volume = bytearray(4096), bytearray(4096)
        struct.pack_into('<4sIQ', header, 32, b'NXSB', 4096, 2)
        header[72:88] = uuid.UUID(ROOT['DIRECT_CONTAINER']).bytes
        struct.pack_into('<I4x4s', volume, 24, 13, b'APSB')
        volume[240:256] = uuid.UUID(ROOT['DIRECT_VOLUME']).bytes
        volume[role['ROLE_OFFSET']] = role['ROLE_DATA']

        def seal(page):
            struct.pack_into('<Q', page, 0, role['checksum'](page))
            return page

        image = seal(header) + seal(volume)
        inspect = ROOT['inspect_direct_image']
        with patch.dict(inspect.__globals__, DIRECT_BYTES=len(image)):
            self.assertEqual(inspect(io.BytesIO(image)), hashlib.sha256(image).hexdigest())
            for index in (72, 101, 4096 + 240, 4096 + 91):
                bad = image.copy()
                bad[index] ^= 1
                with self.subTest(index=index), self.assertRaises(ValueError):
                    inspect(io.BytesIO(bad))
            volume[role['ROLE_OFFSET']] = 0
            with self.assertRaisesRegex(ValueError, 'Data role'):
                inspect(io.BytesIO(header + seal(volume)))

    def test_os_windows_must_leave_the_data_window(self):
        # 20 MiB of windows against a 16 MiB capacity leaves nothing for Data.
        with self.assertRaises(ValueError):
            ROOT['layout'](self.volumes(), 16 << 20, 12 << 30)

    def test_padding_is_zero_and_the_digest_covers_the_window(self):
        capacity, data = 8 << 20, 2 << 20
        total, rows = ROOT['layout'](self.volumes(), capacity, data)
        payload = bytes(range(256)) * (data // 256)
        with tempfile.TemporaryDirectory() as name:
            image = Path(name) / 'unixnu.img'
            with image.open('wb') as out:
                out.write(ROOT['manifest'](total, rows))
                for row in rows:
                    out.seek(row['offset'])
                    out.write(bytes([row['offset'] % 251]) * row['size'])
                out.truncate(capacity)
                out.seek(capacity - data)
                out.write(payload)
            digest = hashlib.sha256(payload).hexdigest()
            self.assertEqual(ROOT['verify_data'](image, total, capacity - data, data, digest), digest)
            with self.assertRaises(ValueError):
                ROOT['verify_data'](image, total, capacity - data, data, '0' * 64)
            with image.open('r+b') as out:
                out.seek(total)
                out.write(b'\x01')
            with self.assertRaises(ValueError):
                ROOT['verify_data'](image, total, capacity - data, data, digest)


class UserlandReportTest(unittest.TestCase):
    """The persistent Data image must carry the first-run UI and full wallpaper set."""

    def report(self):
        return {
            "build": "24A446",
            "data_sha256": "a" * 64,
            "preferences": [
                "com.apple.migration",
                "com.apple.purplebuddy",
                "com.apple.purplebuddy.notbackedup",
                "com.apple.springboard",
            ],
            "wallpaper": {
                "source_sha256": ROOT["USERLAND_WALLPAPER_SHA256"],
                "files": 100,
                "unique": 34,
                "bytes": 123456,
            },
            "system_groups": {
                "root": "/private/var/containers/Shared/SystemGroup",
                "directories": list(ROOT["USERLAND_SYSTEM_GROUPS"]),
            },
        }

    def test_accepts_the_complete_d94ap_userland(self):
        checked = ROOT["check_userland_report"](self.report())
        self.assertEqual(checked["build"], "24A446")
        self.assertEqual(checked["wallpaper"]["files"], 100)
        self.assertEqual(checked["wallpaper"]["unique"], 34)

    def test_rejects_missing_first_run_preferences(self):
        report = self.report()
        report["preferences"].remove("com.apple.springboard")
        with self.assertRaisesRegex(ValueError, "preferences"):
            ROOT["check_userland_report"](report)

    def test_rejects_a_report_for_another_data_image(self):
        with tempfile.TemporaryDirectory() as name:
            data = Path(name) / "data.dbr"
            data.write_bytes(b"actual Data image")
            with self.assertRaisesRegex(ValueError, "does not describe"):
                ROOT["check_userland_report"](self.report(), data)
        report = self.report()
        report["data_sha256"] = "not-a-digest"
        with self.assertRaisesRegex(ValueError, "Data image digest"):
            ROOT["check_userland_report"](report)

    def test_settings_report_must_use_the_writable_data_path(self):
        report = self.report()
        report["settings"] = {
            "path": ROOT["USERLAND_SETTINGS_PATH"],
            "sha256": "b" * 64,
            "bytes": 4096,
            "loading_verified": False,
        }
        checked = ROOT["check_userland_report"](report)
        self.assertEqual(checked["settings"]["path"], ROOT["USERLAND_SETTINGS_PATH"])
        report["settings"]["path"] = "/redwood/lib/libnx769j_settings_compat.dylib"
        with self.assertRaisesRegex(ValueError, "writable Data root"):
            ROOT["check_userland_report"](report)

    def test_rejects_missing_or_incomplete_system_groups(self):
        report = self.report()
        del report["system_groups"]
        with self.assertRaisesRegex(ValueError, "system-group report"):
            ROOT["check_userland_report"](report)
        report = self.report()
        report["system_groups"]["directories"].pop()
        with self.assertRaisesRegex(ValueError, "system-group parent"):
            ROOT["check_userland_report"](report)
        report = self.report()
        report["system_groups"]["root"] = "/private/var"
        with self.assertRaisesRegex(ValueError, "system-group root"):
            ROOT["check_userland_report"](report)

    def test_rejects_partial_or_wrong_wallpaper(self):
        for key, value, message in (
            ("source_sha256", "0" * 64, "source"),
            ("files", 99, "inventory"),
            ("unique", 33, "inventory"),
            ("bytes", 0, "empty"),
        ):
            report = self.report()
            report["wallpaper"][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                ROOT["check_userland_report"](report)


if __name__ == '__main__':
    unittest.main()
