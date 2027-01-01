#!/usr/bin/env python3
"""Host-only regressions for clean D94AP preparation."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parent
SEED = SCRIPTS / 'data/nx769j-24A446-prelink-name-seed.json'
DELTA = SCRIPTS / 'data/nx769j-24A446-prelink-delta.json'
assemble_seed = runpy.run_path(str(SCRIPTS / 'prelink-nx769j-24A446.py'))['assemble_seed']
root = runpy.run_path(str(SCRIPTS / 'build-nx769j-root.py'))
macho = runpy.run_path(str(SCRIPTS / 'patch-macho-kernel-subtype.py'))
linux = runpy.run_path(str(SCRIPTS / 'patch-linux-ptrauth.py'))


class CleanInputs(unittest.TestCase):
    def test_reduced_closure(self):
        check = runpy.run_path(str(SCRIPTS / 'prelink-nx769j-24A446.py'))['verify_candidate']
        with tempfile.TemporaryDirectory() as work:
            kernel = Path(work) / 'kernel.macho'
            for count in (38, 55):
                report = {'closure': ['com.apple.kernel'] * count}
                kernel.with_suffix('.json').write_text(json.dumps(report))
                with self.assertRaisesRegex(ValueError, 'dependency closure'):
                    check(kernel, kernel, '')

    def test_names(self):
        result = json.loads(assemble_seed(SEED))
        self.assertEqual((len(result['functions']), len(result['data'])), (17225, 1268))

    def test_changed_and_overlapping_delta(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / SEED.name
            path.write_bytes(SEED.read_bytes())
            delta = json.loads(DELTA.read_bytes())
            functions = delta['functions']
            key = next(iter(functions))
            functions[key] += '_wrong'
            path.with_name(DELTA.name).write_text(json.dumps(delta))
            with self.assertRaisesRegex(ValueError, 'digest'):
                assemble_seed(path)
            existing = next(iter(json.loads(path.read_bytes())['functions']))
            functions[existing] = functions.pop(key)
            path.with_name(DELTA.name).write_text(json.dumps(delta))
            with self.assertRaisesRegex(ValueError, 'overlapping'):
                assemble_seed(path)

    def test_linux_headers(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            for header in ('base.h', 'IOCircularDataQueueImplementation.h'):
                (work / header).write_bytes(linux['OLD'])
            (work / 'IOService.h').write_text(linux['IO_ANCHOR'])
            for count in (1, 0):
                self.assertEqual(linux['patch_headers'](work), 2 * count)
                self.assertEqual(linux['patch_io_service'](work), count)
            self.assertEqual((work / 'base.h').read_bytes(), linux['NEW'])

    def test_macho(self):
        image = struct.pack('<8I', 0xfeedfacf, 0x100000c, 0x80000002, 2, 0, 0, 0, 0)
        fixed = macho['patch'](image)
        self.assertEqual(struct.unpack_from('<I', fixed, 8)[0], 0xc0000002)
        self.assertEqual(macho['patch'](fixed), fixed)
        with self.assertRaises(ValueError):
            macho['patch'](bytes(32))

    def test_root_stream(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            inputs, volumes = {}, {}
            for index, volume in enumerate(root['NAMES']):
                disk = bytes([index+1]) * 8192
                table = bytes([index+3]) * 64
                for key, data in [(volume, disk), (volume + '.vroot', table)]:
                    inputs[key] = work / key
                    inputs[key].write_bytes(data)
                volumes[volume] = dict(image_bytes=len(disk), image_sha256=sha256(disk).hexdigest(),
                                       hash_table_sha256=sha256(table).hexdigest())
            total, rows = root['layout'](volumes, 16 << 20)
            header = root['manifest'](total, rows)
            stream = root['stream_root']
            digest = stream(header, inputs, rows, total)
            image = work / 'tiny.img'
            with image.open('wb') as out:
                self.assertEqual(digest, stream(header, inputs, rows, total, out))
            self.assertEqual(digest, root['verify_image'](image, total, rows))
            with image.open('r+b') as out:
                out.seek(rows[1]['offset'])
                out.write(b'x')
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                root['verify_image'](image, total, rows)
            inputs['OS'].write_bytes(bytes(8192))
            with self.assertRaisesRegex(ValueError, 'source changed'):
                stream(header, inputs, rows, total)


if __name__ == '__main__':
    unittest.main()
