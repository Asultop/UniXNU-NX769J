"""Exercise the NX769J entry CRC continuation and optional saved-pair tails.

The default fixture uses synthetic bytes. The --tails path consumes the
verified entry and a local reference pair using the existing QEMU harness.
Neither mode modifies the input files or accesses a device.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib


HERE = Path(__file__).resolve().parent
ENTRY = HERE.parent / 'firmware/power-on/entry.c'
LLVM = Path('C:/Users/Alivn/Android/Sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/windows-x86_64/bin')
CLANG = str(LLVM/'clang.exe') if os.name == 'nt' else shutil.which('clang')
QEMU = shutil.which('qemu-system-aarch64')


def fixture():
    code = ENTRY.read_text(encoding='utf-8')
    crc = code[code.index('static uint32_t crc32_extend('):code.index('void *validate_abl(')]
    data = bytes((i*97+43) & 255 for i in range(4128))
    rows = []
    for start in range(8):
        for split in range(8):
            for tail in (0, 1, 2, 7, 8, 9, 15, 16, 23, 24, 31, 32, 33, 63, 64, 65, 4099):
                part = data[start:start+split+tail]
                rows.append(f'{{{start},{split},{tail},{zlib.crc32(part)}u}}')
    prelude = '#include <stdint.h>\n#include <stddef.h>\n'
    cases = 'static const struct { unsigned start, split, tail, crc; } cases[] = {\n'
    return prelude + crc + cases + ',\n'.join(rows) + '\n};\n' + PROBE, len(rows)


PROBE = r'''
static __attribute__((noreturn)) void finish(const char *msg, unsigned status) {
    while (*msg) *(volatile uint32_t *)0x09000000=(uint8_t)*msg++;
    const uint64_t args[2]={0x20026,status};
    register uint64_t op __asm__("x0")=0x20;
    register const uint64_t *arg __asm__("x1")=args;
    __asm__ volatile("hlt #0xf000" : "+r"(op) : "r"(arg) : "memory");
    for (;;) __asm__ volatile("wfe");
}
void probe(void) {
    uint64_t sctlr;
    __asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
    __asm__ volatile("msr sctlr_el1, %0\nisb" :: "r"(sctlr|2) : "memory");
    _Alignas(8) uint8_t data[4128];
    for (unsigned i=0;i<sizeof(data);++i) data[i]=(uint8_t)(i*97+43);
    for (unsigned i=0;i<sizeof(cases)/sizeof(*cases);++i) {
        const uint8_t *p=data+cases[i].start;
        unsigned n=cases[i].split, tail=cases[i].tail;
        uint32_t a=crc32(p,n);
        if (crc32_extend(a,p+n,tail)!=cases[i].crc || crc32(p,n+tail)!=cases[i].crc)
            finish("FAIL entry CRC\n",1);
    }
    finish("PASS entry CRC\n",0);
}
__asm__(".text\n.global _start\n_start:\nldr x0, =0x40f00000\nmov sp, x0\nbl probe\n");
'''


class PowerEntryCrc(unittest.TestCase):
    @unittest.skipUnless(QEMU and CLANG and Path(CLANG).is_file(), 'requires Clang and AArch64 QEMU')
    def test_strict_alignment(self):
        source, count = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            c, elf = folder/'probe.c', folder/'probe.elf'
            c.write_text(source, encoding='ascii')
            subprocess.run([CLANG, '--target=aarch64-none-elf', '-march=armv8-a+crc', '-Os',
                            '-mstrict-align', '-mgeneral-regs-only', '-fno-stack-protector',
                            '-ffreestanding', '-fno-builtin', '-nostdlib', '-Wall', '-Wextra', '-Werror',
                            '-Wl,-Ttext,0x40400000', '-Wl,-e,_start', c, '-o', elf], check=True, timeout=30)
            result = subprocess.run([QEMU, '-machine', 'virt', '-cpu', 'cortex-a72', '-m', '64M',
                                     '-nic', 'none', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                                     '-semihosting-config', 'enable=on,target=native',
                                     '-device', f'loader,file={elf},cpu-num=0'],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b'PASS entry CRC', result.stdout)
            print(f'PASS {count} alignment and split vectors')


def tails():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--tails', action='store_true')
    for name in ('llvm-bin', 'abl-fdt', 'reference', 'verified', 'qemu'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    tool = runpy.run_path(str(HERE/'verify-nx769j-power-entry.py'))
    entry = (args.verified/'entry.bin').read_bytes()
    receipt = json.loads((args.verified/'verification.json').read_bytes())
    bundle, vendor, n = tool['packed_pair'](args.reference)
    tool['check'](sha256(entry).hexdigest() == receipt['entry_sha256'] and
                  tool['inspect_entry'](entry) == receipt['layout'] and
                  sha256(bundle).hexdigest() == receipt['reference_bundle_sha256'] and
                  sha256(args.abl_fdt.read_bytes()).hexdigest() == receipt['abl_fdt_sha256'],
                  'Use the same verified entry, reference bundle and ABL FDT')
    for name, split, tail in (
            ('android-only', False, b''),
            ('android-only-tail', False, bytes(range(33))),
            ('split-tail-1', True, b'\x9d'),
            ('split-tail-66', True, bytes(range(66))),
            ('split-tail-page', True, bytes(range(256))*16 + b'\x01\xff\x93')):
        data = (vendor if split else vendor[n:]) + tail
        with tempfile.TemporaryDirectory(dir=args.verified.parent) as tmp:
            result = tool['emulate'](args, bundle, data, n if split else 0, entry, name, Path(tmp))
        tool['check'](all(result[key] for key in ('crc','guards','entry_time','bootshim')), name)
        print(f'PASS {name} initrd_crc={zlib.crc32(vendor[n:]+tail):08x}', flush=True)


if __name__ == '__main__':
    if '--tails' in sys.argv:
        tails()
    else:
        unittest.main()
