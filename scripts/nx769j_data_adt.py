#!/usr/bin/env python3
"""Add the APFS scratch-Data marker to an Apple device tree."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from pyfatfs.PyFatFS import PyFatFS

MARKER_NODE = "filesystems"
MARKER_PROPERTY = "DoNotUseSEP"
MARKER_VALUE = struct.pack("<I", 1)


def parse_node(buf: bytes, offset: int):
    if offset < 0 or offset + 8 > len(buf):
        raise ValueError("ADT node header outside image")
    property_count, child_count = struct.unpack_from("<2I", buf, offset)
    if property_count > 4096 or child_count > 4096:
        raise ValueError("ADT node count is unreasonable")
    cursor = offset + 8
    properties = {}
    for _ in range(property_count):
        if cursor + 36 > len(buf):
            raise ValueError("ADT property header outside image")
        name = buf[cursor:cursor + 32].split(b"\0", 1)[0].decode("utf-8", "replace")
        if not name or name in properties:
            raise ValueError("Duplicate or empty ADT property")
        length, = struct.unpack_from("<I", buf, cursor + 32)
        cursor += 36
        length &= 0x7FFFFFFF
        end = cursor + length
        if end > len(buf):
            raise ValueError("ADT property value outside image")
        properties[name] = buf[cursor:end]
        cursor = end + (-length % 4)
    children = []
    for _ in range(child_count):
        cursor, child = parse_node(buf, cursor)
        children.append(child)
    name_value = properties.get("name", b"").rstrip(b"\0")
    return cursor, {
        "name": name_value.decode("utf-8", "replace"),
        "props": properties,
        "children": children,
    }


def serialize_property(name: str, value: bytes) -> bytes:
    raw_name = name.encode("ascii")
    if not raw_name or len(raw_name) > 32 or b"\0" in raw_name:
        raise ValueError("Invalid ADT property name")
    return struct.pack("<32sI", raw_name, len(value)) + value + bytes(-len(value) % 4)


def serialize_node(properties: dict[str, bytes], children: bytes = b"") -> bytes:
    return (struct.pack("<II", len(properties), 0) +
            b"".join(serialize_property(name, value) for name, value in properties.items()) +
            children)


def marker_node() -> bytes:
    return serialize_node({
        "name": b"filesystems\0",
        MARKER_PROPERTY: MARKER_VALUE,
    })


def check_scratch_data_marker(blob: bytes) -> None:
    end, root = parse_node(blob, 0)
    if end != len(blob):
        raise ValueError("Trailing bytes after ADT root")
    matches = [child for child in root["children"] if child["name"] == MARKER_NODE]
    if len(matches) != 1:
        raise ValueError("Expected exactly one ADT filesystems node")
    expected = {"name": b"filesystems\0", MARKER_PROPERTY: MARKER_VALUE}
    if matches[0]["props"] != expected or matches[0]["children"]:
        raise ValueError("Unexpected ADT filesystems marker")


def add_scratch_data_marker(blob: bytes) -> bytes:
    end, root = parse_node(blob, 0)
    if end != len(blob):
        raise ValueError("Trailing bytes after ADT root")
    matches = [child for child in root["children"] if child["name"] == MARKER_NODE]
    if len(matches) > 1:
        raise ValueError("Duplicate ADT filesystems node")
    if matches:
        check_scratch_data_marker(blob)
        return blob
    result = bytearray(blob)
    root_property_count, root_child_count = struct.unpack_from("<2I", result, 0)
    struct.pack_into("<I", result, 4, root_child_count + 1)
    result.extend(marker_node())
    changed = bytes(result)
    check_scratch_data_marker(changed)
    return changed


def _fat32_layout(image: bytes):
    if len(image) < 512 or image[510:512] != b'\x55\xaa':
        raise ValueError("Invalid FAT boot sector")
    bytes_per_sector, = struct.unpack_from('<H', image, 11)
    sectors_per_cluster = image[13]
    reserved, = struct.unpack_from('<H', image, 14)
    fat_count = image[16]
    fat_sectors, = struct.unpack_from('<I', image, 36)
    root_cluster, = struct.unpack_from('<I', image, 44)
    if bytes_per_sector != 512 or sectors_per_cluster not in (1, 2, 4, 8, 16, 32, 64, 128):
        raise ValueError("Unsupported FAT geometry")
    cluster_bytes = bytes_per_sector * sectors_per_cluster
    fat_offset = reserved * bytes_per_sector
    data_offset = (reserved + fat_count * fat_sectors) * bytes_per_sector
    if fat_offset + fat_count * fat_sectors * bytes_per_sector > len(image):
        raise ValueError("FAT table outside image")
    return bytes_per_sector, cluster_bytes, fat_offset, data_offset, root_cluster


def _fat32_chain(image: bytes, cluster: int):
    _, cluster_bytes, fat_offset, data_offset, _ = _fat32_layout(image)
    result = []
    seen = set()
    while 2 <= cluster < 0x0FFFFFF8:
        if cluster in seen:
            raise ValueError("FAT cluster chain loop")
        seen.add(cluster)
        result.append(data_offset + (cluster - 2) * cluster_bytes)
        entry, = struct.unpack_from('<I', image, fat_offset + cluster * 4)
        cluster = entry & 0x0FFFFFFF
    return result


def _decode_lfn(entries):
    text = bytearray()
    for entry in sorted(entries, key=lambda value: value[0] & 0x1F):
        text.extend(struct.pack('<5H', *struct.unpack_from('<5H', entry, 1)))
        text.extend(struct.pack('<6H', *struct.unpack_from('<6H', entry, 14)))
        text.extend(struct.pack('<2H', *struct.unpack_from('<2H', entry, 28)))
    return text.decode('utf-16le', 'replace').split('\0', 1)[0]


def _short_name(entry):
    base = entry[:8].decode('ascii', 'replace').rstrip()
    extension = entry[8:11].decode('ascii', 'replace').rstrip()
    return base + ('.' + extension if extension else '')


def _fat32_find(image: bytes, member: str):
    _, cluster_bytes, _, _, root_cluster = _fat32_layout(image)
    wanted = [part.casefold() for part in member.strip('/').split('/')]
    cluster = root_cluster
    for depth, part in enumerate(wanted):
        lfn_entries = []
        found = None
        for directory_offset in _fat32_chain(image, cluster):
            for relative in range(0, cluster_bytes, 32):
                at = directory_offset + relative
                entry = image[at:at + 32]
                if not entry or entry[:1] == b'\0':
                    break
                attr = entry[11]
                if attr == 0x0F:
                    lfn_entries.append(entry)
                    continue
                name = (_decode_lfn(lfn_entries) if lfn_entries else _short_name(entry)).casefold()
                lfn_entries = []
                if name != part:
                    continue
                first_cluster = (struct.unpack_from('<H', entry, 20)[0] << 16) | struct.unpack_from('<H', entry, 26)[0]
                size, = struct.unpack_from('<I', entry, 28)
                found = {'entry_offset': at, 'cluster': first_cluster, 'size': size, 'attr': attr,
                         'path': '/'.join(wanted[:depth + 1])}
                break
            if found:
                break
        if not found:
            raise ValueError("Missing FAT member " + member)
        if depth == len(wanted) - 1:
            return found
        if not found['attr'] & 0x10:
            raise ValueError("FAT path component is not a directory: " + member)
        cluster = found['cluster']
    raise AssertionError("unreachable")


def patch_fat_file(path: Path, output: Path) -> str:
    if path.resolve() == output.resolve():
        raise ValueError("Input and output FAT must differ")
    member = "/EFI/UniXNU/Payloads/kernel.macho.adt"
    image = bytearray(path.read_bytes())
    entry = _fat32_find(image, member)
    _, cluster_bytes, _, _, _ = _fat32_layout(image)
    chain = _fat32_chain(image, entry['cluster'])
    allocated = len(chain) * cluster_bytes
    original = bytearray()
    for offset in chain:
        original.extend(image[offset:offset + cluster_bytes])
    original = bytes(original[:entry['size']])
    changed = add_scratch_data_marker(original)
    if len(changed) > allocated:
        raise ValueError("ADT marker does not fit its existing FAT allocation")
    cursor = 0
    for offset in chain:
        chunk = changed[cursor:cursor + cluster_bytes]
        image[offset:offset + len(chunk)] = chunk
        if len(chunk) < cluster_bytes:
            image[offset + len(chunk):offset + cluster_bytes] = bytes(cluster_bytes - len(chunk))
        cursor += len(chunk)
    struct.pack_into('<I', image, entry['entry_offset'] + 28, len(changed))
    output.write_bytes(image)
    with PyFatFS(str(output), read_only=True) as volume:
        readback = volume.readbytes(member)
    if readback != changed:
        raise ValueError("FAT ADT readback mismatch")
    return hashlib.sha256(changed).hexdigest()
