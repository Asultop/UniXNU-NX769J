"""Omit the empty BDS stall on the reviewed NX769J split boot volume.

The separate UniXNU power menu owns the eight-second selection window.
Keep the platform callbacks, the hotkey-event path and all other FV files.
Only the known unsigned Mu BdsDxe from the board template is supported.
"""
from hashlib import sha256
import struct


BDS = '6d33944a-ec75-4855-a54d-809c75241f6c'
MANAGER = 'eec25bdc-67f2-4d95-b1d5-f81b2039d11d'
MENU = '9b665204-a133-47a2-9396-9e2b370a4e25'
MENU_SHA = 'e0e39c184997913a147cba77d8fb930d851cbb0619f8d095b78c18c0b10b661f'
TIANO = '99c214206b54e3ceee53e63e9f40751e5585abcc17fc2517d5c43fabb1dee4c8'
BEFORE = '555a5bdf823190cc8e7f0c80f43e13e8a84b9ac8f07a62bb9ec362c7056c5f4b'
AFTER = '598934ce1b46942d0137d47da8936695faf213d57bac1020930e834ac6737d05'
PE_BEFORE = '1551ddc390050d3076bfae7faa3239c74634d2a56b4b5ce71bf2702b92d865d0'
PE_AFTER = '0e75b4e5be00b0a01ab8fea6408ab0ae69572a5ac6d520d8872cf6c4b58a7169'
SELECTOR = dict(default='xnu', timeout=8, fallback_timeout=8)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def receipt():
    return dict(file=BDS, before=BEFORE, after=AFTER, pe=PE_AFTER,
                tiano=TIANO, selector=MENU_SHA, menu_seconds=8)


def inspect(bt, firmware, expected):
    require(len(firmware) == 3 << 20, 'Unexpected FD extent')
    top = bt.fv_files(firmware)[2]
    at, outer, offset, section, expanded = bt.compressed_volume(firmware)
    files = bt.fv_files(expanded, 8)[2]
    require(len(top) == 2 and len(files) == 61 and at == top[-1][0] == 69632
            and offset == 24 and len(section) + offset == len(outer)
            and all(name != MANAGER for _, name, _ in top + files),
            'Unexpected BDS environment or separate Boot Manager')
    require(digest(bt.loader_pe(firmware, MENU)) == MENU_SHA, 'Unexpected power menu')
    found = [(pos, body) for pos, name, body in files if name == BDS]
    require(len(found) == 1 and digest(found[0][1]) == expected, 'Unexpected BdsDxe')
    return at, outer, section, expanded, found[0]


def advance_if_idle(pe):
    require(digest(pe) == PE_BEFORE, 'Unknown BDS executable')
    header = struct.unpack_from('<I', pe, 60)[0]
    optional = header + 24
    require(pe[header:header+6] == b'PE\0\0\x64\xaa' and
            struct.unpack_from('<H', pe, optional)[0] == 0x20b and
            struct.unpack_from('<H', pe, optional+68)[0] == 11 and
            struct.unpack_from('<II', pe, optional+144) == (0, 0), 'Expected unsigned ARM64 BDS')
    # On this PE the .text file offset is 0xc00 below its virtual address.
    # Preserve CBZ X8. Only its destination moves from Stall to the
    # existing decrement. The non-null event and callback loop stay intact.
    pc = 0x6c14
    pos = pc - 0xc00
    require(struct.unpack_from('<I', pe, pos)[0] == 0xb4000688 and
            struct.unpack_from('<I', pe, 0x6cfc-0xc00)[0] == 0x510006e8,
            'Unexpected idle branch or counter')
    code = bytearray(pe)
    struct.pack_into('<I', code, pos, 0xb4000008 | (((0x6cfc-pc)//4) << 5))
    require(digest(code) == PE_AFTER, 'Wrong BDS output')
    return bytes(code)


def build(bt, firmware, tiano, compress):
    at, outer, section, expanded, (pos, original) = inspect(bt, firmware, BEFORE)
    parts = list(bt.sections(original, 24, len(original)))
    require(len(parts) == 3 and [(p, k) for p, k, _ in parts[:2]] == [(24, 0x13), (120, 1)]
            and parts[2][1] == 0x15 and parts[1][2][8] == 1, 'Unexpected BDS sections')
    begin, _, packed = parts[1]
    body = tiano(packed[9:], True)
    require(len(body) == 401924 and body[:4] == bytes.fromhex('04220610'), 'Unexpected BDS PE section')
    replacement = body[:4] + advance_if_idle(body[4:])
    encoded = tiano(replacement, False)
    require(tiano(encoded, True) == replacement, 'BDS compression did not round-trip')
    chunk = bytearray(packed[:9] + encoded)
    bt.put24(chunk, 0, len(chunk))
    item = bytearray(original[:begin]) + chunk
    item += bytes(-len(item) % 4) + parts[2][2]
    bt.put24(item, 20, len(item))
    bt.file_checksum(item)
    slot = bt.align(len(original), 8)
    end = pos + slot
    require(digest(item) == AFTER and bt.align(len(item), 8) == slot and
            expanded[pos+len(original):end] == b'\xff' * (slot-len(original)),
            'BDS replacement would alter another file')
    rebuilt = expanded[:pos] + bytes(item) + b'\xff' * (slot-len(item)) + expanded[end:]
    wrapped = bytearray(section[:24] + compress(rebuilt))
    bt.put24(wrapped, 0, len(wrapped))
    file = bytearray(outer[:24]) + wrapped
    bt.put24(file, 20, len(file))
    bt.file_checksum(file)
    require(at + len(file) <= len(firmware), 'Outer FV overflow')
    result = firmware[:at] + bytes(file) + b'\xff' * (len(firmware)-at-len(file))
    require(inspect(bt, result, AFTER)[3] == rebuilt, 'Unexpected rebuilt firmware volume')
    return result


def verify(bt, firmware, manifest, selected):
    if selected:
        require(manifest.get('single_fv_menu') == receipt(), 'Missing BDS selection receipt')
        inspect(bt, firmware, AFTER)
    else:
        require('single_fv_menu' not in manifest, 'Unexpected BDS selection receipt')
        modules = bt.fv_files(bt.compressed_volume(firmware)[4], 8)[2]
        require([digest(data) for _, name, data in modules if name == BDS] == [BEFORE],
                'Unexpected BDS change on stock selection')
