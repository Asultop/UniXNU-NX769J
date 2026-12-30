#!/usr/bin/env python3
"""Embed the donor 24A446 IOHIDFamily and CoreAnalyticsFamily into a resident MH_EXECUTE kernel."""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DONOR_SHA = 'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95'
FAMILIES = (
    ('com.apple.iokit.CoreAnalyticsFamily', {
        '__TEXT': '__CA_TEXT', '__TEXT_EXEC': '__CA_EXEC',
        '__DATA': '__CA_DATA', '__DATA_CONST': '__CA_CONST',
    }),
    ('com.apple.iokit.IOHIDFamily', {
        '__TEXT': '__HID_TEXT', '__TEXT_EXEC': '__HID_EXEC',
        '__DATA': '__HID_DATA', '__DATA_CONST': '__HID_CONST',
    }),
)
MAGIC = 0x31464858
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2


PAGE = 4096


def reserve_load_commands(flags):
    """Reserve one page before linking either 24A446 Resident pass.

    ld64 interprets -headerpad as hex. The two pinned families and the
    fixup segment need 3048 bytes. Section alignment alone cannot ensure
    that much space when the kernel's constants or strings change size.
    """
    prefix = '-Wl,-headerpad,'
    pads = [arg for arg in flags if arg.startswith(prefix)]
    if len(pads) != 1:
        raise ValueError('expected one Resident headerpad argument')
    original = pads[0]
    size = int(original[len(prefix):], 16)
    if size < 0:
        raise ValueError('negative Resident headerpad')
    if size >= PAGE:
        return list(flags)
    return [prefix + format(PAGE, 'x') if arg == original else arg for arg in flags]


HIDDEN_SECTIONS = {
    '__mod_init_func': '__hid_init_fn',
    '__mod_term_func': '__hid_term_fn',
}
S_MOD_INIT_FUNC_POINTERS = 0x9
S_MOD_TERM_FUNC_POINTERS = 0xa


def align(value, size):
    return (value + size - 1) & ~(size - 1)


def place_fileoff(cursor, va, page=PAGE):
    """Return a file offset at or after cursor with the same page offset as va."""
    fileoff = align(cursor, page) + (va % page)
    if fileoff < cursor:
        fileoff += page
    return fileoff


def segments(blob):
    ncmds, sizeofcmds = struct.unpack_from('<II', blob, 16)
    at = 32
    found = []
    for _ in range(ncmds):
        cmd, length = struct.unpack_from('<II', blob, at)
        if cmd == LC_SEGMENT_64:
            name = blob[at + 8:at + 24].split(b'\0', 1)[0].decode()
            va, size, off, filesize = struct.unpack_from('<4Q', blob, at + 24)
            found.append(dict(name=name, va=va, size=size, off=off, filesize=filesize, cmd=at, length=length))
        at += length
    if at != 32 + sizeofcmds:
        raise ValueError('truncated load commands')
    return found


def symbols(blob):
    ncmds = struct.unpack_from('<I', blob, 16)[0]
    at = 32
    sym = None
    for _ in range(ncmds):
        cmd, length = struct.unpack_from('<II', blob, at)
        if cmd == LC_SYMTAB:
            sym = struct.unpack_from('<4I', blob, at + 8)
        at += length
    if not sym:
        raise ValueError('kernel has no symbol table')
    off, count, strings, strsize = sym
    found = {}
    for i in range(count):
        pos, kind, _sect, _desc, value = struct.unpack_from('<IBBHQ', blob, off + 16 * i)
        if kind & 0xe0 or kind & 0x0e != 0x0e:
            continue
        end = blob.index(b'\0', strings + pos, strings + strsize)
        found.setdefault(blob[strings + pos:end].decode(), value)
    return found


def kernel_span(rows):
    live = [row for row in rows if row['size']]
    low = min(row['va'] for row in live)
    high = max(row['va'] + row['size'] for row in live)
    return low, high


def first_section_offset(blob):
    rows = segments(blob)
    text = next(row for row in rows if row['name'] == '__TEXT')
    nsects = struct.unpack_from('<I', blob, text['cmd'] + 64)[0]
    if not nsects:
        raise ValueError('__TEXT has no sections')
    return struct.unpack_from('<I', blob, text['cmd'] + 72 + 48)[0]


def slide_for(high, group_low):
    placed = align(high, 0x200000) + (group_low & 0xfff)
    if placed < high:
        placed += 0x200000
    slide = placed - group_low
    if slide & 0xfff:
        raise ValueError('HID slide is not page aligned')
    return slide


def load_donor(path):
    blob = path.read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    if digest != DONOR_SHA:
        raise ValueError('donor kernelcache hash mismatch: ' + digest)
    sys.path.insert(0, str(path.parent))
    return blob


def map_records(path):
    data = json.loads(path.read_text())
    records = {}
    for table in (data['functions'], data['data']):
        for key, value in table.items():
            records[int(key, 16)] = value
    return records


def family_image(kc, ident):
    unixnu = Path(r'\\wsl$\Ubuntu-24.04\home\alivn\unixnu\UniXNU\kits\XnuPrelink')
    if not unixnu.is_dir():
        unixnu = Path('/home/alivn/unixnu/UniXNU/kits/XnuPrelink')
    sys.path.insert(0, str(unixnu))
    from kc_image import Image
    image = Image(kc)
    entry = image.entries[ident][1]
    return image, Image(kc, entry), entry


def kmod_info(image, bundle):
    data = next(seg for seg in image.segments if seg['name'] == '__DATA')
    blob = image.read(data['va'], data['filesize'])
    at = blob.find(bundle)
    if at < 16:
        raise ValueError('missing kmod name ' + bundle.decode())
    return data['va'] + at - 16


EMPTY_PRELINK = {
    '__PRELINK_TEXT', '__PLK_TEXT_EXEC', '__PRELINK_DATA',
    '__PLK_DATA_CONST', '__PLK_LLVM_COV', '__PLK_LINKEDIT',
}


def drop_empty_prelink(kernel):
    """Remove unused zero-sized prelink segments so the header can hold HID commands.

    Keep __PRELINK_INFO.__info even when its size is zero. KLDBootstrap reads
    that section and treats a missing section as a prelinked kernel.
    """
    ncmds, sizeofcmds = struct.unpack_from('<II', kernel, 16)
    at = 32
    kept = []
    for _ in range(ncmds):
        cmd, length = struct.unpack_from('<II', kernel, at)
        drop = False
        if cmd == LC_SEGMENT_64:
            name = kernel[at + 8:at + 24].split(b'\0', 1)[0].decode()
            size = struct.unpack_from('<Q', kernel, at + 32)[0]
            drop = name in EMPTY_PRELINK and size == 0
        if not drop:
            kept.append(bytes(kernel[at:at + length]))
        at += length
    commands = b''.join(kept)
    kernel[32:32 + len(commands)] = commands
    kernel[32 + len(commands):32 + sizeofcmds] = b'\0' * (sizeofcmds - len(commands))
    struct.pack_into('<II', kernel, 16, len(kept), len(commands))
    return kernel


def embed(kernel_path, donor_path, map_path, output_path):
    kernel = bytearray(kernel_path.read_bytes())
    if struct.unpack_from('<II', kernel, 0) != (0xfeedfacf, 0x100000c) or struct.unpack_from('<I', kernel, 12)[0] != 2:
        raise ValueError('resident kernel is not MH_EXECUTE')
    if any(row['name'] == '__HIDFIX' for row in segments(kernel)):
        raise ValueError('kernel already contains embedded HID families')
    kc = donor_path.read_bytes()
    if hashlib.sha256(kc).hexdigest() != DONOR_SHA:
        raise ValueError('donor kernelcache hash mismatch')
    records = map_records(map_path)
    resident = symbols(kernel)
    low, high = kernel_span(segments(kernel))
    images = []
    group_low = None
    for ident, names in FAMILIES:
        collection, image, _entry = family_image(kc, ident)
        images.append((ident, names, image))
        for seg in image.segments:
            if seg['name'] == '__LINKEDIT' or not seg['size']:
                continue
            group_low = seg['va'] if group_low is None else min(group_low, seg['va'])
    slide = slide_for(high, group_low)
    fixups = family_image(kc, FAMILIES[0][0])[0].fixups()
    owned = []
    for _ident, _names, image in images:
        for seg in image.segments:
            if seg['name'] != '__LINKEDIT' and seg['filesize']:
                owned.append((seg['va'], seg['va'] + seg['filesize']))

    def inside(va):
        return any(start <= va < end for start, end in owned)

    resolved = []
    inits = []
    starts = []
    new_commands = []
    placed = []
    for ident, names, image in images:
        bundle = ident.encode() if ident.endswith('IOHIDFamily') else b'com.apple.iokit.CoreAnalytics'
        kmod = kmod_info(image, bundle)
        start = fixups.get(kmod + 180)
        if not start:
            raise ValueError(ident + ' kmod start is missing')
        starts.append((start[0] + slide if inside(start[0]) else start[0], kmod + slide))
        for seg in image.segments:
            if seg['name'] == '__LINKEDIT' or not seg['size']:
                continue
            raw = kc[seg['fileoff']:seg['fileoff'] + seg['filesize']]
            new_va = seg['va'] + slide
            fileoff = place_fileoff(len(kernel), new_va)
            new_commands.append(segment_command(kc, seg, names[seg['name']], new_va, fileoff))
            placed.append((new_va, seg['size'], fileoff, len(raw)))
            kernel.extend(b'\0' * (fileoff - len(kernel)))
            kernel.extend(raw)
        for section in image.sections:
            if section['name'] == '__mod_init_func':
                for index in range(section['size'] // 8):
                    site = section['va'] + index * 8
                    target = fixups[site][0]
                    inits.append(target + slide if inside(target) else target)
        ranges = [(seg['va'], seg['va'] + seg['filesize']) for seg in image.segments
                  if seg['name'] != '__LINKEDIT' and seg['filesize']]
        for site, (target, auth, key, diversity, addrdiv) in fixups.items():
            if not any(start <= site < end for start, end in ranges):
                continue
            if inside(target):
                bound = target + slide
            else:
                record = records.get(target)
                addend = int(record.get('addend') or 0) if record else 0
                if not record:
                    owner = max((address for address in records if address <= target), default=None)
                    if owner is None or target - owner >= 4096:
                        raise ValueError('unresolved HID import ' + hex(target))
                    record = records[owner]
                    addend = target - owner
                if record['name'] not in resident:
                    raise ValueError('resident kernel lacks ' + record['name'])
                bound = resident[record['name']] + addend
            resolved.append((site + slide, bound, auth, key or 0, addrdiv or 0, diversity or 0))

    table = bytearray(struct.pack('<IIQIII', MAGIC, 0, low, len(resolved), len(inits), len(starts)))
    table.extend(b'\0' * 4)
    for site, target, auth, key, addrdiv, diversity in resolved:
        table.extend(struct.pack('<QQBBBBHH', site, target, auth, key, addrdiv, 0, diversity, 0))
    for va in inits:
        table.extend(struct.pack('<Q', va))
    for fn, kmod in starts:
        table.extend(struct.pack('<QQ', fn, kmod))
    fix_va = align(max(va + size for va, size, _off, _raw in placed), 16384)
    fix_off = place_fileoff(len(kernel), fix_va)
    new_commands.append(fix_command(fix_va, fix_off, len(table)))
    kernel.extend(b'\0' * (fix_off - len(kernel)))
    kernel.extend(table)

    extra = b''.join(new_commands)
    header_end = 32 + struct.unpack_from('<I', kernel, 20)[0]
    section = first_section_offset(bytes(kernel))
    if header_end + len(extra) > section:
        kernel = drop_empty_prelink(kernel)
        header_end = 32 + struct.unpack_from('<I', kernel, 20)[0]
        section = first_section_offset(bytes(kernel))
    if header_end + len(extra) > section:
        raise ValueError('Mach-O header has no room for HID segment commands')
    if any(kernel[header_end:header_end + len(extra)]):
        raise ValueError('Mach-O header padding is not empty')
    kernel[header_end:header_end + len(extra)] = extra
    ncmds = struct.unpack_from('<I', kernel, 16)[0] + len(new_commands)
    sizeofcmds = struct.unpack_from('<I', kernel, 20)[0] + len(extra)
    struct.pack_into('<II', kernel, 16, ncmds, sizeofcmds)

    final = bytes(kernel)
    rows = segments(final)
    live = [row for row in rows if row['size']]
    for i, row in enumerate(live):
        for prior in live[:i]:
            if row['va'] < prior['va'] + prior['size'] and prior['va'] < row['va'] + row['size']:
                raise ValueError('embedded segment overlaps ' + row['name'])
    new_low, new_high = kernel_span(rows)
    if new_low != low or new_high - new_low > 128 * 1024 * 1024:
        raise ValueError('embedded kernel span is outside the resident loader limit')
    verify_embed(final)
    output_path.write_bytes(final)
    report = {
        'kernel_sha256': hashlib.sha256(final).hexdigest(),
        'bytes': len(final),
        'slide': hex(slide),
        'span': new_high - new_low,
        'fixups': len(resolved),
        'inits': len(inits),
        'starts': len(starts),
        'low': hex(new_low),
        'high': hex(new_high),
    }
    return report


def segment_command(kc, seg, name, new_va, fileoff):
    command = bytearray(kc[seg['command_offset']:seg['command_offset'] + struct.unpack_from('<I', kc, seg['command_offset'] + 4)[0]])
    command[8:24] = name.encode().ljust(16, b'\0')
    delta = new_va - seg['va']
    struct.pack_into('<Q', command, 24, new_va)
    struct.pack_into('<Q', command, 40, fileoff)
    nsects = struct.unpack_from('<I', command, 64)[0]
    for index in range(nsects):
        at = 72 + index * 80
        sect = command[at:at + 16].split(b'\0', 1)[0].decode()
        command[at + 16:at + 32] = name.encode().ljust(16, b'\0')
        addr, size = struct.unpack_from('<QQ', command, at + 32)
        struct.pack_into('<Q', command, at + 32, addr + delta)
        offset = struct.unpack_from('<I', command, at + 48)[0]
        if offset:
            struct.pack_into('<I', command, at + 48, fileoff + (offset - seg['fileoff']))
        flags = struct.unpack_from('<I', command, at + 64)[0]
        kind = flags & 0xff
        if sect in HIDDEN_SECTIONS or kind in (S_MOD_INIT_FUNC_POINTERS, S_MOD_TERM_FUNC_POINTERS):
            hidden = HIDDEN_SECTIONS.get(
                sect, '__hid_init_fn' if kind == S_MOD_INIT_FUNC_POINTERS else '__hid_term_fn')
            command[at:at + 16] = hidden.encode().ljust(16, b'\0')
            struct.pack_into('<I', command, at + 64, flags & ~0xff)
    return bytes(command)


def verify_embed(blob):
    ncmds = struct.unpack_from('<I', blob, 16)[0]
    at = 32
    for _ in range(ncmds):
        cmd, length = struct.unpack_from('<II', blob, at)
        if cmd == LC_SEGMENT_64:
            name = blob[at + 8:at + 24].split(b'\0', 1)[0].decode()
            va, _size, fileoff, _filesize = struct.unpack_from('<4Q', blob, at + 24)
            if name.startswith(('__CA_', '__HID')) or name == '__HIDFIX':
                if (fileoff % PAGE) != (va % PAGE):
                    raise ValueError(name + ' fileoff is not congruent with its VA')
                nsects = struct.unpack_from('<I', blob, at + 64)[0]
                for index in range(nsects):
                    sat = at + 72 + index * 80
                    sect = blob[sat:sat + 16].split(b'\0', 1)[0].decode()
                    flags = struct.unpack_from('<I', blob, sat + 64)[0]
                    if sect in HIDDEN_SECTIONS or sect in ('__mod_init_func', '__mod_term_func'):
                        raise ValueError(name + ' still exposes ' + sect)
                    if (flags & 0xff) in (S_MOD_INIT_FUNC_POINTERS, S_MOD_TERM_FUNC_POINTERS):
                        raise ValueError(name + ' still marks constructor flags on ' + sect)
        at += length
    if not any(row['name'] == '__PRELINK_INFO' for row in segments(blob)):
        raise ValueError('embedded kernel dropped __PRELINK_INFO')


def fix_command(va, fileoff, size):
    name = b'__HIDFIX'.ljust(16, b'\0')
    command = bytearray(72 + 80)
    struct.pack_into('<II', command, 0, LC_SEGMENT_64, len(command))
    command[8:24] = name
    struct.pack_into('<4Q', command, 24, va, align(size, 16384), fileoff, size)
    struct.pack_into('<II', command, 56, 1, 1)
    struct.pack_into('<I', command, 64, 1)
    command[72:88] = b'__const'.ljust(16, b'\0')
    command[88:104] = name
    struct.pack_into('<QQ', command, 104, va, size)
    struct.pack_into('<I', command, 120, fileoff)
    return bytes(command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--donor', type=Path, required=True)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.out.exists():
        raise SystemExit('output already exists')
    report = embed(args.kernel, args.donor, args.map, args.out)
    text = json.dumps(report, indent=2) + '\n'
    if args.report:
        args.report.write_text(text)
    print(text, end='')


if __name__ == '__main__':
    main()
