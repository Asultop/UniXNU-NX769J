#!/usr/bin/env python3
"""Package one prelinked arm64e pack module into the NX769J driver image ABI."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

MAGIC = 0x49585044
VERSION = 2
HEADER = struct.Struct('<4I2Q6I')
S_ZEROFILL = 0x1


def parse(path):
    data = Path(path).read_bytes()
    magic, cpu, subtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<IiiIIIII', data)
    if (magic, cpu, subtype & 0xffffff, filetype) != (0xfeedfacf, 0x100000c, 2, 2):
        raise ValueError('expected arm64e MH_EXECUTE module')
    segments = {}
    sections = {}
    symbols = {}
    offset = 32
    symtab = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, offset)
        if cmd == 0x19:
            (segname, vmaddr, vmsize, fileoff, filesize, maxprot, initprot,
             nsects, segflags) = struct.unpack_from('<16sQQQQIIII', data, offset + 8)
            seg = segname.rstrip(b'\0').decode()
            segments[seg] = {'vmaddr': vmaddr, 'vmsize': vmsize, 'fileoff': fileoff,
                             'filesize': filesize, 'maxprot': maxprot, 'initprot': initprot}
            for i in range(nsects):
                base = offset + 72 + i * 80
                (sectname, ssegname, addr, length, fileoff, align, reloff, nreloc,
                 sflags) = struct.unpack_from('<16s16sQQIIIII', data, base)
                name = (ssegname.rstrip(b'\0').decode(), sectname.rstrip(b'\0').decode())
                sections[name] = {'addr': addr, 'size': length, 'offset': fileoff,
                                  'flags': sflags, 'align': align}
        elif cmd == 0x2:
            symtab = struct.unpack_from('<4I', data, offset + 8)
        offset += size
    if not symtab:
        raise ValueError('module has no symbol table')
    symoff, nsyms, stroff, strsize = symtab
    strings = data[stroff:stroff + strsize]
    for i in range(nsyms):
        strx, kind, sect, desc, value = struct.unpack_from('<IBBHQ', data, symoff + i * 16)
        end = strings.find(b'\0', strx)
        name = strings[strx:end].decode('ascii', 'replace')
        symbols[name] = value
    return data, segments, sections, symbols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--module', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--advance-symbol', required=True)
    ap.add_argument('--quiesce-symbol', required=True)
    ap.add_argument('--data-va', type=lambda x: int(x, 0))
    ap.add_argument('--report', type=Path)
    a = ap.parse_args()
    data, segments, sections, symbols = parse(a.module)
    text = sections[('__TEXT_EXEC', '__pack_text')]
    cstring = sections.get(('__TEXT_EXEC', '__pack_cstring'))
    text_va = text['addr']
    text_blob = data[text['offset']:text['offset'] + text['size']]
    if cstring is not None:
        if cstring['addr'] != text['addr'] + text['size']:
            raise ValueError('pack cstring is not contiguous with pack text')
        text_blob += data[cstring['offset']:cstring['offset'] + cstring['size']]
    if '__DATA' not in segments:
        raise ValueError('module has no __DATA segment')
    data_segment = segments['__DATA']
    data_va = data_segment['vmaddr']
    if a.data_va is not None and a.data_va != data_va:
        raise ValueError('linked data segment does not match the requested data slot')
    data_sections = [row for (seg, name), row in sections.items()
                     if seg == '__DATA' and not name.startswith('__debug')]
    if not data_sections:
        raise ValueError('module has no reserved data window')
    file_backed = [row for row in data_sections if (row['flags'] & 0xff) != S_ZEROFILL]
    zero_fill = [row for row in data_sections if (row['flags'] & 0xff) == S_ZEROFILL]
    data_end = max([row['addr'] + row['size'] for row in file_backed], default=data_va)
    bss_end = max([row['addr'] + row['size'] for row in zero_fill], default=data_end)
    if data_end < data_va or bss_end < data_end:
        raise ValueError('pack data/BSS layout is invalid')
    data_bytes = data_end - data_va
    bss_bytes = bss_end - data_end
    data_blob = bytearray(data_bytes)
    for row in file_backed:
        start = row['addr'] - data_va
        if row['size']:
            data_blob[start:start + row['size']] = data[row['offset']:row['offset'] + row['size']]
    adv = symbols[a.advance_symbol] - text_va
    qui = symbols[a.quiesce_symbol] - text_va
    if not 0 <= adv < len(text_blob) or not 0 <= qui < len(text_blob):
        raise ValueError('pack entry symbols lie outside text image')
    header = HEADER.pack(MAGIC, VERSION, HEADER.size, 0, text_va, data_va,
                         len(text_blob), data_bytes, adv, qui, bss_bytes, 0)
    out = header + bytes(text_blob) + bytes(data_blob)
    a.out.write_bytes(out)
    report = {'bytes': len(out), 'text_va': hex(text_va), 'data_va': hex(data_va),
              'text_bytes': len(text_blob), 'data_bytes': data_bytes,
              'bss_bytes': bss_bytes, 'advance_offset': hex(adv),
              'quiesce_offset': hex(qui), 'sha256': hashlib.sha256(out).hexdigest()}
    if a.report:
        a.report.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main()