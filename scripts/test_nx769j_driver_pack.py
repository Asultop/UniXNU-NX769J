import unittest
import shutil, subprocess, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
from nx769j_driver_pack import (pack, parse, manifest_from_plan, parse_manifest,
                                pack_image, parse_image, pack_bundle, parse_bundle,
                                IMAGE_HEADER, BUNDLE_HEADER, BUNDLE_ENTRY)

class DriverPackTest(unittest.TestCase):
    def test_round_trip_and_crc(self):
        blob = pack(b'{"abi":1}', b'driver-bytes')
        report = parse(blob)
        self.assertEqual(report['abi'], 1)
        self.assertEqual(report['payload_bytes'], 12)

    def test_binary_manifest_round_trip(self):
        plan = {
            'schema': 1, 'device': 'NX769J', 'arch': 'arm64e',
            'native_bindings_complete': False,
            'modules': [
                {'name': 'platform', 'dependency_mask': 0, 'stage_mask': 0x61,
                 'native_binding': 'implemented', 'deferred': False,
                 'required_for_daily_use': True, 'externalized': True},
                {'name': 'usb', 'dependency_mask': 1, 'stage_mask': 0x7f,
                 'native_binding': 'pending', 'deferred': True,
                 'required_for_daily_use': False},
                {'name': 'power', 'dependency_mask': 3, 'stage_mask': 0x7f,
                 'native_binding': 'implemented', 'runtime_bound': False,
                 'deferred': False, 'required_for_daily_use': True},
            ],
        }
        blob = manifest_from_plan(plan)
        report = parse_manifest(blob)
        self.assertEqual((report['module_count'], report['implemented_count']), (3, 1))
        self.assertEqual(report['modules'][0]['name'], 'platform')
        self.assertTrue(report['modules'][0]['implemented'])
        self.assertTrue(report['modules'][0]['packed'])
        self.assertEqual(report['modules'][1]['dependency_mask'], 1)
        self.assertFalse(report['modules'][2]['implemented'])
        broken = bytearray(blob); broken[-1] = 1
        with self.assertRaises(ValueError):
            parse_manifest(bytes(broken))

    def test_image_round_trip_and_bss(self):
        image = pack_image(b'\x1f\x20\x03\xd5' * 4, text_va=0xfffffff007cf8000,
                           data_va=0xfffffff007d94000, advance_offset=4,
                           quiesce_offset=8, data=b'\0' * 256, bss_bytes=9)
        parsed = parse_image(image)
        self.assertEqual((parsed['text_bytes'], parsed['data_bytes'], parsed['bss_bytes']), (16, 256, 9))
        self.assertEqual(parsed['data_va'], 0xfffffff007d94000)
        broken = bytearray(image); broken[-1] ^= 1
        self.assertEqual(len(parse_image(bytes(broken))['data']), 256)
        with self.assertRaises(ValueError):
            parse_image(image[:-1])

    def test_bundle_round_trip_and_tamper(self):
        first = pack_image(b'\x1f\x20\x03\xd5' * 4, text_va=0xfffffff007cf8000,
                           data_va=0xfffffff007d94000, data=b'\0' * 256, bss_bytes=1)
        second = pack_image(b'\x1f\x20\x03\xd5' * 8, text_va=0xfffffff007cf9000,
                            data_va=0xfffffff007d94200, advance_offset=4,
                            quiesce_offset=8, data=b'\0' * 256, bss_bytes=9)
        blob = pack_bundle([('platform', first), ('usb', second)])
        rows = parse_bundle(blob)
        self.assertEqual([row['name'] for row in rows], ['platform', 'usb'])
        self.assertEqual(rows[1]['image']['text_va'], 0xfffffff007cf9000)
        self.assertEqual(rows[1]['image']['data_va'], 0xfffffff007d94200)
        overlap = bytearray(blob)
        # Point the second image at the first image and break ordering.
        struct = __import__('struct')
        struct.pack_into('<I', overlap, BUNDLE_HEADER.size + BUNDLE_ENTRY.size + 16,
                         rows[0]['image_offset'])
        with self.assertRaises(ValueError):
            parse_bundle(bytes(overlap))
        with self.assertRaises(ValueError):
            parse_bundle(blob[:-1])

    def test_c_manifest_view(self):
        cc = shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        plan = {'schema': 1, 'device': 'NX769J', 'arch': 'arm64e',
                'native_bindings_complete': True,
                'modules': [{'name': 'platform', 'dependency_mask': 0, 'stage_mask': 0x61,
                             'native_binding': 'implemented', 'deferred': False,
                             'required_for_daily_use': True, 'externalized': True}]}
        with tempfile.TemporaryDirectory() as name:
            work = Path(name); blob = work/'manifest.bin'; blob.write_bytes(manifest_from_plan(plan))
            exe = work/'manifest.exe'
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'firmware/xnup'),
                            str(ROOT/'package/tests/Nx769jDriverManifest.c'), '-o', str(exe)], check=True)
            result = subprocess.run([str(exe), str(blob)], capture_output=True, check=True, text=True)
            self.assertIn('driver manifest ABI passed', result.stdout)

    def test_c_bundle_view(self):
        cc = shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        first = pack_image(b'\x1f\x20\x03\xd5' * 4, text_va=0xfffffff007cf8000,
                           data_va=0xfffffff007d94000, data=b'\0' * 256, bss_bytes=1)
        second = pack_image(b'\x1f\x20\x03\xd5' * 8, text_va=0xfffffff007cf9000,
                            data_va=0xfffffff007d94200, advance_offset=4,
                            quiesce_offset=8, data=b'\0' * 256, bss_bytes=9)
        blob = pack_bundle([('platform', first), ('usb', second)])
        with tempfile.TemporaryDirectory() as name:
            work = Path(name); bundle = work/'bundle.bin'; bundle.write_bytes(blob)
            exe = work/'bundle.exe'
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'firmware/xnup'),
                            str(ROOT/'package/tests/Nx769jDriverBundle.c'), '-o', str(exe)], check=True)
            result = subprocess.run([str(exe), str(bundle)], capture_output=True, check=True, text=True)
            self.assertIn('driver bundle ABI passed', result.stdout)

    def test_tamper_rejected(self):
        blob = bytearray(pack(b'{"abi":1}', b'driver-bytes'))
        blob[-1] ^= 1
        with self.assertRaises(ValueError):
            parse(bytes(blob))

if __name__ == '__main__':
    unittest.main()