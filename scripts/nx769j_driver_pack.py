"""NX769J vendor_boot driver-pack envelope shared by packer and host checks."""
from __future__ import annotations
import binascii
import struct

MAGIC = 0x4B505844
VERSION = 1
ABI = 1
HEADER = struct.Struct('<IHHIIIII')
MAX_MANIFEST = 1 << 20

MANIFEST_MAGIC = 0x4D505844  # "DXPM" little endian
MANIFEST_VERSION = 1
MANIFEST_HEADER = struct.Struct('<IHHIIII')
MANIFEST_MODULE = struct.Struct('<16sIIII')
MANIFEST_MAX_MODULES = 32
MODULE_IMPLEMENTED = 1
MODULE_DEFERRED = 2
MODULE_REQUIRED = 4
MODULE_PACKED = 8

IMAGE_MAGIC = 0x49585044  # "DXPI"
IMAGE_VERSION = 2
IMAGE_HEADER = struct.Struct('<4I2Q6I')
IMAGE_MAX_BYTES = 1 << 20

BUNDLE_MAGIC = 0x42505844  # "DXPB"
BUNDLE_VERSION = 1
BUNDLE_HEADER = struct.Struct('<4I')
BUNDLE_ENTRY = struct.Struct('<16sII')
BUNDLE_MAX_MODULES = 16


def parse_image(blob: bytes) -> dict:
    """Validate one prelinked adapter image (DXPI version 2)."""
    if len(blob) < IMAGE_HEADER.size:
        raise ValueError('driver image is truncated')
    (magic, version, header_bytes, flags, text_va, data_va, text_bytes,
     data_bytes, advance_offset, quiesce_offset, bss_bytes,
     reserved1) = IMAGE_HEADER.unpack_from(blob)
    if (magic, version, header_bytes, flags, reserved1) != (
            IMAGE_MAGIC, IMAGE_VERSION, IMAGE_HEADER.size, 0, 0):
        raise ValueError('driver image header ABI mismatch')
    if not text_bytes or text_bytes > IMAGE_MAX_BYTES or data_bytes > IMAGE_MAX_BYTES:
        raise ValueError('driver image text/data length is invalid')
    if bss_bytes > IMAGE_MAX_BYTES or text_va & 15 or data_va & 15:
        raise ValueError('driver image alignment or BSS length is invalid')
    if advance_offset >= text_bytes or quiesce_offset >= text_bytes:
        raise ValueError('driver image entry offset lies outside text')
    if advance_offset & 3 or quiesce_offset & 3:
        raise ValueError('driver image entry offset is not instruction aligned')
    if IMAGE_HEADER.size + text_bytes + data_bytes != len(blob):
        raise ValueError('driver image length mismatch')
    return {'magic': magic, 'version': version, 'header_bytes': header_bytes,
            'text_va': text_va, 'data_va': data_va, 'text_bytes': text_bytes,
            'data_bytes': data_bytes, 'bss_bytes': bss_bytes,
            'advance_offset': advance_offset, 'quiesce_offset': quiesce_offset,
            'text': blob[IMAGE_HEADER.size:IMAGE_HEADER.size + text_bytes],
            'data': blob[IMAGE_HEADER.size + text_bytes:]}


def pack_image(text: bytes, *, text_va: int, data_va: int, advance_offset: int = 0,
               quiesce_offset: int | None = None, data: bytes = b'', bss_bytes: int = 0) -> bytes:
    """Build one DXPI version 2 image for host tests and pack tooling."""
    if quiesce_offset is None:
        quiesce_offset = advance_offset
    if not text or len(text) > IMAGE_MAX_BYTES or len(data) > IMAGE_MAX_BYTES or bss_bytes > IMAGE_MAX_BYTES:
        raise ValueError('driver image lengths are invalid')
    if text_va & 15 or data_va & 15:
        raise ValueError('driver image addresses are not 16-byte aligned')
    if advance_offset & 3 or quiesce_offset & 3 or advance_offset >= len(text) or quiesce_offset >= len(text):
        raise ValueError('driver image entry offsets are invalid')
    return IMAGE_HEADER.pack(IMAGE_MAGIC, IMAGE_VERSION, IMAGE_HEADER.size, 0, text_va, data_va,
                             len(text), len(data), advance_offset, quiesce_offset, bss_bytes, 0) + text + data


def pack_bundle(images: list[tuple[str, bytes]]) -> bytes:
    """Pack named DXPI images into one ordered DXPB payload."""
    if not 1 <= len(images) <= BUNDLE_MAX_MODULES:
        raise ValueError('driver bundle module count is invalid')
    names = set()
    prepared = []
    for name, blob in images:
        if not isinstance(name, str) or not name or len(name) > 15 or not name.isascii():
            raise ValueError('driver bundle module name is invalid')
        if name in names:
            raise ValueError('duplicate driver bundle module name')
        names.add(name)
        parse_image(blob)
        prepared.append((name.encode('ascii').ljust(16, b'\0'), blob))
    table_end = BUNDLE_HEADER.size + len(prepared) * BUNDLE_ENTRY.size
    offset = (table_end + 7) & ~7
    entries = []
    body = bytearray(b'\0' * (offset - table_end))
    for index, (raw_name, blob) in enumerate(prepared):
        entries.append(BUNDLE_ENTRY.pack(raw_name, offset, len(blob)))
        body += blob
        offset += len(blob)
        if index != len(prepared) - 1:
            pad = (-offset) & 7
            body += b'\0' * pad
            offset += pad
    header = BUNDLE_HEADER.pack(BUNDLE_MAGIC, BUNDLE_VERSION, BUNDLE_HEADER.size, len(prepared))
    blob = header + b''.join(entries) + bytes(body)
    parse_bundle(blob)
    return blob


def parse_bundle(blob: bytes) -> list[dict]:
    """Validate a DXPB payload and return its ordered module images."""
    if len(blob) < BUNDLE_HEADER.size:
        raise ValueError('driver bundle is truncated')
    magic, version, header_bytes, count = BUNDLE_HEADER.unpack_from(blob)
    if (magic, version, header_bytes) != (BUNDLE_MAGIC, BUNDLE_VERSION, BUNDLE_HEADER.size):
        raise ValueError('driver bundle header ABI mismatch')
    if not 1 <= count <= BUNDLE_MAX_MODULES:
        raise ValueError('driver bundle module count is invalid')
    table_end = BUNDLE_HEADER.size + count * BUNDLE_ENTRY.size
    if table_end > len(blob):
        raise ValueError('driver bundle table is truncated')
    rows = []
    seen = set()
    previous_end = table_end
    for index in range(count):
        raw_name, image_offset, image_bytes = BUNDLE_ENTRY.unpack_from(
            blob, BUNDLE_HEADER.size + index * BUNDLE_ENTRY.size)
        name = raw_name.split(b'\0', 1)[0]
        if not name or len(name) > 15 or raw_name != name.ljust(16, b'\0'):
            raise ValueError('driver bundle module name is invalid')
        text = name.decode('ascii')
        if text in seen:
            raise ValueError('duplicate driver bundle module name')
        seen.add(text)
        if image_offset & 7 or image_offset < previous_end or image_offset > len(blob):
            raise ValueError('driver bundle image offset is invalid')
        if image_bytes < IMAGE_HEADER.size or image_bytes > len(blob) - image_offset:
            raise ValueError('driver bundle image length is invalid')
        image = parse_image(blob[image_offset:image_offset + image_bytes])
        rows.append({'name': text, 'image_offset': image_offset,
                     'image_bytes': image_bytes, 'image': image})
        previous_end = image_offset + image_bytes
    if previous_end != len(blob):
        raise ValueError('driver bundle length mismatch')
    return rows


def manifest_from_plan(plan: dict) -> bytes:
    """Encode the resolved driver plan into the bounded kernel manifest ABI."""
    if (plan.get('schema'), plan.get('device'), plan.get('arch')) != (1, 'NX769J', 'arm64e'):
        raise ValueError('driver plan identity mismatch')
    rows = plan.get('modules')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MANIFEST_MAX_MODULES:
        raise ValueError('driver plan module count is invalid')
    names = set()
    records = []
    adapters = 0
    implemented = 0
    for index, row in enumerate(rows):
        name = row.get('name', '')
        if not isinstance(name, str) or not name or len(name) > 15 or not name.isascii():
            raise ValueError('driver plan module name is invalid')
        if name in names:
            raise ValueError('duplicate driver plan module name')
        names.add(name)
        dependencies = row.get('dependency_mask')
        stages = row.get('stage_mask')
        if not isinstance(dependencies, int) or not isinstance(stages, int):
            raise ValueError('driver plan masks are required')
        if dependencies & ~((1 << index) - 1) or stages & ~0x7F:
            raise ValueError('driver plan dependency or stage mask is invalid')
        if stages and (stages & 0x41) != 0x41:
            raise ValueError('driver plan must cover probe and ready')
        binding = row.get('native_binding')
        if binding not in ('implemented', 'pending'):
            raise ValueError('driver plan native binding is invalid')
        flags = 0
        if binding == 'implemented':
            adapters += 1
            if row.get('runtime_bound', True):
                flags |= MODULE_IMPLEMENTED
                implemented += 1
        if row.get('deferred'):
            flags |= MODULE_DEFERRED
        if row.get('required_for_daily_use'):
            flags |= MODULE_REQUIRED
        if row.get('externalized'):
            flags |= MODULE_PACKED
        records.append(MANIFEST_MODULE.pack(name.encode('ascii').ljust(16, b'\0'),
                                            dependencies, stages, flags, 0))
    if plan.get('native_bindings_complete') not in (None, adapters == len(rows)):
        raise ValueError('driver plan binding count mismatch')
    header = MANIFEST_HEADER.pack(MANIFEST_MAGIC, MANIFEST_VERSION, MANIFEST_HEADER.size,
                                  len(records), implemented, 0, 0)
    return header + b''.join(records)


def parse_manifest(blob: bytes) -> dict:
    if len(blob) < MANIFEST_HEADER.size:
        raise ValueError('driver manifest is truncated')
    magic, version, header_bytes, count, implemented, reserved0, reserved1 = MANIFEST_HEADER.unpack_from(blob)
    if (magic, version, header_bytes, reserved0, reserved1) != (
            MANIFEST_MAGIC, MANIFEST_VERSION, MANIFEST_HEADER.size, 0, 0):
        raise ValueError('driver manifest header ABI mismatch')
    if not 1 <= count <= MANIFEST_MAX_MODULES or implemented > count:
        raise ValueError('driver manifest counts are invalid')
    if len(blob) != MANIFEST_HEADER.size + count * MANIFEST_MODULE.size:
        raise ValueError('driver manifest length mismatch')
    modules = []
    seen = set()
    for index in range(count):
        raw_name, dependencies, stages, flags, reserved = MANIFEST_MODULE.unpack_from(
            blob, MANIFEST_HEADER.size + index * MANIFEST_MODULE.size)
        name = raw_name.split(b'\0', 1)[0]
        if not name or len(name) > 15 or raw_name != name.ljust(16, b'\0'):
            raise ValueError('driver manifest module name is invalid')
        text = name.decode('ascii')
        if text in seen:
            raise ValueError('duplicate driver manifest module name')
        seen.add(text)
        if dependencies & ~((1 << index) - 1) or stages & ~0x7F or flags & ~0xF or reserved:
            raise ValueError('driver manifest module masks are invalid')
        if stages and (stages & 0x41) != 0x41:
            raise ValueError('driver manifest module misses probe or ready')
        modules.append({'name': text, 'dependency_mask': dependencies, 'stage_mask': stages,
                        'implemented': bool(flags & MODULE_IMPLEMENTED),
                        'deferred': bool(flags & MODULE_DEFERRED),
                        'required': bool(flags & MODULE_REQUIRED),
                        'packed': bool(flags & MODULE_PACKED)})
    if sum(row['implemented'] for row in modules) != implemented:
        raise ValueError('driver manifest implemented count mismatch')
    return {'magic': magic, 'version': version, 'module_count': count,
            'implemented_count': implemented, 'modules': modules}


def pack(manifest: bytes, payload: bytes, abi: int = ABI) -> bytes:
    binary = len(manifest) >= 4 and struct.unpack_from('<I', manifest)[0] == MANIFEST_MAGIC
    if not manifest or len(manifest) > MAX_MANIFEST or (not binary and b'\0' in manifest):
        raise ValueError('manifest must be nonempty bounded text or binary plan bytes')
    if binary:
        parse_manifest(manifest)
    if not payload or len(payload) > 0xFFFFFFFF:
        raise ValueError('driver payload must be nonempty and fit uint32')
    return HEADER.pack(MAGIC, VERSION, HEADER.size, abi, len(manifest),
                       len(payload), binascii.crc32(payload) & 0xFFFFFFFF, 0) + manifest + payload


def parse(blob: bytes) -> dict:
    if len(blob) < HEADER.size:
        raise ValueError('driver pack is truncated')
    magic, version, header_bytes, abi, manifest_bytes, payload_bytes, crc, reserved = HEADER.unpack_from(blob)
    if (magic, version, header_bytes, reserved) != (MAGIC, VERSION, HEADER.size, 0):
        raise ValueError('driver pack header ABI mismatch')
    if not manifest_bytes or manifest_bytes > MAX_MANIFEST or not payload_bytes:
        raise ValueError('driver pack lengths are invalid')
    end = HEADER.size + manifest_bytes + payload_bytes
    if end != len(blob):
        raise ValueError('driver pack length mismatch')
    manifest = blob[HEADER.size:HEADER.size + manifest_bytes]
    payload = blob[HEADER.size + manifest_bytes:]
    binary = len(manifest) >= 4 and struct.unpack_from('<I', manifest)[0] == MANIFEST_MAGIC
    if binary:
        parse_manifest(manifest)
    elif b'\0' in manifest:
        raise ValueError('driver pack text manifest contains NUL')
    if (binascii.crc32(payload) & 0xFFFFFFFF) != crc:
        raise ValueError('driver pack payload CRC mismatch')
    return {'magic': magic, 'version': version, 'abi': abi,
            'manifest_bytes': manifest_bytes, 'payload_bytes': payload_bytes,
            'payload_crc32': crc}