#!/usr/bin/env python3
"""Check the resident loader boot_args against XNU 12377 and ARM64 execution."""
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = runpy.run_path(str(ROOT/'scripts/test_nx769j_native_loader.py'))
QEMU, LLVM, PACK = NATIVE['QEMU'], NATIVE['LLVM'], NATIVE['PACK']
XNU_BOOT = '/home/alivn/unixnu-out/r104-preflight/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree/.cache/xnu-work/pexpert/pexpert/arm64/boot.h'


class BootArgsTests(unittest.TestCase):
    def test_ranges_commands_and_unchanged_failures(self):
        cc = shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            exe = Path(name)/'args.exe'
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                '-I', str(ROOT/'firmware/xnup'), str(ROOT/'package/tests/Nx769jBootArgs.c'),
                '-o', str(exe)], check=True)
            result = subprocess.run([str(exe)], capture_output=True, check=True)
            self.assertIn(b'18 refusals preserve output', result.stdout)
            print(result.stdout.decode().strip())

    @unittest.skipUnless((LLVM/'clang.exe').is_file() and shutil.which('wsl.exe'), 'ARM64 clang and WSL required')
    def test_actual_xnu_header_abi(self):
        source = subprocess.check_output(['wsl.exe', '-e', 'cat', XNU_BOOT])
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            (work/'original.h').write_bytes(source)
            for stub in ('consistent_debug.h', 'protos.h'):
                path = work/'pexpert/arm'/stub
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('/* Unused platform declarations for a structure ABI audit. */')
            fields = {'revision':'Revision', 'version':'Version', 'virtual_base':'virtBase',
                'physical_base':'physBase', 'memory_size':'memSize', 'top_of_kernel_data':'topOfKernelData',
                'video':'Video', 'machine_type':'machineType', 'device_tree':'deviceTreeP',
                'device_tree_bytes':'deviceTreeLength', 'command_line':'CommandLine',
                'boot_flags':'bootFlags', 'memory_size_actual':'memSizeActual'}
            text = '#include <stdint.h>\n#include <stddef.h>\n#include "original.h"\n#include "Nx769jBootArgs.h"\n'
            text += '_Static_assert(sizeof(struct nx_boot_args) == sizeof(boot_args), "size");\n'
            for local, original in fields.items():
                text += f'_Static_assert(offsetof(struct nx_boot_args, {local}) == offsetof(boot_args, {original}), "{local}");\n'
            (work/'abi.c').write_text(text)
            subprocess.run([str(LLVM/'clang.exe'), '--target=aarch64-none-elf', '-std=c11',
                '-Wall', '-Wextra', '-Werror', '-I', str(work), '-I', str(ROOT/'firmware/xnup'),
                '-c', str(work/'abi.c'), '-o', str(work/'abi.o')], check=True)
            print('XNU 12377 actual boot.h: all 13 boot_args offsets and size match')

    @unittest.skipUnless(QEMU.is_file() and (LLVM/'clang.exe').is_file(), 'ARM64 QEMU/clang required')
    def test_xnup_macho_boot_args_entry(self):
        kernel = NATIVE['kernel_fixture']()
        # ldr x0, [x0, #24]; ret -- read memSize through the real x0 argument.
        struct.pack_into('<II', kernel, 512, 0xf9400c00, 0xd65f03c0)
        payload = PACK([('kernel', bytes(kernel)), ('cmdline', b'-v serial=3\0')])
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            path = work/'payload.bin'; path.write_bytes(payload)
            for refusal in (False, True):
                elf = work/f'probe-{int(refusal)}.elf'
                command = [str(LLVM/'clang.exe'), '--target=aarch64-none-elf', '-O2',
                    '-ffreestanding', '-mgeneral-regs-only', '-mstrict-align', '-fno-stack-protector',
                    '-nostdlib', '-Wall', '-Wextra', '-Werror', '-Wl,-Ttext,0x40400000', '-Wl,-e,_start',
                    f'-DNX_TEST_PAYLOAD_BYTES={len(payload)}']
                if refusal:
                    command.append('-DNX_TEST_BAD_LAYOUT=1')
                subprocess.run([*command, str(ROOT/'firmware/xnup/BootArgsProbe.c'), str(ROOT/'firmware/xnup/ProbeMemory.c'), '-o', str(elf)], check=True)
                result = subprocess.run([str(QEMU), '-machine', 'virt', '-cpu', 'cortex-a72',
                    '-m', '256M', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                    '-semihosting-config', 'enable=on,target=native',
                    '-device', f'loader,file={elf},cpu-num=0',
                    '-device', f'loader,file={path},addr=0x48000000,force-raw=on'],
                    capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                output = result.stdout + result.stderr
                expected = b'REJECT_UNCHANGED' if refusal else b'ARGS_ENTRY_RETURNED'
                self.assertIn(expected, output)
                print(output.decode(errors='replace').strip())


if __name__ == '__main__':
    unittest.main()
