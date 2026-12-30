"""Test resident shutdown evidence without USB or private images."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
import nx769j_hfs_checkpoint as check

CXX = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')


def fixture(order='<', dirty=False, sector=4096):
    raw = bytearray(check.SIZE)
    for base in (1024, len(raw)-1024):
        struct.pack_into('>5I', raw, base, 0x48580005, 0x2100 if base == 1024 else 0x2000,
                         0x4846534a, 25, 3881100154)
        struct.pack_into('>3I', raw, base+40, 4096, 4194304, 3694567)
        struct.pack_into('>I', raw, base+68, 756 if base == 1024 else 755)
        struct.pack_into('>QQ6I', raw, base+104, 0x145e162485db3cbd, 524288, 0,
                         128, 1, 24, 4755, 104)
    raw[4096:8192] = b'\xff' * 4096
    raw[5*4096-1] = 1
    struct.pack_into('>I32xQQ', raw, 8192, 1, 26*4096, 2048*4096)
    start = 3*4096
    struct.pack_into(order+'IIQQQIIII', raw, start, 0x4a4e4c78, 0x12345678, sector,
                     2*sector if dirty else sector, 2048*4096, 4096, 0, sector, 4567)
    checksum = 0
    for b in raw[start:start+44]:
        checksum = ((checksum << 8) ^ (checksum + b)) & 0xffffffff
    struct.pack_into(order+'I', raw, start+36, checksum ^ 0xffffffff)
    return bytes(raw)


@unittest.skipUnless(CXX, 'C++17 required')
class Admission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.exe = Path(folder.name)/'check.exe'
        subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(ROOT/'tools/nx769j_hfs_checkpoint.cpp'), '-o', str(cls.exe)], check=True)

    def test_clean_unequal_counters_and_both_log_orders(self):
        for order in '<>':
            for sector in (512, 4096):
                info = check.inspect(fixture(order, sector=sector), self.exe)
                self.assertEqual((info['sector'], info['journal_sequence'], info['write_count'],
                                  info['free'], info['clean']), (sector, 4567, 756, 3694567, True))

    def test_not_clean_or_wrong_geometry(self):
        seed = fixture()
        for corrupt in (seed[:-1], seed + b'x', fixture(dirty=True)):
            with self.assertRaises(ValueError):
                check.inspect(corrupt, self.exe)
        for pos in (1024+6, 1024+44, 1024+104, 1024+140, 4096, 8192+36,
                    3*4096+36, 5*4096-1, len(seed)-1024+108):
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                bad = bytearray(seed)
                bad[pos] ^= 1
                check.inspect(bytes(bad), self.exe)


class Reader(unittest.TestCase):
    def simulate(self, failure=''):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name).resolve()/'snapshot'
        ops = []
        raw = fixture()
        pieces = iter((raw[:8192], raw[8192:16384], raw[16384:20480], raw[20480:]))
        loop = check.edl.vendor.load_workflow()

        def guard():
            if failure == 'generation' and ops:
                raise ValueError('new arrival')
            return 'fixture'

        def run(kit, port, path, exe, args, token, timeout, xml):
            self.assertEqual(args, ['--skip_config', '--convertprogram2read'])
            self.assertEqual(port, 'fixture')
            cmd = xml[0]
            ops.append((cmd.get('physical_partition_number'), int(cmd.get('start_sector')),
                        int(cmd.get('num_partition_sectors'))))
            path.mkdir()
            ET.ElementTree(xml).write(path/'request.xml')
            blob = next(pieces)
            (path/'data.bin').write_bytes(blob[:-1] if failure == 'short' else blob)
            cmd.tag = 'program' if failure == 'write' else 'read'
            if failure == 'lun':
                cmd.set('physical_partition_number', '4')
            trace = ET.tostring(cmd) + b'\n<response value="ACK" rawmode="true" />\n'
            if failure != 'ack':
                trace += b'<response value="ACK" rawmode="false" />\n'
            (path/'port_trace.txt').write_bytes(trace)

        loop['run_tool'] = run
        if failure:
            with self.assertRaises(ValueError):
                check.capture(work, loop, None, guard)
            self.assertFalse((work/'reads.json').exists())
            self.assertEqual(len(ops), 1)
            return
        self.assertEqual(check.capture(work, loop, None, guard), raw)
        self.assertEqual(ops, [('0', 119807744, 2), ('0', 119807769, 2),
                               ('0', 119812602, 1), ('0', 124002047, 1)])
        record = json.loads((work/'reads.json').read_bytes())
        self.assertEqual(record['writes'], [])
        self.assertEqual(record['bytes'], 24576)
        with self.assertRaises(FileExistsError):
            check.capture(work, loop, None, guard)

    def test_only_fixed_reads(self):
        self.simulate()

    def test_incomplete_or_changed_request(self):
        for fault in ('generation', 'short', 'write', 'lun', 'ack'):
            with self.subTest(fault=fault):
                self.simulate(fault)


if __name__ == '__main__':
    unittest.main()
