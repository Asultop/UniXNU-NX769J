"""Check the packed kernel and read back the five pinned wireless files."""
import hashlib
import os
import runpy
from pathlib import Path
import struct
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nx769j_wifi_payload as wifi


class WifiPayloadTests(unittest.TestCase):
    def setUp(self):
        page = bytes(4096)
        self.raw = page + b'a' * 8192 + page + b'b' * 4096 + page
        self.sparse = wifi.pack(self.raw)

    def test_round_trip(self):
        self.assertEqual(wifi.expand(self.sparse), self.raw)
        self.assertEqual(struct.unpack_from('<8sIIQQQQQQ', self.sparse),
                         (b'DBRDISK1', 1, 4096, len(self.raw), 2, 4096, 8192, 16384, 4096))
        for raw in (b'', b'a', bytes(4096), b'A' * 4096, self.raw + b'!'):
            with self.assertRaises(ValueError):
                wifi.pack(raw)

    def test_invalid_extents(self):
        for off, value in ((0, 0), (8, 1), (16, 4095), (16, 1 << 40), (24, 0), (24, 65537),
                           (32, 1), (40, 0), (40, 1), (48, 8192), (48, len(self.raw)), (56, 1 << 63)):
            data = bytearray(self.sparse)
            struct.pack_into('<Q', data, off, value)
            with self.subTest(off=off, value=value), self.assertRaises(ValueError):
                wifi.expand(data)
        for blob in (self.sparse[:17], self.sparse[:48], self.sparse[:-1], self.sparse + b'!'):
            with self.assertRaises(ValueError):
                wifi.expand(blob)

    def test_reader_pins(self):
        header = wifi.firmware_header()
        self.assertEqual(header.count('&Resources::'), 4)
        self.assertNotIn('Notice.txt', header)
        for name in ('m3.bin', 'amss.bin', 'board.bin', 'regdb.bin'):
            self.assertIn('/private/var/ngpu/' + wifi.PREFIX + name, header)
            self.assertIn(','.join(f'0x{x:02x}' for x in bytes.fromhex(wifi.PINS[name])), header)

    @staticmethod
    def private_inputs():
        addon_candidates = [Path(os.environ['NX769J_GPU_ADDON'])] if 'NX769J_GPU_ADDON' in os.environ else []
        addon_candidates += [HERE.parent / 'out/r25/signed/gpuaddon',
                             Path('D:/Unixnu-build/out/r38-final/gpu/gpuaddon'),
                             Path('/mnt/d/Unixnu-build/out/r38-final/gpu/gpuaddon')]
        base = next((path for path in addon_candidates if path.is_file() and
                     hashlib.sha256(path.read_bytes()).hexdigest() == wifi.BASE), addon_candidates[0])
        roots = [HERE.parent / 'out/r29-wifi/release',
                 Path('D:/Unixnu-build/out/r29-wifi/release'),
                 Path('/mnt/d/Unixnu-build/out/r29-wifi/release')]
        root = next((path / wifi.PREFIX for path in roots if (path / wifi.PREFIX).is_dir()), roots[0] / wifi.PREFIX)
        if not base.is_file() or hashlib.sha256(base.read_bytes()).hexdigest() != wifi.BASE or not root.is_dir():
            raise unittest.SkipTest('Matching signed addon and WCN7850 staging directory required')
        return base, root

    def test_release(self):
        base, root = self.private_inputs()
        original = base.read_bytes()
        data = wifi.with_firmware(original, root)
        self.assertEqual(data[24:len(original)], original[24:])
        wifi.verify_addon(data)
        for off in (8, 165, len(original), len(original) + 24, len(data) - 1):
            changed = bytearray(data)
            changed[off] ^= 1
            with self.subTest(off=off), self.assertRaises((ValueError, wifi.zlib.error)):
                wifi.verify_addon(changed)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'amss.bin').write_bytes(bytes(wifi.SIZES['amss.bin']))
            with self.assertRaisesRegex(ValueError, 'Wrong amss.bin'):
                wifi.with_firmware(original, Path(tmp))
        self.assertEqual(hashlib.sha256(base.read_bytes()).hexdigest(), wifi.BASE)

    def test_extension_kit_poster_policy(self):
        base, root = self.private_inputs()
        original = base.read_bytes()
        changed = wifi.poster_clients(original)
        tools = runpy.run_path(str(HERE / 'nx769j-metal-addon-manifest.py'))
        header, files = tools['parse'](changed)
        _, old = tools['parse'](original)
        diff = [name for (name, *record), prior in zip(files, old) if (name, *record) != prior]
        self.assertEqual(diff, ['addons/NativeAdrenoMetal.clients', 'addons/NativeAdrenoMetal.manifest'])
        self.assertEqual(len(files), len(old))
        for label, ok, detail in tools['judge'](header, files, require_compositor=True):
            self.assertTrue(ok, (label, detail))
        clients = next(data for name, _, _, data in files if name.endswith('.clients'))
        self.assertEqual(tuple(clients.splitlines()[-5:]), wifi.POSTERS)
        self.assertNotIn(b'*', clients)
        data = wifi.with_firmware(original, root, posters=True)
        self.assertTrue(wifi.verify_addon(data))
        with self.assertRaises(ValueError):
            wifi.verify_addon(data, posters=False)
        corrupt = bytearray(data)
        corrupt[corrupt.index(b'addons/NativeAdrenoMetal.clients')] ^= 1
        with self.assertRaises(ValueError):
            wifi.verify_addon(corrupt)


if __name__ == '__main__':
    unittest.main()
