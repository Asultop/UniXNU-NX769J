"""Exercise the real LUN 4 policy and optional local modem image replay."""
from pathlib import Path
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]


def build(work):
    cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
    cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
    if not cc or not cxx:
        raise unittest.SkipTest('C and C++ compilers required')
    obj, exe = work / 'fat.o', work / 'modem.exe'
    flags = ['-Wall', '-Wextra', '-Werror']
    subprocess.run([cc, '-std=c11', *flags, '-c', ROOT / 'package/battery/adsp/FatVolume.c', '-o', obj], check=True)
    subprocess.run([cxx, '-std=c++17', *flags, ROOT / 'package/tests/Nx769jModem.cpp', obj, '-o', exe], check=True)
    return exe


def replay(exe, table, modem, *mode):
    sha = None
    with subprocess.Popen([exe, table, modem, *mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        for line in p.stdout:
            if line.startswith(b'result '):
                result = tuple(map(int, line.split()[1:]))
                break
            if line.strip() == b'begin':
                sha = hashlib.sha384()
                continue
            if line.strip() == b'end':
                digest = sha.hexdigest()
                sha = None
            elif sha is not None:
                sha.update(bytes.fromhex(line.decode()))
                continue
            else:
                digest = hashlib.sha256(bytes.fromhex(line.decode())).hexdigest()
            p.stdin.write(digest.encode() + b'\n')
            p.stdin.flush()
        else:
            raise AssertionError('no result')
        if p.wait(timeout=5):
            raise AssertionError('modem reader failed')
        return result


def disk(first=4614, second='other', other=100000):
    image = bytearray(5 * 4096)
    for i, (name, start, end) in enumerate([('modem_a', first, 94213), (second, other, 101000)]):
        struct.pack_into('<16s16xQQ8x72s', image, 8192 + 128*i, b'partition', start, end, name.encode('utf-16le'))
    struct.pack_into('<8sIIIIQQQQ16xQIII', image, 4096, b'EFI PART', 0x10000, 92, 0, 0,
                     1, 917503, 6, 917498, 2, 96, 128, zlib.crc32(image[8192:]))
    struct.pack_into('<I', image, 4096+16, zlib.crc32(image[4096:4096+92]))
    return image


class ModemTests(unittest.TestCase):
    def test_read_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            exe = build(work)
            subprocess.run([exe], timeout=5, check=True)
            table, modem = work / 'gpt.bin', work / 'empty.img'
            modem.write_bytes(bytes(4096))
            for data, stage in [(disk(), 3), (disk(4615), 2), (disk(second='modem_a'), 2),
                                (disk(other=94213), 2), (disk()[:-1]+b'x', 2)]:
                table.write_bytes(data)
                self.assertEqual(replay(exe, table, modem)[:3], (0, stage, 0))

    @unittest.skipUnless(os.environ.get('NX769J_GPT4') and os.environ.get('NX769J_FIRMWARE'), 'local firmware fixtures')
    def test_stock_and_hyper(self):
        with tempfile.TemporaryDirectory() as folder:
            exe = build(Path(folder))
            for family, subdir in enumerate(('Official/9008', 'HyperOS4/Firmware/Firmware'), 1):
                modem = Path(os.environ['NX769J_FIRMWARE']) / subdir / 'modem.img'
                result = replay(exe, os.environ['NX769J_GPT4'], modem)
                self.assertEqual(result[:3], (1, 6, family), result)
                self.assertLessEqual(result[3], 256)
                counts = (24215265, 43412688) if family == 1 else (24231064, 43396913)
                self.assertEqual(result[5:], (0, 55, *counts, 56464))
                split = replay(exe, os.environ['NX769J_GPT4'], modem, 'audit')
                self.assertEqual(split[:6], (0, 0, 0, 58, 56, counts[0] + 56464 + 8364 + 4044), split)
                self.assertLessEqual(split[6], 7168)
                self.assertLessEqual(split[7], 8192)
                self.assertLess(split[8], 1024)
                self.assertEqual(replay(exe, os.environ['NX769J_GPT4'], modem, 'stage'), split)
                if family == 1:
                    for fault, expected in [('corrupt', (6, 1, 1)), ('fault', (4, 1)), ('tail', (5, 1, 56)),
                                            ('bss', (2, 1, 25)), ('mixed', (2, 2, 0))]:
                        failed = replay(exe, os.environ['NX769J_GPT4'], modem, fault)
                        self.assertEqual(failed[:len(expected)], expected, (fault, failed))
