#!/usr/bin/env python3
"""Check 24A446 shadow packing against a local arm64e kernel.

    python3 scripts/verify-nx769j-hfs-lz4.py RUN --compare BASELINE
    python3 scripts/verify-nx769j-hfs-lz4.py RUN --link-only

RUN contains kernel.macho, kernel.unstripped and release-src/. For a saved
run with candidate/kernel.macho, pass --xnu pointing to the matching release-src.
Link checks use llvm-nm. Full runs also need Python 3.9+, Unicorn 2, pyelftools,
liblz4.so.1, clang++ and ld.lld on Linux or WSL. Only temporary files are built.

The linked HFS calls are checked statically. The emulator runs the unmodified
kernel codec twice, directly and through this checkout's Nx769jHfsShadow.h
compiled for AArch64 with simulated allocations. No device or boot is involved.
"""

import argparse
from collections import Counter
import ctypes
import hashlib
import json
from pathlib import Path
import random
import struct
import subprocess
import tempfile


STORAGE = Path(__file__).resolve().parents[1] / 'package/storage'
SLIDE = 0xfffffff000000000
ENCODE = '_lz4raw_encode_buffer'
DECODE = '_lz4raw_decode_buffer'
# Both memcpy and memmove resolve to the same code in this kernel.
CALLS = {
    ENCODE: ['_lz4_encode_2gb'],
    DECODE: ['_lz4_decode_asm', '_lz4_decode'],
    '_lz4_decode': ['_memmove', '_memmove'],
    '_lz4_encode_2gb': [], '_lz4_decode_asm': [], '_memmove': [],
    '_memset': [], '_bzero': [], '_memcmp': [], '_bcmp': [],
}
HFS = {
    'OwnerTransfer::write(': [ENCODE, DECODE],
    'OwnerTransfer::read(': [DECODE],
    'nx_shadow::Disk::reserve(': [DECODE],
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def executable(raw):
    magic, cpu, subtype, kind, count, size = struct.unpack_from('<6I', raw)
    require((magic, cpu, subtype & 0xff, kind) == (0xfeedfacf, 0x100000c, 2, 2),
            'expected an arm64e Mach-O executable')
    pos = 32
    for _ in range(count):
        cmd, length = struct.unpack_from('<II', raw, pos)
        require(length >= 8 and pos + length <= 32 + size <= len(raw), 'bad Mach-O command')
        if cmd == 25 and raw[pos+8:pos+24].rstrip(b'\0') == b'__TEXT_EXEC':
            addr, limit, offset, n = struct.unpack_from('<4Q', raw, pos+24)
            require(length >= 72 and 0 < n <= limit and offset+n <= len(raw),
                    'bad __TEXT_EXEC extent')
            return addr - SLIDE, raw[offset:offset+n]
        pos += length
    raise ValueError('missing __TEXT_EXEC')


class Kernel:
    def __init__(self, run):
        saved = run.name == 'candidate' and (run.parent/'kernel.unstripped').is_file()
        self.root = run.parent if saved else run
        native = self.root/'kernel.unstripped'
        staged = self.root/'candidate/kernel.macho'
        image = (staged if staged.is_file() else run/'kernel.macho').read_bytes()
        self.digest = sha(image)
        metadata = self.root/'kernel.json'
        if metadata.is_file():
            require(json.loads(metadata.read_bytes())['candidate_sha256'] == self.digest,
                    'kernel.json does not describe the selected kernel')
        self.base, self.text = executable(image)
        require((self.base, self.text) == executable(native.read_bytes()),
                'kernel.unstripped and candidate executable text differ')
        listing = subprocess.check_output(['llvm-nm', '-n', '-C', '--defined-only', native], text=True)
        self.sym = {}
        for line in listing.splitlines():
            fields = line.split(maxsplit=2)
            if len(fields) == 3 and fields[1] in ('S', 's', 'T', 't'):
                addr = int(fields[0], 16) - SLIDE
                if self.base <= addr < self.base + len(self.text):
                    self.sym[fields[2]] = addr
        bounds = sorted(set(self.sym.values()))
        self.end = dict(zip(bounds, bounds[1:]))
        require(self.sym['_memcpy'] == self.sym['_memmove'], 'unexpected memcpy alias')
        self.edges = {}
        for name, targets in CALLS.items():
            calls = self.calls(name)
            require(list(calls.values()) == [self.sym[t] for t in targets],
                    f'unexpected BL targets in {name}')
            self.edges[name] = dict(zip(calls, targets))

    def code(self, name):
        addr = self.sym[name]
        return self.text[addr-self.base:self.end[addr]-self.base]

    def calls(self, name):
        # Resolve immediate BL instructions relative to their actual address.
        result = {}
        for i, (word,) in enumerate(struct.iter_unpack('<I', self.code(name))):
            if word >> 26 == 0x25:
                delta = ((word & 0x3ffffff) ^ 0x2000000) - 0x2000000
                result[4*i] = self.sym[name] + 4*(i+delta)
        return result

    def hfs_calls(self):
        wrappers = {self.sym[name]: name for name in (ENCODE, DECODE)}
        sites = {}
        for token, expected in HFS.items():
            names = [n for n in self.sym if token in n]
            require(len(names) == 1, f'expected one definition of {token}')
            name = names[0]
            found = {hex(SLIDE + self.sym[name] + off): wrappers[addr]
                     for off, addr in self.calls(name).items() if addr in wrappers}
            require(list(found.values()) == expected, f'unexpected shadow codec calls in {name}')
            sites[name] = found
        return sites

    def compare(self, other):
        require(self.edges == other.edges, 'codec call offsets or targets changed')
        relocated = []
        for name in CALLS:
            current, previous = self.code(name), other.code(name)
            require(len(current) == len(previous), f'{name} changed size')
            for off in range(0, len(current), 4):
                if current[off:off+4] != previous[off:off+4]:
                    # Only a previously verified call to the same symbol may move.
                    require(off in self.edges[name], f'{name}+{off:#x} changed')
                    relocated.append(f'{name}+{off:#x} -> {self.edges[name][off]}')
        return dict(baseline_sha256=other.digest, compared_functions=len(CALLS),
                    relocated_calls=relocated)


def inputs(rng):
    yield bytes(8192)
    yield b'\xff' * 8192
    yield rng.randbytes(8192)
    for n in (2, 3, 4, 5, 7, 8, 11, 15, 16, 17, 23, 31, 32, 33, 64, 119, 127, 128, 129,
              239, 255, 256, 257, 511, 512, 513, 768, 1024, 2048, 3072, 4096):
        yield (rng.randbytes(n) * (8192//n+1))[:8192]
    for n in (0, 1, 7, 15, 16, 18, 19, 23, 31, 32, 33, 127, 128, 129, 255, 256, 257,
              511, 512, 513, 1024, 2048, 3072, 3584, 4096, 6144, 8192):
        yield rng.randbytes(n) + bytes(8192-n)
        yield bytes(8192-n) + rng.randbytes(n)
    for i in range(16):
        yield b''.join(rng.randbytes(256) if rng.randint(0, 31) > 2*i else bytes(256)
                       for _ in range(32))
    # Sweep both sides of the one-page admission limit.
    for n in range(3896, 3968):
        yield rng.randbytes(n) + bytes(8192-n)
    for n in range(4030, 4070):
        yield bytes(8192-n) + rng.randbytes(n)


# The test calls the real Disk methods. Use a private arena for one table,
# one page group and one slab. Never issue a read to an underlying medium.
FIXTURE = r'''
#include <stddef.h>
#include <stdint.h>

alignas(64) static uint8_t arena[256*1024];
static uint8_t *workspace;
static size_t used, freed;

static void *IOMallocData(size_t n) {
    if (n == 32768) return workspace;
    if (n > sizeof(arena) - used) return nullptr;
    used += n;
    return arena + used - n;
}

static void IOFreeData(void *, size_t) { ++freed; }

#include "Nx769jHfsShadow.h"
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

extern "C" unsigned run_pair(uint8_t *work, uint8_t *src, uint8_t *change,
                             uint8_t *out, unsigned side) {
    workspace = work;
    used = freed = 0;
    nx_shadow::Disk disk;
    auto base = [](uint64_t, uint32_t, void *) { return false; };
    CHECK(disk.init());
    unsigned budget = disk.availableBlocks();
    CHECK(disk.write(40, 2, src));
    unsigned packed = disk.packed_pairs;
    CHECK(packed <= 1 && disk.recycled_pages == packed && disk.packed_total == packed);
    CHECK(disk.availableBlocks() == budget - 2 + packed);
    __builtin_memset(work, 0xa5, 32768);
    CHECK(disk.read(40, 2, out, base) && !__builtin_memcmp(out, src, 8192));
    CHECK(disk.read(41, 1, out, base) && !__builtin_memcmp(out, src + 4096, 4096));
    CHECK(disk.write(40 + side, 1, change));
    CHECK(!disk.packed_pairs && !disk.recycled_pages && disk.availableBlocks() == budget - 2);
    CHECK(disk.read(40, 2, out, base));
    CHECK(!__builtin_memcmp(out, side ? src : change, 4096));
    CHECK(!__builtin_memcmp(out + 4096, side ? change : src + 4096, 4096));
    disk.destroy();
    CHECK(freed == 4);
    return packed;
}
'''


def load_fixture(uc, kernel, xnu):
    from elftools.elf.elffile import ELFFile

    flags = ['-target', 'aarch64-none-elf', '-O2', '-ffreestanding', '-std=c++17',
             '-fno-exceptions', '-fno-rtti', '-Wall', '-Werror', '-DKERNEL=1', '-D__arm64__=1',
             '-DNX769J_HFS_SHADOW_GROW=1', '-DNX769J_HFS_SHADOW=1', '-DNX769J_HFS_SHADOW_PACK=1',
             '-I', STORAGE, '-I', xnu/'osfmk', '-I', xnu/'bsd']
    names = (ENCODE, DECODE, '_memcpy', '_memmove', '_memset', '_bzero', '_memcmp', '_bcmp')
    targets = [f'--defsym={n[1:]}={kernel.sym[n]:#x}' for n in names]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['clang++', *flags, '-x', 'c++', '-c', '-', '-o', 'pair.o'],
                       cwd=tmp, input=FIXTURE.encode(), check=True)
        subprocess.run(['ld.lld', '-m', 'aarch64elf', '-Ttext=0x08500000', '-e', 'run_pair',
                        'pair.o', *targets, '-o', 'pair'], cwd=tmp, check=True)
        with (Path(tmp)/'pair').open('rb') as f:
            elf = ELFFile(f)
            for section in elf.iter_segments():
                if section['p_type'] == 'PT_LOAD' and section['p_memsz']:
                    start = section['p_vaddr']
                    page = start & -4096
                    uc.mem_map(page, (start-page + section['p_memsz'] + 4095) & -4096)
                    if section['p_filesz']:
                        uc.mem_write(start, section.data())
            return elf.header['e_entry']


SOURCE, SLOT, WORK = 0x10001000, 0x11001000, 0x12001000
SP, STOP = 0x14004000, 0x15000000
OFFSETS = (0, 1, 7, 15, 63)


def emulate(kernel, xnu):
    import unicorn as u
    from unicorn import arm64_const as a

    lib = ctypes.CDLL('liblz4.so.1')
    uc = u.Uc(u.UC_ARCH_ARM64, u.UC_MODE_ARM)
    uc.ctl_set_cpu_model(a.UC_CPU_ARM64_MAX)
    uc.mem_map(kernel.base, len(kernel.text), u.UC_PROT_READ | u.UC_PROT_EXEC)
    uc.mem_write(kernel.base, kernel.text)
    for region in (SOURCE, SLOT, WORK):
        uc.mem_map(region-4096, 0xb000, u.UC_PROT_READ | u.UC_PROT_WRITE)
    uc.mem_map(SP-0x4000, 0x4000, u.UC_PROT_READ | u.UC_PROT_WRITE)
    encode, decode = kernel.sym[ENCODE], kernel.sym[DECODE]
    fixture = load_fixture(uc, kernel, xnu)
    rng = random.Random(341)
    rows = list(inputs(rng))
    cases = [(i % 64, offset, row) for offset in OFFSETS for i, row in enumerate(rows)]
    require(len(cases) == 1080, 'test corpus changed')

    def call(pc, *args):
        for i, value in enumerate(args):
            uc.reg_write(a.UC_ARM64_REG_X0 + i, value)
        uc.reg_write(a.UC_ARM64_REG_SP, SP)
        uc.reg_write(a.UC_ARM64_REG_LR, STOP)
        for i in range(8, 16):
            uc.reg_write(a.UC_ARM64_REG_Q0+i, 0x987abcdef7200000+i)
        uc.emu_start(pc, STOP, count=3000000)
        require(uc.reg_read(a.UC_ARM64_REG_PC) == STOP and uc.reg_read(a.UC_ARM64_REG_SP) == SP,
                f'unexpected return from {pc:#x}')
        for i in range(8, 16):
            require(uc.reg_read(a.UC_ARM64_REG_D0+i) == 0x987abcdef7200000+i,
                    f'callee changed d{i}')
        return uc.reg_read(a.UC_ARM64_REG_X0)

    # Only the assembly workers contain embedded constants and shuffle tables.
    lookups = [(kernel.sym[n], kernel.end[kernel.sym[n]])
               for n in ('_lz4_decode_asm', '_lz4_encode_2gb')]
    depth = 0

    def access(cpu, kind, addr, n, value, arg):
        nonlocal depth
        if SP-0x4000 <= addr and addr+n <= SP:
            depth = max(depth, SP-addr)
            return
        if kind == u.UC_MEM_READ and any(lo <= addr and addr+n <= hi for lo, hi in lookups):
            return
        for start, size, writable in allowed:
            if start <= addr and addr+n <= start+size and (writable or kind == u.UC_MEM_READ):
                return
        raise ValueError(f'out-of-range access at {cpu.reg_read(a.UC_ARM64_REG_PC):#x} '
                         f'to {addr:#x} size {n}')

    def unpack(src, size, dst):
        nonlocal allowed
        allowed = [(src, size, False), (dst, 8193, True)]
        actual = call(decode, dst, 8193, src, size, 0)
        require(actual <= 8193, 'invalid decode length')
        return bytes(uc.mem_read(dst, actual))

    watch = uc.hook_add(u.UC_HOOK_MEM_READ | u.UC_HOOK_MEM_WRITE, access)
    sizes = []
    pad = b'\xa5' * 32768
    for index, (skew, offset, row) in enumerate(cases):
        src, work = SOURCE+offset, WORK+skew
        scratch = (work+63) & -64
        encoded, decoded = scratch+8192, scratch+20480
        require(decoded+8193 <= work+32768, 'workspace too small')
        uc.mem_write(src, row)
        uc.mem_write(work, pad)
        allowed = [(src, 8192, False), (scratch, 8192, True), (encoded, 12288, True)]
        size = call(encode, encoded, 12288, src, 8192, scratch)
        require(0 < size <= 12288, f'encode failed at case {index}')
        sizes.append(size)
        compressed = bytes(uc.mem_read(encoded, size))
        independent = ctypes.create_string_buffer(8193)
        actual = lib.LZ4_decompress_safe(compressed, independent, size, 8193)
        require(actual == 8192 and independent.raw[:8192] == row, f'liblz4 mismatch at case {index}')
        if size <= 4096:
            require(unpack(encoded, size, decoded) == row, f'preflight failed at case {index}')
            uc.mem_write(SLOT, compressed)
            uc.mem_write(work, pad)
            require(unpack(SLOT, size, decoded) == row, f'slot read failed at case {index}')

    lengths = {}
    for n in (8191, 8192, 8193, 8194):
        data = b'A' * n
        buf = ctypes.create_string_buffer(4096)
        size = lib.LZ4_compress_default(data, buf, n, 4096)
        require(size > 0, 'liblz4 length fixture failed')
        uc.mem_write(SLOT, buf.raw[:size])
        result = unpack(SLOT, size, WORK+20480)
        require(result == data[:8193], f'length mismatch at {n}')
        lengths[n] = len(result)
    uc.hook_del(watch)

    calls = Counter()

    def entry(cpu, addr, size, arg):
        args = [cpu.reg_read(a.UC_ARM64_REG_X0+i) for i in range(5)]
        if addr == encode:
            require(args == [scratch+8192, 12288, src, 8192, scratch], 'bad header encode arguments')
            calls['encode'] += 1
        else:
            dst, cap, encoded_src, n, aux = args
            require(dst == scratch+20480 and cap == 8193 and aux == 0 and 0 < n == expected <= 4096,
                    'bad header decode arguments')
            calls['preflight' if encoded_src == scratch+8192 else 'unpack'] += 1

    for addr in (encode, decode):
        uc.hook_add(u.UC_HOOK_CODE, entry, begin=addr, end=addr)
    # Re-translate the codec after replacing the direct test's memory hooks.
    uc.ctl_flush_tb()
    replacements = [0, 0]
    for index, (skew, offset, row) in enumerate(cases):
        src, work = SOURCE+offset, WORK+skew
        scratch = (work+63) & -64
        expected = sizes[index]
        side = (index % len(rows) + offset) & 1
        replacements[side] += 1
        uc.mem_write(src, row)
        uc.mem_write(SOURCE+16384, rng.randbytes(4096))
        uc.mem_write(work-64, pad + pad[:128])
        uc.mem_write(SLOT, pad[:8194])
        result = call(fixture, work, src, SOURCE+16384, SLOT+1, side)
        require(result <= 1, f'header case {index} failed at fixture line {result}')
        require(result == (expected <= 4096), f'packing decision changed at case {index}')
        require(uc.mem_read(src, 8192) == row and uc.mem_read(work-64, 64) == pad[:64] and
                uc.mem_read(work+32768, 64) == pad[:64] and uc.mem_read(SLOT, 1) == pad[:1] and
                uc.mem_read(SLOT+8193, 1) == pad[:1], f'canary changed at case {index}')

    packed = sum(n <= 4096 for n in sizes)
    require(calls == dict(encode=len(cases), preflight=packed, unpack=3*packed),
            f'unexpected header calls {calls}')
    threshold = {n: sizes.count(n) for n in (4095, 4096, 4097)}
    require(all(threshold.values()), 'one-page boundary coverage missing')
    return dict(unicorn=u.__version__, header_sha256=sha((STORAGE/'Nx769jHfsShadow.h').read_bytes()),
                cases=len(cases), source_offsets=OFFSETS, work_alignments=64, packed=packed,
                original=len(cases)-packed, encoded_range=[min(sizes), max(sizes)],
                threshold=threshold, decoded_lengths=lengths, codec_stack_bytes=depth,
                header_calls=calls, overwritten_halves=replacements)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run', type=Path, help='local build or saved run directory')
    parser.add_argument('--compare', type=Path, help='baseline directory for byte and call comparison')
    parser.add_argument('--xnu', type=Path, help='matching XNU source directory containing osfmk and bsd')
    parser.add_argument('--link-only', action='store_true', help='check linkage without emulation')
    args = parser.parse_args()
    kernel = Kernel(args.run.resolve())
    report = dict(kernel_sha256=kernel.digest, device_access=False, hfs_calls=kernel.hfs_calls())
    if args.compare:
        report['comparison'] = kernel.compare(Kernel(args.compare.resolve()))
    if not args.link_only:
        xnu = args.xnu.resolve() if args.xnu else kernel.root/'release-src'
        require((xnu/'osfmk/vm/lz4.h').is_file(), 'supply --xnu with the matching release-src directory')
        report['emulation'] = emulate(kernel, xnu)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ImportError, KeyError, OSError, ValueError, struct.error, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'Unable to verify the shadow codec ({exc})') from None
