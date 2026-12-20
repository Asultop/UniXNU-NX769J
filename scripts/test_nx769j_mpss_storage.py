"""Replay the private MPSS reader using only local LUN 4 GPT and FAT fixtures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MpssStorageTests(unittest.TestCase):
    def test_reader(self):
        if not os.environ.get('NX769J_FIRMWARE'):
            self.skipTest('Requires the two private NX769J firmware images')
        folder = Path(os.environ['NX769J_FIRMWARE']).resolve()
        gpt = Path(os.getenv('NX769J_GPT4', ROOT / 'out/r25/android-charge/gpt_main4.bin')).resolve()
        paths = [gpt, gpt.with_name('gpt_backup4.bin'), folder / 'Official/9008/modem.img']
        official = os.getenv('NX769J_OFFICIAL_ONLY') == '1'
        if not official:
            paths.append(folder / 'HyperOS4/Firmware/Firmware/modem.img')
        if not gpt.is_file() or not paths[1].is_file():
            self.skipTest('Requires paired LUN 4 GPT captures')
        if os.name == 'nt':
            def linux(path):
                return subprocess.check_output(['wsl.exe', '-e', 'wslpath', '-u', str(path)],
                                               text=True, timeout=30).strip()
            # The target build host supplies OpenSSL for the host-only digest checks.
            subprocess.run(['wsl.exe', '-e', 'env', 'NX769J_FIRMWARE=' + linux(folder),
                            'NX769J_GPT4=' + linux(gpt), f'NX769J_OFFICIAL_ONLY={int(official)}',
                            'python3', '-B', linux(Path(__file__).resolve())],
                           check=True, timeout=180)
            return
        cc, cxx = shutil.which('cc'), shutil.which('c++')
        self.assertTrue(cc and cxx)
        flags = ['-Wall', '-Wextra', '-Werror', '-O2', '-I', ROOT / 'package/baseband/include']
        with tempfile.TemporaryDirectory() as td:
            objects = []
            for source in ('battery/adsp/FatVolume.c', 'baseband/Nx769jBaseband.c'):
                obj = Path(td) / (Path(source).stem + '.o')
                subprocess.run([cc, '-std=c11', *flags, '-c', ROOT / 'package' / source, '-o', obj],
                               check=True, timeout=30)
                objects.append(obj)
            exe = Path(td) / 'reader'
            subprocess.run([cxx, '-std=c++17', *flags, ROOT / 'package/tests/Nx769jMpssReader.cpp',
                            *objects, '-lcrypto', '-o', exe], check=True, timeout=30)
            rows = subprocess.check_output([exe, *paths], text=True, timeout=120).splitlines()
        self.assertEqual(len(rows), 1 if official else 2)
        for family, row in enumerate(rows, 1):
            number, loads, blocks, commands, calls, digest = row.split()
            self.assertEqual((int(number), int(loads)), (family, 49))
            self.assertTrue(37000 < int(blocks) <= 40960 and 2300 < int(commands) <= 8192 and
                            2300 < int(calls) <= 65536)
            self.assertEqual(digest, (
                '2aa7271c8690b904a03de2553ab6e4ccabed33db99c630e5a7bb138c8d32670e',
                '386d64b4adf66d835895bef59d0a1d60d240c720b74a67b689c7a300916f1007')[family - 1])
            print('MPSS family, segments, blocks, commands, callbacks, digest', row)


if __name__ == '__main__':
    unittest.main()
