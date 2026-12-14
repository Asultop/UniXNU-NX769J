"""Host-only firmware checks. The fixtures contain no vendor binaries."""
from contextlib import redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_gpu_firmware as gpu
else:
    import nx769j_gpu_firmware as gpu


SQE, GMU, AQE, ZAP = gpu.FILES
STOCK = {SQE: b'sqe', GMU: b'g' * 65537, AQE: b'aqe', ZAP: b'zap-a'}
REFERENCE = {**STOCK, SQE: b'sqe-new', ZAP: b'zap-b'}


def fixture(label, files):
    return {'package': label, 'files': {
        name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        for name, data in files.items()
    }}


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.pins = {gpu.MANIFESTS['stock']: fixture('NX769J-EEA 20240716.171840', STOCK),
                     gpu.MANIFESTS['reference']: fixture('NX769J stock 11.0.3', REFERENCE)}
        self.enterContext(patch.object(gpu, 'load_manifest', side_effect=self.pins.__getitem__))

    def check(self, files, profile='auto'):
        def open_member(name):
            if name not in files:
                raise FileNotFoundError(name)
            return BytesIO(files[name])

        return gpu.check_firmware(open_member, profile)

    def test_complete_sets_and_shared_files(self):
        for expected, files in [('stock', STOCK), ('reference', REFERENCE)]:
            for requested in ['auto', expected]:
                with self.subTest(expected=expected, requested=requested):
                    result = self.check(files, requested)
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(result['detected'], expected)
                    self.assertEqual(result['version'], gpu.VERSIONS[expected])
                    for name in gpu.FILES:
                        wanted = ['stock', 'reference'] if name in (GMU, AQE) else [expected]
                        self.assertEqual(result['files'][name]['matches'], wanted)

    def test_explicit_version_never_falls_back(self):
        for wrong, files in [('reference', STOCK), ('stock', REFERENCE)]:
            result = self.check(files, wrong)
            self.assertFalse(result['ok'])
            self.assertIn(f'expected {wrong}', result['error'])

    def test_both_mixes_fail_in_every_mode(self):
        for swapped in (SQE, ZAP):
            for profile in ('auto', 'stock', 'reference'):
                with self.subTest(swapped=swapped, profile=profile):
                    result = self.check({**STOCK, swapped: REFERENCE[swapped]}, profile)
                    self.assertFalse(result['ok'])
                    self.assertIsNone(result['detected'])
                    self.assertEqual(result['error'], 'mixed firmware profiles')

    def test_missing_file_and_backup(self):
        for name in gpu.FILES:
            files = {**STOCK, ZAP + '.back': STOCK[ZAP]}
            del files[name]
            result = self.check(files)
            self.assertFalse(result['ok'])
            self.assertIn('error', result['files'][name])

    def test_wrong_length_and_same_length_corruption(self):
        for name, data in STOCK.items():
            for bad, reason in [(data[:-1], 'size mismatch'), (data[:-1] + b'!', 'SHA-256 mismatch')]:
                with self.subTest(name=name, reason=reason):
                    result = self.check({**STOCK, name: bad})
                    self.assertFalse(result['ok'])
                    self.assertEqual(result['files'][name]['error'], reason)

    def test_length_and_hash_must_belong_to_same_pin(self):
        pins = self.pins[gpu.MANIFESTS['stock']]['files']
        pins[ZAP]['bytes'] += 1
        self.assertFalse(self.check(STOCK)['ok'])

    def test_wrong_manifest_version_fails_closed(self):
        self.pins[gpu.MANIFESTS['reference']]['package'] = 'NX769J stock 11.0.30'
        with self.assertRaisesRegex(ValueError, 'expected release'):
            self.check(REFERENCE)

    def test_ambiguous_manifests_fail_closed(self):
        self.pins[gpu.MANIFESTS['reference']] = fixture('NX769J stock 11.0.3', STOCK)
        result = self.check(STOCK)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'ambiguous firmware profiles')


class ManifestTests(unittest.TestCase):
    def test_board_manifests(self):
        stock, reference = [gpu.load_manifest(gpu.MANIFESTS[k])['files'] for k in ('stock', 'reference')]
        self.assertEqual((stock[SQE]['bytes'], reference[SQE]['bytes']), (84756, 85364))
        self.assertEqual(stock[ZAP]['bytes'], reference[ZAP]['bytes'])
        for name in (SQE, ZAP):
            self.assertNotEqual(stock[name]['sha256'], reference[name]['sha256'])
        for name in (GMU, AQE):
            self.assertEqual(stock[name]['sha256'], reference[name]['sha256'])
            self.assertEqual(stock[name]['bytes'], reference[name]['bytes'])

    def test_bad_manifests(self):
        for bad in (None, {'bytes': True}, {'bytes': 0}, {'sha256': 'a' * 63}, {'sha256': 'g' * 64}):
            fw = fixture('test', STOCK)
            if bad is None:
                del fw['files'][AQE]
            else:
                fw['files'][AQE].update(bad)
            with patch.object(Path, 'read_text', return_value=json.dumps({'firmware': fw})):
                with self.assertRaises(ValueError):
                    gpu.load_manifest(gpu.MANIFESTS['stock'])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            json.loads('{"files": {}, "files": {}}', object_pairs_hook=gpu.unique_keys)

    def test_cli_rejects_unreadable_inputs(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(gpu.main(['--json', __file__]), 1)
        report = json.loads(output.getvalue())
        self.assertFalse(report['ok'])
        self.assertEqual(set(report['files']), set(gpu.FILES))


if __name__ == '__main__':
    unittest.main()
