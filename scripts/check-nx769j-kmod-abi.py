#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Audit NX769J 24A446 kernel call sites against the original corecrypto kmod ABI."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

DEVELOPMENT = Path('build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837')
FLAG = '-fptrauth-function-pointer-type-discrimination'
CRYPTO = 'com.apple.kec.corecrypto'
# mach/kmod.h is packed to four bytes. Both handlers have the same type.
START, STOP = 0xb4, 0xbc
PRNG = {'_source_corecrypto14_bootstrap': START, '_source_corecrypto14_start_once': START}
KEXT = {'__ZN6OSKext5startEb': START, '__ZN6OSKext4stopEv': STOP}
OBJECTS = {'osfmk/DEVELOPMENT/prng_random.o': PRNG, 'libkern/DEVELOPMENT/OSKext.cpo': KEXT}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def language(record):
    """Only arm64e C/C++ compile jobs. Clang -MJ can repeat its target."""
    args = record['arguments']
    target = kind = None
    for i, arg in enumerate(args):
        if arg in ('-target', '--target', '-arch'):
            target = args[i + 1]
        elif arg.startswith(('--target=', '-target=')):
            target = arg.partition('=')[2]
        elif arg == '-x':
            kind = args[i + 1]
        elif arg.startswith('-x') and len(arg) > 2:
            kind = arg[2:]
    if not target or target.split('-')[0] != 'arm64e':
        return None
    if not kind:
        suffix = Path(record['file']).suffix
        kind = 'c' if suffix == '.c' else 'c++' if suffix in ('.cc', '.cpp', '.cxx', '.C') else None
    return kind if kind in ('c', 'c++') else None


def typed(args):
    enabled, calls = False, True
    for arg in args:
        if arg in (FLAG, FLAG.replace('-f', '-fno-', 1)):
            enabled = arg == FLAG
        if arg in ('-fptrauth-calls', '-fno-ptrauth-calls'):
            calls = arg == '-fptrauth-calls'
    return enabled and calls


def check_records(directory):
    counts = {'c': 0, 'c++': 0, 'excluded': 0}
    required = set(OBJECTS)
    failed = []
    for path in sorted(directory.rglob('*.json')):
        if not path.name.endswith(('.o.json', '.cpo.json')):
            continue
        try:
            record = json.loads(path.read_text(encoding='utf8').strip().rstrip(','))
            kind = language(record)
            name = path.relative_to(directory).as_posix()[:-5]
            if kind is None:
                counts['excluded'] += 1
                continue
            counts[kind] += 1
            args = record['arguments']
            if not typed(args):
                failed.append(name)
            if name in required:
                obj = path.with_suffix('')
                require(Path(record['output']).name == obj.name and
                        Path(record['file']).stem == obj.stem and '-c' in args and
                        kind == ('c' if name.endswith('.o') else 'c++'), 'wrong object identity')
                required.remove(name)
        except (ValueError, IndexError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f'{path}: invalid or incomplete compiler record ({exc})') from exc
    require(not required, f'missing arm64e compile records {sorted(required)}')
    require(not failed, f'{len(failed)} arm64e C/C++ records missing effective {FLAG}: {failed[:8]}')
    return counts


class Mach:
    """Minimal 64-bit Mach-O reader. Fileset members use absolute file offsets."""
    def __init__(self, data, offset, kind):
        self.data = data
        magic, cpu, sub, filetype, n, size = struct.unpack_from('<6I', data, offset)
        require((magic, cpu, sub & 0xffffff, filetype) == (0xfeedfacf, 0x100000c, 2, kind),
                f'expected arm64e Mach-O type {kind} at file offset {offset:#x}')
        self.sections, self.segments, self.entries = [], [], {}
        self.table = self.chains = None
        at = offset + 32
        end = at + size
        require(end <= len(data), 'truncated commands')
        for _ in range(n):
            op, length = struct.unpack_from('<II', data, at)
            require(8 <= length <= end - at, 'invalid load command')
            if op == 0x19:
                name, va, _, pos, count = struct.unpack_from('<16s4Q', data, at + 8)
                self.segments.append((name.rstrip(b'\0'), va, pos, count))
                sections, = struct.unpack_from('<I', data, at + 64)
                require(length == 72 + 80 * sections, 'invalid section table')
                for j in range(sections):
                    self.sections.append(struct.unpack_from('<16s16sQQI', data, at + 72 + 80 * j))
            elif op == 0x2:
                self.table = struct.unpack_from('<4I', data, at + 8)
            elif op == 0x80000034:
                self.chains = struct.unpack_from('<II', data, at + 8)
            elif op == 0x80000035:
                pos, index = struct.unpack_from('<QI', data, at + 16)
                name = data[at + index:data.index(0, at + index, at + length)].decode()
                require(name not in self.entries, 'duplicate fileset entry')
                self.entries[name] = pos
            at += length
        require(at == end, 'inconsistent command size')

    def functions(self, wanted):
        require(self.table, 'no symbol table; use the unstripped native kernel')
        off, count, strings, length = self.table
        require(off + count * 16 <= len(self.data) and strings + length <= len(self.data),
                'truncated symbol table')
        found, limits = {}, {}
        for index, (name, _, va, size, pos) in enumerate(self.sections, 1):
            if name.rstrip(b'\0') == b'__text':
                limits[index] = {va + size}
        for i in range(count):
            key, flags, index, _, va = struct.unpack_from('<IBBHQ', self.data, off + 16 * i)
            if flags & 0xee != 0x0e or index not in limits:
                continue
            limits[index].add(va)
            require(key < length, 'invalid symbol name offset')
            p = strings + key
            if self.data[p:p + 3] not in (b'_so', b'__Z'):
                continue
            symbol = self.data[p:self.data.index(0, p, strings + length)].decode()
            if symbol in wanted:
                require(symbol not in found, f'duplicate symbol {symbol}')
                found[symbol] = (index, va)
        for name in wanted:
            require(name in found, f'missing {name}')
            index, start = found[name]
            _, _, va, size, pos = self.sections[index - 1]
            require(va <= start < va + size, f'{name} outside text')
            stop = min(v for v in limits[index] if v > start)
            require((stop - start) % 4 == 0 and stop <= va + size and pos + stop - va <= len(self.data),
                    f'invalid bounds for {name}')
            yield name, start, self.data[pos + start - va:pos + stop - va]

    def pointer(self, site):
        """Prove membership in the page chain, not just the raw discriminator bits."""
        require(self.chains, 'no LC_DYLD_CHAINED_FIXUPS')
        off, size = self.chains
        end = off + size
        version, delta = struct.unpack_from('<II', self.data, off)
        start = off + delta
        require(not version and start + 4 <= end <= len(self.data), 'invalid chained fixup header')
        count, = struct.unpack_from('<I', self.data, start)
        require(count <= len(self.segments) and start + 4 + 4 * count <= end, 'invalid segment count')
        base = next(va for _, va, pos, length in self.segments if not pos and length)
        for i, (_, va, pos, length) in enumerate(self.segments[:count]):
            if not va <= site <= va + length - 8:
                continue
            rel, = struct.unpack_from('<I', self.data, start + 4 + i * 4)
            at = start + rel
            require(rel and at + 22 <= end, f'no chain at {site:#x}')
            total, page, fmt, offset, _, pages = struct.unpack_from('<IHHQIH', self.data, at)
            require(fmt == 8 and page in (4096, 16384) and base + offset == va and
                    22 + 2 * pages <= total <= end - at, 'bad kernel cache chain')
            index, within = divmod(site - va, page)
            require(index < pages, 'kmod field outside chain pages')
            cursor, = struct.unpack_from('<H', self.data, at + 22 + index * 2)
            while cursor <= within and cursor <= page - 8:
                raw, = struct.unpack_from('<Q', self.data, pos + index * page + cursor)
                if cursor == within:
                    require(raw >> 63 and not (raw >> 48 & 7) and not (raw >> 30 & 3),
                            f'{site:#x}: expected IA authentication without address diversity, level 0')
                    return base + (raw & 0x3fffffff), (raw >> 32) & 0xffff
                step = (raw >> 51) & 0xfff
                if not step:
                    break
                cursor += 4 * step
        raise ValueError(f'{site:#x} is not in the kernel cache fixup chain')

def corecrypto(outer):
    require(CRYPTO in outer.entries, 'missing corecrypto fileset entry')
    crypto = Mach(outer.data, outer.entries[CRYPTO], 11)
    # Mirror the bootstrap's identifier and info_version checks. Scan only
    # file-backed data in this entry; adjacent kmods belong to other drivers.
    hits = []
    for name, va, pos, size in crypto.segments:
        if name != b'__DATA':
            continue
        data = outer.data[pos:pos + size]
        for at in range(0, len(data) - STOP - 7, 4):
            if data[at + 16:at + 41] == CRYPTO.encode() + b'\0' and data[at + 8:at + 12] == b'\1\0\0\0':
                hits.append(va + at)
    require(len(hits) == 1, f'expected one original corecrypto kmod, found {len(hits)}')
    result = {}
    for offset in (START, STOP):
        target, disc = outer.pointer(hits[0] + offset)
        require(target % 4 == 0 and any(n == b'__TEXT_EXEC' and va <= target < va + size
                                      for n, va, _, size in crypto.segments),
                f'kmod+{offset:#x} does not point into corecrypto code')
        require(disc, f'zero discriminator for kmod+{offset:#x}')
        result[offset] = disc
    require(result[START] == result[STOP], 'kmod.start and kmod.stop type discriminators disagree')
    return result


def callsite(code, field, expected):
    """Recognize the observed arm64e LDUR / MOVZ / BLRAA sequence, fail closed otherwise."""
    ins = struct.unpack(f'<{len(code) // 4}I', code)
    loads = [(i, word & 31) for i, word in enumerate(ins) if word & 0xfffffc00 == 0xf8400000 | field << 12]
    require(len(loads) == 1, f'expected one kmod+{field:#x} LDUR, found {len(loads)}')
    index, reg = loads[0]
    for i in range(index + 1, len(ins)):
        word = ins[i]
        if (word >> 5) & 31 != reg:
            continue
        if word & 0xfffffc1f in (0xd63f081f, 0xd61f081f):
            raise ValueError(f'zero-modifier IA branch at +{4*i:#x}, expected {expected:#x}')
        if word & 0xfffffc00 in (0xd73f0800, 0xd71f0800):
            modifier, mov = word & 31, ins[i - 1]
            require(modifier != reg and modifier != 31 and (mov & 0xffe0001f) == 0xd2800000 | modifier,
                    f'unresolved IA modifier at +{4*i:#x}')
            disc = mov >> 5 & 0xffff
            require(disc == expected, f'IA modifier {disc:#x} at +{4*i:#x}, expected {expected:#x}')
            return 4 * i
    raise ValueError(f'no matching authenticated call for x{reg} loaded from kmod+{field:#x}')


def check_calls(image, wanted, fields):
    checks = {}
    for symbol, start, code in image.functions(wanted):
        try:
            field = wanted[symbol]
            offset = callsite(code, field, fields[field])
            checks[symbol] = hex(start + offset)
        except ValueError as error:
            raise ValueError(f'{symbol}: {error}') from error
    return checks


def fileset(data):
    outer = Mach(data, 0, 12)
    fields = corecrypto(outer)
    require('com.apple.kernel' in outer.entries, 'missing embedded kernel')
    embedded = Mach(data, outer.entries['com.apple.kernel'], 2)
    return fields, check_calls(embedded, PRNG | KEXT, fields)


def audit(tree, native, kernel):
    data = kernel.read_bytes()
    fields, linked = fileset(data)
    result = {'kernel_sha256': hashlib.sha256(data).hexdigest(), 'fileset': linked,
              'start': hex(fields[START]), 'stop': hex(fields[STOP])}
    directory = tree / DEVELOPMENT
    result['records'] = check_records(directory)
    result['objects'] = {}
    for name, symbols in OBJECTS.items():
        obj = Mach((directory / name).read_bytes(), 0, 1)
        result['objects'][name] = check_calls(obj, symbols, fields)
    data = native.read_bytes()
    result['native_sha256'] = hashlib.sha256(data).hexdigest()
    result['native'] = check_calls(Mach(data, 0, 2), PRNG | KEXT, fields)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tree', 'native', 'kernel'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(audit(args.tree, args.native, args.kernel), indent=2))
    except (ValueError, OSError, struct.error, StopIteration) as error:
        print(f'FAIL: arm64e kmod ABI: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
