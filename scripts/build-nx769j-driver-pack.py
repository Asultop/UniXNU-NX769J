#!/usr/bin/env python3
"""Build the NX769J vendor_boot driver-pack member consumed by ResidentLoader."""
import argparse
import hashlib
import json
from pathlib import Path
from nx769j_driver_pack import (ABI, pack, parse, manifest_from_plan, parse_manifest,
                                pack_bundle, parse_bundle)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', type=Path, required=True)
    ap.add_argument('--module', action='append', default=[], metavar='NAME=PATH',
                    help='DXPI image for one externalized module; repeatable')
    ap.add_argument('--payload', type=Path, help='prebuilt DXPB bundle payload')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--abi', type=int, default=ABI)
    ap.add_argument('--report', type=Path)
    a = ap.parse_args()
    raw = a.manifest.read_bytes()
    if raw.lstrip().startswith(b'{'):
        manifest = manifest_from_plan(json.loads(raw))
        manifest_report = parse_manifest(manifest)
    else:
        manifest = raw
        manifest_report = None
    if a.module and a.payload:
        ap.error('use either --module or --payload')
    if a.module:
        images = []
        for spec in a.module:
            if '=' not in spec:
                ap.error('--module expects NAME=PATH')
            name, path = spec.split('=', 1)
            images.append((name, Path(path).read_bytes()))
        payload = pack_bundle(images)
        payload_report = parse_bundle(payload)
    elif a.payload:
        payload = a.payload.read_bytes()
        payload_report = parse_bundle(payload)
    else:
        ap.error('at least one --module or --payload is required')
    blob = pack(manifest, payload, a.abi)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(blob)
    report = parse(blob) | {
        'bytes': len(blob),
        'manifest_sha256': hashlib.sha256(manifest).hexdigest(),
        'manifest_kind': 'binary-plan' if manifest_report else 'raw',
        'payload_kind': 'bundle',
        'modules': manifest_report['module_count'] if manifest_report else 0,
        'implemented': manifest_report['implemented_count'] if manifest_report else 0,
        'images': [{'name': row['name'], 'bytes': row['image_bytes'],
                    'text_va': hex(row['image']['text_va']),
                    'data_va': hex(row['image']['data_va']),
                    'text_bytes': row['image']['text_bytes'],
                    'data_bytes': row['image']['data_bytes'],
                    'bss_bytes': row['image']['bss_bytes']} for row in payload_report],
    }
    if a.report:
        a.report.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(f'driver-pack bytes={len(blob)} abi={report["abi"]} crc32={report["payload_crc32"]:08x} '
          f'images={len(payload_report)}')


if __name__ == '__main__':
    main()