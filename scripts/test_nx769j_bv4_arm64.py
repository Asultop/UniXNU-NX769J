"""Run the linked arm64e bv41 routine on a QEMU virt CPU, without booting a disk."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile


def entry(image):
    """A flat map preserves the relative addresses used by the linked kernel."""
    magic, cpu, sub, kind, num = struct.unpack_from('<5I', image)
    if (magic, cpu, sub & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 2):
        raise ValueError('expected a standalone arm64e kernel')
    pos = 32
    base = text = sym = None
    for _ in range(num):
        command, size = struct.unpack_from('<II', image, pos)
        if command == 0x19:
            name, address, _, off, length = struct.unpack_from('<16s4Q', image, pos+8)
            if name.rstrip(b'\0') == b'__TEXT':
                base = address
                if off:
                    raise ValueError('unexpected source offset')
            if name.rstrip(b'\0') == b'__TEXT_EXEC':
                if not base or address - base != off or off + length > len(image):
                    raise ValueError('unsupported kernel mapping')
                text = (address, address + length)
        if command == 2:
            sym = struct.unpack_from('<4I', image, pos+8)
        pos += size
    if not sym or not text or len(image) >= 0x3000000:
        raise ValueError('missing symbols or unsupported size')
    table, count, strings, nbytes = sym
    found = []
    for i in range(count):
        name, typ, section, _, address = struct.unpack_from('<IBBHQ', image, table + i*16)
        if (typ & 0xee) == 0x0e and section and name < nbytes and text[0] <= address < text[1]:
            if image.startswith(b'_nx_bv4_decode\0', strings+name):
                found.append(address-base)
    offset, = found
    return 0x41000000 + offset


def cases(stream):
    """Use independently digested full-file references. No device path is required."""
    import lz4.block
    result = bytearray()
    files = pieces = 0
    while head := stream.read(12):
        _, attr_size, fork_size = struct.unpack('<III', head)
        if not 16 <= attr_size <= 3802 or fork_size > 4 << 20:
            raise ValueError('bad fixture size')
        attr = stream.read(attr_size)
        fork = stream.read(fork_size)
        digest = stream.read(32)
        magic, kind, size = struct.unpack_from('<IIQ', attr)
        if magic != 0x636d7066 or kind not in (15, 16) or not 0 < size <= 4 << 20:
            raise ValueError('invalid fixture')
        chunks = (size + 65535) // 65536
        if kind == 15:
            frames = [attr[16:]]
        else:
            offsets = struct.unpack_from('<%dI' % (chunks + 1), fork)
            frames = [fork[a:b] for a, b in zip(offsets, offsets[1:])]
        reference = hashlib.sha256()
        total = 0
        for frame in frames:
            n = min(65536, size-total)
            plain = lz4.block.decompress(frame[12:-4], uncompressed_size=n)
            if len(plain) != n or not 16 < len(frame) <= 65537:
                raise ValueError('bad piece')
            reference.update(plain)
            result.extend(struct.pack('<II', len(frame), n) + frame + plain)
            if len(result) > 96 << 20:
                raise ValueError('QEMU fixture too large')
            total += n
            pieces += 1
        if total != size or reference.digest() != digest:
            raise ValueError('wrong logical digest')
        files += 1
    if not files:
        raise ValueError('no files')
    return files, pieces, struct.pack('<I', pieces) + result


HARNESS = r"""
typedef unsigned char byte;
typedef unsigned long word;
typedef int (*decoder)(const byte *, word, word, byte *);
static unsigned load32(const byte *p) {
    return p[0] | ((unsigned)p[1]<<8) | ((unsigned)p[2]<<16) | ((unsigned)p[3]<<24);
}
static void message(const char *s) {
    register word op __asm__("x0") = 4;
    register word data __asm__("x1") = (word)s;
    __asm__ volatile("hlt #0xf000" : "+r"(op),"+r"(data) :: "memory");
}
static int verify(void) {
    const byte *p = (const byte *)0x44000000;
    byte *dst = (byte *)0x40800000;
    decoder decode = (decoder)DECODE;
    unsigned count = load32(p);
    p += 4;
    if (!count) return 1;
    while (count--) {
        unsigned len = load32(p), n = load32(p+4);
        p += 8;
        dst[-1] = dst[n+1] = 0x9a;
        if (decode(p,len,n,dst) || dst[-1]!=0x9a || dst[n+1]!=0x9a) return 2;
        for (unsigned i=0; i<n; i++) if (dst[i]!=p[len+i]) return 3;
        if (!decode(p,len-1,n,dst) || !decode(p,len,n-1,dst)) return 4;
        p += len+n;
    }
    return 0;
}
void main_c(void) {
    int failed = verify();
    message(failed ? "BV41_FAILED\n" : "BV41_ARM64_PASS\n");
    word result[2] = {0x20026, (word)failed};
    register word op __asm__("x0") = 0x20;
    register word data __asm__("x1") = (word)result;
    __asm__ volatile("hlt #0xf000" : "+r"(op),"+r"(data) :: "memory");
    for (;;) __asm__ volatile("wfi");
}
__asm__(".section .text.start,\"ax\"\n.global _start\n_start:\n"
    "mov x0,#0x40400000\nmov sp,x0\n"
    "mov x0,#0x300000\nmsr cpacr_el1,x0\n"
    // Map RAM as normal memory. MMU-off device memory faults on unaligned LDP.
    "mov x0,#0x40700000\nldr x1,=0x40000701\nstr x1,[x0,#8]\ndsb sy\n"
    "msr ttbr0_el1,x0\nmov x1,#0x44\nmsr mair_el1,x1\n"
    "ldr x1,=0x800020\nmsr tcr_el1,x1\nisb\ntlbi vmalle1\ndsb sy\nisb\n"
    "mrs x0,sctlr_el1\norr x0,x0,#0xc0000000\norr x0,x0,#1\n"
    "msr sctlr_el1,x0\nisb\nb main_c\n");
"""


def run(kernel, stream, qemu, clang, linker):
    blob = kernel.read_bytes()
    addr = entry(blob)
    files, pieces, data = cases(stream)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder/'payload').write_bytes(data)
        (folder/'kernel').write_bytes(blob)
        (folder/'run.c').write_text(HARNESS)
        (folder/'ld').write_text('ENTRY(_start) SECTIONS { . = 0x40080000; '
                                 '.text : { *(.text.start) *(.text*) } .rodata : { *(.rodata*) } }')
        subprocess.run([clang, '--target=aarch64-none-elf', '-O2', '-ffreestanding',
                        '-fno-stack-protector', '-mgeneral-regs-only', '-mstrict-align',
                        '-DDECODE='+hex(addr), '-c', 'run.c', '-o', 'run.o'], cwd=folder, check=True)
        subprocess.run([linker, '-T', 'ld', '--oformat=binary', 'run.o', '-o', 'run.bin'],
                       cwd=folder, check=True)
        cmd = [qemu, '-machine', 'virt', '-cpu', 'max', '-m', '256M', '-smp', '1',
               '-nographic', '-monitor', 'none', '-serial', 'none', '-nic', 'none',
               '-no-reboot', '-semihosting-config', 'enable=on,target=native',
               '-kernel', 'run.bin', '-device', 'loader,file=kernel,addr=0x41000000,force-raw=on',
               '-device', 'loader,file=payload,addr=0x44000000,force-raw=on']
        test = subprocess.run(cmd, capture_output=True, cwd=folder, timeout=35)
        output = test.stdout + test.stderr
        if test.returncode or b'BV41_ARM64_PASS' not in output or b'BV41_FAILED' in output:
            raise ValueError((test.returncode, output[-400:]))
    return {'kernel': hashlib.sha256(blob).hexdigest(), 'routine': hex(addr), 'files': files,
            'pieces': pieces, 'rejections': pieces * 2, 'matched': True, 'device_write': False}


if __name__ == '__main__':
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-aarch64')
    parser.add_argument('--clang', default='clang')
    parser.add_argument('--linker', default='ld.lld')
    args = parser.parse_args()
    print(json.dumps(run(stream=sys.stdin.buffer, **vars(args)), indent=2))
