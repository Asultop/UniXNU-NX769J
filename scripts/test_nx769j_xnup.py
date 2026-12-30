#!/usr/bin/env python3
"""Host and QEMU-memory tests for the NX769J XNUP payload contract."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import shutil
import struct
import sys
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-xnup.py'))
STOCK = Path('D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/vendor_boot.img')
QEMU = Path('C:/Program Files/qemu/qemu-system-aarch64.exe')


class XnupTests(unittest.TestCase):
    def test_pack_parse_and_manifest(self):
        entries = [('loader.efi', b'loader'), ('kernel', b'kernel-data'), ('ramdisk', b'root'),
                   ('cmdline', b'console=tty0\0'), ('firmware', b'abc')]
        blob = BUILD['pack'](entries)
        parsed = BUILD['parse'](blob)
        self.assertEqual(parsed['magic'], 0x50554E58)
        self.assertEqual([e['name'] for e in parsed['entries']], [e[0] for e in entries])
        self.assertEqual([e['size'] for e in parsed['entries']], [len(e[1]) for e in entries])
        self.assertEqual([e['sha256'] for e in parsed['entries']],
                         [hashlib.sha256(e[1]).hexdigest() for e in entries])
        self.assertEqual([e['padded_size'] for e in parsed['entries']],
                         [24 + BUILD['align'](e['size']) for e in parsed['entries']])

    def test_parse_rejects_corruption(self):
        blob = BUILD['pack']([('loader.efi', b'loader'), ('kernel', b'kernel'), ('ramdisk', b'root'),
                              ('cmdline', b'x\0')])
        bad = bytearray(blob); bad[0] ^= 1
        with self.assertRaises(ValueError): BUILD['parse'](bytes(bad))
        with self.assertRaises(ValueError): BUILD['parse'](blob[:-1])
        with self.assertRaises(ValueError): BUILD['pack']([('a/b', b'x')])
        with self.assertRaises(ValueError): BUILD['pack']([('x', b'a'), ('x', b'b')])
        with self.assertRaises(ValueError): BUILD['parse'](blob + b'extra')
        # Corrupt a member padding byte and require fail-closed parsing.
        # Every entry is 16-byte aligned; the first 5-byte loader has 11 padding bytes.
        bad = bytearray(blob); bad[8 + 24 + 6] = 1
        with self.assertRaises(ValueError): BUILD['parse'](bytes(bad))

    def test_runtime_parser_matches_host(self):
        compiler = shutil.which('gcc') or shutil.which('clang')
        if not compiler:
            self.skipTest('C compiler required')
        source = r'''#include <stdio.h>
#include <stdlib.h>
#include "Nx769jXnup.h"
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
int main(void) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    unsigned char length[4], *buffer = malloc(1048576);
    struct nx_xnup_directory out;
    if (!buffer) return 2;
    while (fread(length, 1, 4, stdin) == 4) {
        uint32_t bytes = nx_xnup_u32(length);
        if (bytes > 1048576 || fread(buffer, 1, bytes, stdin) != bytes) return 3;
        out.count = 999;
        unsigned char answer = (unsigned char)nx_xnup_parse(buffer, bytes, 1048576, &out);
        if ((!answer && out.count) || (answer && !nx_xnup_find(&out, out.entries[0].name))) return 4;
        if (fwrite(&answer, 1, 1, stdout) != 1) return 5;
    }
    free(buffer);
    return 0;
}'''
        valid = BUILD['pack']([('loader.efi', b'MZfixture'), ('kernel', b'kernel'),
                               ('ramdisk', b'root'), ('cmdline', b'-v\0')])
        cases = [valid, valid + bytes(24)]
        terminated = bytearray(valid + bytes(24))
        struct.pack_into('<I', terminated, 4, len(terminated) - 8)
        cases.append(bytes(terminated))
        cases.extend(valid[:i] for i in range(len(valid)))
        for i in range(len(valid)):
            for mask in (1, 128):
                changed = bytearray(valid)
                changed[i] ^= mask
                cases.append(bytes(changed))
        expected = bytearray()
        for blob in cases:
            try:
                BUILD['parse'](blob)
                expected.append(1)
            except ValueError:
                expected.append(0)
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            cfile, exe = work/'parser.c', work/'parser.exe'
            cfile.write_text(source)
            subprocess.run([compiler, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'firmware/xnup'), str(cfile), '-o', str(exe)], check=True)
            result = subprocess.run([str(exe)], input=b''.join(struct.pack('<I', len(b)) + b for b in cases),
                                    capture_output=True, check=True, timeout=15)
            self.assertEqual(result.stdout, bytes(expected))
            print(f"XNUP C/Python agreement: {len(cases)} valid, mutated and truncated inputs")

    @unittest.skipUnless(QEMU.is_file(), 'QEMU aarch64 required')
    def test_qemu_executes_runtime_parser(self):
        llvm = Path('C:/Users/Alivn/Android/Sdk/ndk/28.0.13004108/toolchains/llvm/prebuilt/windows-x86_64/bin')
        clang = llvm/'clang.exe'
        if not clang.is_file():
            self.skipTest('AArch64 clang required')
        valid = BUILD['pack']([('loader.efi', b'fixture'), ('kernel', b'kernel'),
                               ('ramdisk', b'root'), ('cmdline', b'-v\0')])
        bad_size = bytearray(valid)
        struct.pack_into('<I', bad_size, 8 + 16, 0xffffffff)
        cases = [(valid, 'ACCEPT'), (bytes(bad_size), 'REJECT'), (valid[:-1], 'REJECT')]
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            for index, (blob, verdict) in enumerate(cases):
                elf, payload = work/f'probe{index}.elf', work/f'payload{index}.bin'
                payload.write_bytes(blob)
                subprocess.run([str(clang), '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-mgeneral-regs-only', '-mstrict-align',
                                '-fno-stack-protector', '-nostdlib', '-Wall', '-Wextra', '-Werror',
                                '-Wl,-Ttext,0x40400000', '-Wl,-e,_start',
                                f'-DNX_TEST_PAYLOAD_BYTES={len(blob)}',
                                str(ROOT/'firmware/xnup/ParserProbe.c'), '-o', str(elf)], check=True)
                result = subprocess.run([str(QEMU), '-machine', 'virt', '-cpu', 'cortex-a72',
                    '-m', '256M', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                    '-semihosting-config', 'enable=on,target=native',
                    '-device', f'loader,file={elf},cpu-num=0',
                    '-device', f'loader,file={payload},addr=0x48000000,force-raw=on'],
                    capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                self.assertIn(f'NX769J XNUP parser {verdict}'.encode(), result.stdout + result.stderr)
                print((result.stdout + result.stderr).decode(errors='replace').strip())

    def test_candidate_binary_abis(self):
        pe = bytearray(512)
        pe[:2] = b'MZ'
        struct.pack_into('<I', pe, 60, 64)
        pe[64:68] = b'PE\0\0'
        struct.pack_into('<HH', pe, 68, 0xaa64, 1)
        struct.pack_into('<H', pe, 84, 112)
        struct.pack_into('<H', pe, 88, 0x20b)
        struct.pack_into('<H', pe, 156, 10)
        kernel = bytearray(1024)
        struct.pack_into('<8I', kernel, 0, 0xfeedfacf, 0x100000c, 0x80000002, 2, 2, 360, 0, 0)
        struct.pack_into('<II16s4Q4I', kernel, 32, 0x19, 72, b'__TEXT',
                         0xfffffff007004000, 1024, 0, 1024, 5, 5, 0, 0)
        struct.pack_into('<4I', kernel, 104, 5, 288, 6, 68)
        struct.pack_into('<Q', kernel, 104 + 272, 0xfffffff007004200)
        ramdisk = bytearray(4096)
        struct.pack_into('<4sIQ', ramdisk, 32, b'NXSB', 4096, 1)
        members = {'loader.efi': bytes(pe), 'kernel': bytes(kernel), 'ramdisk': bytes(ramdisk)}
        self.assertFalse(BUILD['validate_boot_inputs'](members)['runtime_qualified'])
        kernel_abi = bytearray(kernel)
        struct.pack_into('<I', kernel_abi, 8, 0xc0000002)
        self.assertFalse(BUILD['validate_boot_inputs'](dict(members, kernel=bytes(kernel_abi)))['runtime_qualified'])
        for name in members:
            corrupt = dict(members, **{name: b'placeholder'})
            with self.subTest(member=name), self.assertRaises(ValueError):
                BUILD['validate_boot_inputs'](corrupt)
        for offset, value in ((12, 12), (32 + 4, 7), (104 + 4, 0xffffffff)):
            bad = bytearray(kernel)
            struct.pack_into('<I', bad, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                BUILD['validate_boot_inputs'](dict(members, kernel=bytes(bad)))

    def test_cli_rejects_output_alias_before_writing(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            source = work/'source.bin'
            source.write_bytes(b'preserve')
            command = [sys.executable, '-B', str(ROOT/'scripts/build-nx769j-xnup.py'),
                       '--loader', str(source), '--kernel', str(source), '--ramdisk', str(source),
                       '--output', str(source), '--manifest', str(work/'manifest.json'), '--overwrite']
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('preserve input files', result.stderr)
            self.assertEqual(source.read_bytes(), b'preserve')
            self.assertFalse((work/'manifest.json').exists())

    def test_build_cli_manifest(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for label, data in (('loader', b'L' * 31), ('kernel', b'K' * 77), ('ramdisk', b'R' * 19)):
                (root / label).write_bytes(data)
            out, manifest = root / 'payload.bin', root / 'manifest.json'
            args = argparse.Namespace(device='NX769J', loader=root/'loader', kernel=root/'kernel',
                ramdisk=root/'ramdisk', cmdline='serial=3 nx769j-bringup=power', member=[], profile='power',
                output=out, manifest=manifest, limit=BUILD['DEFAULT_LIMIT'], vendor_boot_stock=None,
                vendor_boot_out=None, overwrite=False)
            blob, report = BUILD['build'](args)
            self.assertEqual(BUILD['parse'](blob)['bytes'], len(blob))
            self.assertEqual(report['device'], 'NX769J')
            self.assertEqual(report['target']['os'], 'ios-27.0.1-24A446')
            self.assertIn('nx769j-bringup=power', report['cmdline'])
            self.assertNotIn('SM8750', json.dumps(report))

    @unittest.skipUnless(STOCK.is_file(), 'NX769J stock vendor_boot not available')
    def test_vendor_boot_roundtrip(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root/'loader').write_bytes(b'L' * 4096)
            (root/'kernel').write_bytes(b'K' * 8192)
            (root/'ramdisk').write_bytes(b'R' * 4096)
            out, manifest, vboot = root/'payload.bin', root/'manifest.json', root/'vendor_boot.img'
            args = argparse.Namespace(device='NX769J', loader=root/'loader', kernel=root/'kernel',
                ramdisk=root/'ramdisk', cmdline='serial=3', member=[], profile='ufs',
                output=out, manifest=manifest, limit=BUILD['DEFAULT_LIMIT'], vendor_boot_stock=STOCK,
                vendor_boot_out=vboot, overwrite=False)
            blob, report = BUILD['build'](args)
            self.assertEqual(vboot.stat().st_size, 100663296)
            self.assertEqual(report['vendor_boot']['ramdisk_bytes'], len(blob))
            module = BUILD['_vendor_boot_module']()
            parsed = module.parse(vboot.read_bytes())
            self.assertEqual(parsed['ramdisk'], blob)
            self.assertEqual(parsed['dtb'], module.parse(STOCK.read_bytes())['dtb'])
            self.assertNotEqual(report['vendor_boot']['image_sha256'], report['vendor_boot']['stock_sha256'])

    @unittest.skipUnless(QEMU.is_file(), 'QEMU aarch64 not available')
    def test_qemu_loader_memory_smoke(self):
        blob = BUILD['pack']([('loader.efi', b'loader'), ('kernel', b'kernel'), ('ramdisk', b'root'),
                              ('cmdline', b'console=tty0\0')])
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            src, dump = root/'payload.bin', root/'dump.bin'
            src.write_bytes(blob)
            cmd = [str(QEMU), '-machine', 'virt', '-cpu', 'max', '-m', '256M', '-display', 'none',
                   '-monitor', 'stdio', '-S', '-device', f'loader,file={src},addr=0x48000000,force-raw=on']
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, text=True)
            try:
                time.sleep(0.7)
                proc.stdin.write(f'pmemsave 0x48000000 {len(blob)} {dump}\n')
                proc.stdin.flush()
                for _ in range(100):
                    if dump.is_file() and dump.stat().st_size == len(blob):
                        break
                    time.sleep(0.1)
                proc.stdin.write('quit\n')
                proc.stdin.flush()
                proc.stdin.close()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill(); proc.wait(timeout=5)
            self.assertTrue(dump.is_file())
            self.assertEqual(dump.read_bytes(), blob)


if __name__ == '__main__':
    unittest.main()
