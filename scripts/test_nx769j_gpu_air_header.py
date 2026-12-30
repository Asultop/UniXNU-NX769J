"""Check the private R272 converter against synthetic captures and a host C reader."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_gpu_air_header as header
    from .test_nx769j_gpu_air_seed import IncrementalFixture, sample, records
else:
    import nx769j_gpu_air_header as header
    from test_nx769j_gpu_air_seed import IncrementalFixture, sample, records

air = header.air


class AirHeader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / 'private-output'
        self.private = self.root / 'private-input'
        self.capture = self.root / 'handset-cdc/shutdown.raw'
        self.receipt = self.capture.with_name('record.json')
        self.profile = self.root / 'inputs/inputs.json'
        self.profile.parent.mkdir()
        self.capture.parent.mkdir()
        self.items = sorted([sample(1), sample(2, counts=(0, 0, 0, 0, 0, 0, 3)), sample(3)],
                            key=lambda x: x[64:96], reverse=True)
        self.frames = b''.join(b''.join(records(item, i)) for i, item in zip((1, 4, 32), self.items))
        self.summary = f'NX769J AIR end sent=3 bytes={sum(map(len, self.items))}\r\n'.encode()
        self.start = b'NX769J AIR eligible=6/6/5/4/4/3\r\n'
        self.profile.write_text(json.dumps(dict(air_capture=True, shadow_grow=True,
            metal_profile='r272', hfs_mode='shadow', command='nx-air=1', target='ios-27.0.1-24A446',
            members={'gpuaddon': air.R272})))
        old = patch.object(air, 'prior_keys', return_value=set())
        self.lookup = old.start()
        self.addCleanup(old.stop)

    def close(self, data):
        self.capture.write_bytes(data)
        self.receipt.write_text(json.dumps(dict(reason='complete', orderly_attempted=True,
                                                orderly_receipt=True)))

    def prepare(self, data=None):
        self.close(data if data is not None else self.start + self.frames + self.summary)
        air.save_private(air.inspect_capture(self.capture), self.private)

    def convert(self):
        return header.generate(self.capture, self.private, self.out)

    def refuse(self):
        with self.assertRaises((OSError, ValueError)):
            self.convert()
        self.assertFalse(self.out.exists())

    def test_order_offsets_bytes_and_replay(self):
        self.prepare(self.start + self.frames + self.summary + b'[  300.012345]: ' + self.summary)
        result = self.convert()
        target = self.out / header.INCLUDE
        self.assertEqual(list(self.out.iterdir()), [target])
        data = target.read_bytes()
        self.assertEqual(result['files'], 3)
        self.assertEqual(result['include_sha256'], sha256(data).hexdigest())
        self.assertEqual(result['bytes'], sum(map(len, self.items)))
        self.assertEqual(bytes.fromhex(''.join(re.findall(r'0x([0-9a-f]{2})', data.decode()))),
                         b''.join(reversed(self.items)))
        indexes = re.findall(rb'\{([0-9]+)u, ([0-9]+)u\}', data)
        self.assertEqual(len(indexes), len(self.items))
        pos = 0
        for item, pair in zip(reversed(self.items), indexes):
            self.assertEqual(tuple(map(int, pair)), (pos, len(item)))
            pos += len(item)
        if os.name == 'posix':
            for path in (self.out, target):
                self.assertFalse(stat.S_IMODE(path.stat().st_mode) & 0o077)
        with self.assertRaises(FileExistsError):
            self.convert()
        self.assertEqual(target.read_bytes(), data)

    def test_compiles_as_c_with_no_summary(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        self.prepare(self.frames)
        self.convert()
        src = r"""
#include "NX769jAirSeedData.inc"
#include <assert.h>
#include <string.h>
int main(void) {
    unsigned n = sizeof(nx_air_seeds) / sizeof(nx_air_seeds[0]), total = 0;
    assert(n == 3);
    for (unsigned i = 0; i < n; ++i) {
        struct nx_air_seed r = nx_air_seeds[i];
        assert(r.offset == total && r.length > 757 && !memcmp(nx_air_seed_data+r.offset,"NMAC",4));
        if (i) assert(memcmp(nx_air_seed_data+nx_air_seeds[i-1].offset+64,
                            nx_air_seed_data+r.offset+64,32) < 0);
        total += r.length;
    }
    assert(total == sizeof(nx_air_seed_data));
}
"""
        exe = self.root / 'check.exe'
        subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', self.out, '-x', 'c',
                        '-', '-o', exe], input=src.encode(), check=True)
        subprocess.run([exe], check=True, timeout=5)

    def test_conflicting_counts_and_incomplete_file(self):
        for data in [self.start + self.frames + self.summary.replace(b'sent=3', b'sent=2'),
                     self.start + self.frames + self.summary.replace(b'bytes=', b'bytes=9'),
                     self.start.replace(b'4/3', b'4/4') + self.frames,
                     self.start + self.frames + self.summary[:-2],
                     self.frames + records(sample(7), 7)[0]]:
            with self.subTest(bytes=len(data)):
                self.prepare(data)
                self.refuse()
                self.private = self.root / (self.private.name + 'x')

    def test_wrong_manifest_or_unexpected_file(self):
        self.prepare()
        m = self.private / 'manifest.json'
        original = m.read_bytes()
        for key, value in [('key', '0' * 64), ('bytes', True), ('stage', True),
                           ('file', '../other'), ('sha256', '1' * 64), ('id', 2)]:
            obj = json.loads(original)
            obj['files'][0][key] = value
            m.write_text(json.dumps(obj, indent=2) + '\n', newline='\n')
            self.refuse()
        m.write_bytes(original.replace(b'"files":', b'"files": [], "files":'))
        self.refuse()
        m.write_bytes(original)
        (self.private / 'unexpected').touch()
        self.refuse()

    def test_private_substitution(self):
        self.prepare()
        target = self.private / 'shader-01.nmir3'
        swapped = bytearray(target.read_bytes())
        swapped[-1] ^= 1
        target.write_bytes(swapped)
        self.refuse()
        target.unlink()
        self.refuse()

    def test_replaced_run_and_existing_key(self):
        self.prepare()
        self.close(self.start + self.frames + self.summary + b'changed\n')
        self.refuse()
        self.close(self.start + self.frames + self.summary)
        self.lookup.return_value = {self.items[0][64:96].hex()}
        self.refuse()
        self.lookup.return_value = set()
        obj = json.loads(self.profile.read_bytes())
        obj['air_capture'] = False
        self.profile.write_text(json.dumps(obj))
        self.refuse()
        self.receipt.unlink()
        self.refuse()

    @unittest.skipUnless(os.name == 'posix', 'POSIX permissions and links')
    def test_insecure_directory_and_link(self):
        self.prepare()
        self.private.chmod(0o755)
        self.refuse()
        self.private.chmod(0o700)
        entry = self.private / 'shader-01.nmir3'
        os.link(entry, self.root / 'hardlink')
        self.refuse()
        entry.unlink()
        entry.symlink_to(self.root / 'hardlink')
        self.refuse()

    def test_limits_and_duplicates(self):
        for blobs in [[], [sample()] * 33, [sample(1), sample(1)], self.items,
                      [sample(i, counts=(0, 0, 0, 0, 0, 0, 16162)) for i in range(1, 10)]]:
            with self.assertRaises(ValueError):
                header.render(blobs)

    @unittest.skipUnless(os.getenv('NX769J_AIR_ROLLBACK'), 'provide the R295 rollback directory')
    def test_command_line_with_real_catalog_and_synthetic_input(self):
        self.prepare()
        cmd = [sys.executable, '-B', str(Path(header.__file__)), str(self.capture),
               '--private', str(self.private), '--out', str(self.out),
               '--rollback', os.environ['NX769J_AIR_ROLLBACK']]
        result = subprocess.run(cmd, check=True, capture_output=True, timeout=15)
        self.assertEqual(json.loads(result.stdout)['files'], 3)
        self.assertNotIn(self.items[0][64:96].hex().encode(), result.stdout + result.stderr)


class IncrementalHeader(IncrementalFixture, unittest.TestCase):
    def test_review_is_complete_ordered_and_separate_from_build_input(self):
        original = self.base.read_bytes()
        result = self.merge()
        blobs = sorted(self.original + self.items, key=lambda b: b[64:96])
        packed = b''.join(blobs)
        target = self.out / header.REVIEW
        data = target.read_bytes()
        self.assertEqual(list(self.out.iterdir()), [target])
        self.assertFalse((self.out / header.INCLUDE).exists())
        self.assertEqual(result, dict(review_only=True, file=header.REVIEW, files=34,
                                      bytes=len(packed), base_files=31, new_files=3,
                                      include_sha256=sha256(data).hexdigest(),
                                      nmac_sha256=sha256(packed).hexdigest()))
        self.assertEqual(bytes.fromhex(b''.join(re.findall(rb'0x([0-9a-f]{2}),', data)).decode()), packed)
        ranges = re.findall(rb'\{([0-9]+)u, ([0-9]+)u\}', data)
        self.assertEqual(len(ranges), len(blobs))
        offset = 0
        for blob, row in zip(blobs, ranges):
            self.assertEqual(tuple(map(int, row)), (offset, len(blob)))
            offset += len(blob)
        with self.assertRaises(FileExistsError):
            self.merge()
        self.assertEqual(self.base.read_bytes(), original)
        self.assertEqual(target.read_bytes(), data)
        if os.name == 'posix':
            for path in (self.out, target):
                self.assertFalse(stat.S_IMODE(path.stat().st_mode) & 0o077)

    def test_input_boundaries_and_pins(self):
        with self.assertRaisesRegex(ValueError, 'separate'):
            header.generate(self.capture, None, self.base.parent/'review', base_include=self.base)
        with self.assertRaisesRegex(ValueError, 'choose one'):
            header.generate(self.capture, self.root, self.out, base_include=self.base)
        self.base.write_bytes(self.encoded[:-1] + b'X')
        with self.assertRaisesRegex(ValueError, 'R344 base'):
            self.merge()
        self.base.write_bytes(self.encoded)
        with patch.object(air, 'BASE_NMAC_SHA256', '0'*64), self.assertRaisesRegex(ValueError, 'inventory'):
            self.merge()
        if os.name == 'posix':
            self.base.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'private'):
                self.merge()
        self.assertFalse(self.out.exists())

    def test_combined_limits(self):
        self.close(data=b''.join(self.wire([])))
        with self.assertRaisesRegex(ValueError, 'no complete'):
            self.merge()
        # Individually valid delta, over the byte limit once the base is included.
        self.close(data=b''.join(self.wire([sample(i, counts=(0, 0, 0, 0, 0, 0, 16162))
                                            for i in range(5)])))
        with self.assertRaisesRegex(ValueError, 'merged AIR limit'):
            self.merge()
        self.assertFalse(self.out.exists())
        self.close(data=b''.join(self.wire([sample(i) for i in range(32)])))
        self.assertEqual(self.merge()['files'], 63)


if __name__ == '__main__':
    unittest.main()
