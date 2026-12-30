#!/usr/bin/env python3
"""Compile and execute the resident loader's native Mach-O segment stager."""
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACK = runpy.run_path(str(ROOT/'scripts/build-nx769j-xnup.py'))['pack']
QEMU = Path('C:/Program Files/qemu/qemu-system-aarch64.exe')
LLVM = Path('C:/Users/Alivn/Android/Sdk/ndk/28.0.13004108/toolchains/llvm/prebuilt/windows-x86_64/bin')


def kernel_fixture():
    blob = bytearray(1024)
    struct.pack_into('<8I', blob, 0, 0xfeedfacf, 0x100000c, 0x80000002, 2, 3, 432, 0, 0)
    struct.pack_into('<II16s4Q4I', blob, 32, 0x19, 72, b'__TEXT',
                     0xfffffff007004000, 4096, 0, 528, 5, 5, 0, 0)
    struct.pack_into('<II16s4Q4I', blob, 104, 0x19, 72, b'__DATA',
                     0xfffffff007005000, 128, 544, 4, 3, 3, 0, 0)
    struct.pack_into('<4I', blob, 176, 5, 288, 6, 68)
    struct.pack_into('<Q', blob, 448, 0xfffffff007004200)
    # AArch64 mov x0, #0x769; ret. This fixture makes no PAC claims.
    struct.pack_into('<II', blob, 512, 0xd280ed20, 0xd65f03c0)
    blob[544:548] = bytes((1, 2, 3, 4))
    return blob


def threaded_fixture():
    original = kernel_fixture()
    blob = bytearray(original)
    blob[184:544] = original[104:464]
    struct.pack_into('<I',blob,20,512)
    struct.pack_into('<I',blob,36,152)
    struct.pack_into('<I',blob,96,1)
    struct.pack_into('<Q',blob,80,640)
    struct.pack_into('<Q',blob,224,800)
    struct.pack_into('<Q',blob,528,0xfffffff007004260)
    blob[104:184] = bytes(80)
    struct.pack_into('<16s16sQQI',blob,104,b'__thread_starts',b'__TEXT',0xfffffff007004258,8,600)
    struct.pack_into('<II',blob,600,1,0xffffffff)
    return blob


class NativeLoaderTests(unittest.TestCase):
    def test_staging_bounds_and_bss(self):
        cc = shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            exe = Path(name)/'macho.exe'
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'firmware/xnup'),
                            str(ROOT/'package/tests/Nx769jMachO.c'), '-o', str(exe)], check=True)
            result = subprocess.run([str(exe)], capture_output=True, check=True)
            self.assertIn(b'no-partial-write checks passed', result.stdout)
            print(result.stdout.decode().strip())

    @unittest.skipUnless(QEMU.is_file() and (LLVM/'clang.exe').is_file(), 'ARM64 QEMU/clang required')
    def test_xnup_stage_and_execute(self):
        good = kernel_fixture()
        overlap = bytearray(good)
        struct.pack_into('<Q', overlap, 128, 0xfffffff007004000)
        tail = bytearray(good)
        struct.pack_into('<Q', tail, 144, 1023)
        entry = bytearray(good)
        struct.pack_into('<Q', entry, 448, 0xfffffff007005000)
        fixups = bytearray(good)
        struct.pack_into('<II', fixups, 16, 4, 448)
        struct.pack_into('<4I', fixups, 464, 0x80000034, 16, 600, 28)
        cases = [('valid', good, 'STAGED_ENTRY_RETURNED'),
                 ('overlap', overlap, 'REJECT_UNCHANGED'), ('file-tail', tail, 'REJECT_UNCHANGED'),
                 ('bad-entry', entry, 'REJECT_UNCHANGED'), ('fixups', fixups, 'FIXUPS_PENDING'),
                 ('threaded', threaded_fixture(), 'SELF_RELOCATION_PENDING')]
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            # All fixture kernels have the same size, so compile the guest once.
            blob = PACK([('kernel', bytes(good))])
            elf = work/'probe.elf'
            subprocess.run([str(LLVM/'clang.exe'), '--target=aarch64-none-elf', '-O2',
                '-ffreestanding', '-mgeneral-regs-only', '-mstrict-align', '-fno-stack-protector', '-nostdlib',
                '-Wall', '-Wextra', '-Werror', '-Wl,-Ttext,0x40400000', '-Wl,-e,_start',
                f'-DNX_TEST_PAYLOAD_BYTES={len(blob)}',
                str(ROOT/'firmware/xnup/MachOProbe.c'), '-o', str(elf)], check=True)
            for case, kernel, expected in cases:
                payload = work/(case+'.bin')
                payload.write_bytes(PACK([('kernel', bytes(kernel))]))
                result = subprocess.run([str(QEMU), '-machine', 'virt', '-cpu', 'cortex-a72',
                    '-m', '256M', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                    '-semihosting-config', 'enable=on,target=native',
                    '-device', f'loader,file={elf},cpu-num=0',
                    '-device', f'loader,file={payload},addr=0x48000000,force-raw=on'],
                    capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                output = result.stdout + result.stderr
                self.assertIn(f'NX769J MachO probe {expected}'.encode(), output, case)
                print(case, output.decode(errors='replace').strip())


if __name__ == '__main__':
    unittest.main()
