#!/usr/bin/env python3
"""Add the NX769J development Data policy to an Apple device tree."""
import argparse
import hashlib
import json
import shutil
import struct
from pathlib import Path

from pyfatfs.PyFatFS import PyFatFS

PROPERTY = 'DoNotUseSEP'
PROPERTY_VALUE = struct.pack('<I', 1)
ADT_PATH = '/EFI/UniXNU/Payloads/kernel.macho.adt'


def require(value, message):
    if not value:
        raise ValueError(message)


def encode_property(name, data):
    key = name.encode('ascii') if isinstance(name, str) else name
    require(0 < len(key) <= 31, 'ADT property name must contain 1 to 31 bytes')
    return struct.pack('<32sI', key, len(data)) + data + bytes(-len(data) % 4)


def encode_node(name, properties=(), children=()):
    raw = [('name', name.encode('ascii') + b'\0'), *properties]
    result = struct.pack('<II', len(raw), len(children))
    for key, data in raw:
        result += encode_property(key, data)
    return result + b''.join(children)


def parse_node(blob, start):
    require(0 <= start <= len(blob) - 8, 'Truncated ADT node header')
    prop_count, child_count = struct.unpack_from('<2I', blob, start)
    require(prop_count <= 4096 and child_count <= 4096, 'Unreasonable ADT node counts')
    offset = start + 8
    properties = []
    names = {}
    for _ in range(prop_count):
        require(offset + 36 <= len(blob), 'Truncated ADT property header')
        key = blob[offset:offset + 32].split(b'\0', 1)[0]
        offset += 32
        raw_length, = struct.unpack_from('<I', blob, offset)
        offset += 4
        length = raw_length & 0x7fffffff
        end = offset + length
        require(end <= len(blob), 'Truncated ADT property value')
        properties.append((key, raw_length, offset, end))
        text = key.decode('ascii', 'replace')
        require(text not in names, 'Duplicate ADT property ' + repr(key))
        names[text] = (raw_length, blob[offset:end])
        offset = end + (-length % 4)
    property_end = offset
    children = []
    for _ in range(child_count):
        child_end, child = parse_node(blob, offset)
        children.append(child)
        offset = child_end
    require(offset <= len(blob), 'Truncated ADT child')
    return offset, {
        'start': start,
        'end': offset,
        'property_end': property_end,
        'property_count': prop_count,
        'child_count': child_count,
        'properties': properties,
        'property_map': names,
        'children': children,
    }


def parse_adt(blob):
    require(len(blob) >= 8, 'Empty ADT')
    end, root = parse_node(blob, 0)
    require(end == len(blob), 'Trailing bytes after ADT root')
    require(root['property_map'].get('name', (None, None))[1] == b'device-tree\0',
            'ADT root is not device-tree')
    return root


def filesystems_nodes(root):
    return [child for child in root['children']
            if child['property_map'].get('name', (None, None))[1] == b'filesystems\0']


def has_policy(blob):
    root = parse_adt(blob)
    nodes = filesystems_nodes(root)
    if len(nodes) != 1:
        return False
    return nodes[0]['property_map'].get(PROPERTY) == (4, PROPERTY_VALUE)


def patch_adt(blob):
    root = parse_adt(blob)
    nodes = filesystems_nodes(root)
    require(len(nodes) <= 1, 'ADT contains multiple filesystems nodes')
    if not nodes:
        added = encode_node('filesystems', [(PROPERTY, PROPERTY_VALUE)])
        result = bytearray(blob + added)
        struct.pack_into('<I', result, 4, root['child_count'] + 1)
        result = bytes(result)
    else:
        node = nodes[0]
        existing = node['property_map'].get(PROPERTY)
        if existing is not None:
            require(existing == (4, PROPERTY_VALUE), 'DoNotUseSEP must equal the four-byte value 1')
            return blob
        result = blob[:node['property_end']] + encode_property(PROPERTY, PROPERTY_VALUE) + blob[node['property_end']:]
        result = bytearray(result)
        struct.pack_into('<I', result, node['start'], node['property_count'] + 1)
        result = bytes(result)
    require(has_policy(result), 'Patched ADT did not retain DoNotUseSEP')
    original = parse_adt(blob)
    updated = parse_adt(result)
    require(updated['child_count'] == original['child_count'] + (0 if nodes else 1),
            'Unexpected root child count after patch')
    return result


def verify_adt(blob):
    root = parse_adt(blob)
    nodes = filesystems_nodes(root)
    require(len(nodes) == 1, 'ADT requires exactly one filesystems node')
    require(nodes[0]['property_map'].get(PROPERTY) == (4, PROPERTY_VALUE),
            'ADT filesystems node requires DoNotUseSEP=1')
    return True


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def patch_payload(fat_path, output_fat, report_path=None, output_report=None):
    require(fat_path.is_file() and output_fat != fat_path, 'Payload patch needs distinct input and output files')
    output_fat.parent.mkdir(parents=True, exist_ok=True)
    require(not output_fat.exists(), 'Payload output already exists')
    shutil.copyfile(fat_path, output_fat)
    with PyFatFS(str(output_fat)) as volume:
        original = volume.readbytes(ADT_PATH)
        updated = patch_adt(original)
        volume.remove(ADT_PATH)
        volume.writebytes(ADT_PATH, updated)
        names = set(volume.walk.files())
    result = {
        'input_payload_sha256': sha256(fat_path.read_bytes()),
        'output_payload_sha256': sha256(output_fat.read_bytes()),
        'input_adt_sha256': sha256(original),
        'output_adt_sha256': sha256(updated),
        'files': sorted(names),
    }
    if report_path is not None:
        require(output_report is not None and not output_report.exists(), 'Report output must be new')
        report = json.loads(report_path.read_bytes())
        if 'payload_sha256' in report:
            require(report['payload_sha256'] == result['input_payload_sha256'], 'Payload report hash mismatch')
            report['payload_sha256'] = result['output_payload_sha256']
        if 'adt_sha256' in report:
            require(report['adt_sha256'] == result['input_adt_sha256'], 'ADT report hash mismatch')
            report['adt_sha256'] = result['output_adt_sha256']
        require(report.get('payload_bytes', output_fat.stat().st_size) == output_fat.stat().st_size,
                'Payload report size mismatch')
        output_report.write_text(json.dumps(report, indent=2) + '\n')
        result['output_report'] = str(output_report)
    verify_payload(output_fat, result['files'])
    return result


def verify_payload(fat_path, expected_files):
    with PyFatFS(str(fat_path), read_only=True) as volume:
        require(set(volume.walk.files()) == set(expected_files), 'Payload file set changed')
        verify_adt(volume.readbytes(ADT_PATH))
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    adt = sub.add_parser('adt', help='patch one kernel.macho.adt')
    adt.add_argument('input', type=Path)
    adt.add_argument('output', type=Path)
    payload = sub.add_parser('payload', help='patch kernel.macho.adt inside a payload FAT')
    payload.add_argument('--fat', type=Path, required=True)
    payload.add_argument('--output-fat', type=Path, required=True)
    payload.add_argument('--report', type=Path)
    payload.add_argument('--output-report', type=Path)
    args = parser.parse_args()
    if args.command == 'adt':
        require(args.input.is_file() and args.output != args.input, 'ADT patch needs distinct input and output files')
        require(not args.output.exists(), 'ADT output already exists')
        data = patch_adt(args.input.read_bytes())
        args.output.write_bytes(data)
        print(json.dumps({'input_sha256': sha256(args.input.read_bytes()),
                          'output_sha256': sha256(data), 'bytes': len(data)}, indent=2))
    else:
        print(json.dumps(patch_payload(args.fat, args.output_fat, args.report, args.output_report), indent=2))


if __name__ == '__main__':
    main()
