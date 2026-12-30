#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Verify an R272 AIR export. Incremental output is for offline review only."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys

if __package__:
    from . import nx769j_gpu_air_seed as air
else:
    import nx769j_gpu_air_seed as air

require = air.require
INCLUDE = 'NX769jAirSeedData.inc'
REVIEW = 'NX769jAirSeedReview.inc'
private_read = air.private_read


def verify(capture, private, rollback=None):
    """Rebuild the manifest independently. Never use a filename supplied by external JSON."""
    capture, private = capture.absolute(), private.absolute()
    stamp = air.hfs.local(capture)
    report = air.inspect_capture(capture, rollback)
    require(1 <= len(report.entries) <= air.MAX_FILES and not report.rejected and not report.malformed,
            'AIR records are incomplete or conflicting')
    require(report.summary()['bytes'] <= air.MAX_TOTAL, 'AIR payload exceeds the limit')
    air.check_counts(capture, report)
    require(stamp == air.hfs.local(capture), 'changed shutdown file')

    manifest = private / 'manifest.json'
    air.hfs.local(manifest)
    folder = private.lstat()
    if os.name == 'posix':
        require(folder.st_uid == os.geteuid() and not folder.st_mode & 0o077,
                'input directory must be private')
    rows = []
    for index, item in sorted(report.entries.items()):
        name = f'shader-{index:02d}.nmir3'
        rows.append(dict(id=index, file=name, key=item.key, bytes=item.size, stage=item.stage,
                         sha256=sha256(item.content).hexdigest()))
    expected = dict(shutdown_sha256=report.source_sha256, gpuaddon_sha256=air.R272,
                    files=rows, audit=report.summary())
    # Compare the exact serialized form emitted by save_private. This also rejects
    # duplicate JSON fields, substituted types and unrecognized metadata.
    encoded = (json.dumps(expected, indent=2) + '\n').encode()
    require(private_read(manifest, len(encoded)) == encoded, 'private audit manifest mismatch')
    wanted = {'manifest.json'} | {row['file'] for row in rows}
    for child in private.iterdir():
        require(child.name in wanted, 'unexpected private directory entry')
        wanted.remove(child.name)
    require(not wanted, 'incomplete private directory')

    ordered = []
    for row in sorted(rows, key=lambda x: x['key']):
        blob = private_read(private / row['file'], row['bytes'])
        require(blob == report.entries[row['id']].content and sha256(blob).hexdigest() == row['sha256'],
                'private bytes differ from closed capture')
        require(air.validate_blob(blob, row['key']) == row['stage'], 'changed shader stage')
        ordered.append(blob)
    require(private.lstat().st_mtime_ns == folder.st_mtime_ns, 'changed private directory')
    return ordered


def render(blobs, *, incremental=False):
    lower, upper = (air.BASE_COUNT + 1, air.MAX_MERGED) if incremental else (1, air.MAX_FILES)
    require(lower <= len(blobs) <= upper and sum(map(len, blobs)) <= air.MAX_TOTAL,
            'invalid shader set size')
    lines = ['// Private R272 input. Keep outside source control.', '#pragma once',
             '#include <stdint.h>', 'struct nx_air_seed { unsigned offset, length; };',
             'static const struct nx_air_seed nx_air_seeds[] = {']
    offset = 0
    previous = None
    for blob in blobs:
        key = blob[64:96]
        require(previous is None or key > previous, 'duplicate or unordered input')
        air.validate_blob(blob, key.hex())
        lines.append(f'    {{{offset}u, {len(blob)}u}},')
        offset += len(blob)
        previous = key
    lines.extend(['};', 'static const uint8_t nx_air_seed_data[] = {'])
    for blob in blobs:
        for start in range(0, len(blob), 16):
            lines.append('    ' + ''.join(f'0x{b:02x},' for b in blob[start:start + 16]))
    lines.append('};')
    return ('\n'.join(lines) + '\n').encode('ascii')


def generate(capture, private, out, rollback=None, *, base_include=None):
    incremental = base_include is not None
    require((private is None) == incremental, 'choose one private input')
    out = out.absolute()
    source = base_include.absolute().parent if incremental else private.absolute()
    require(out != source and source not in out.parents, 'keep private input separate from output')
    require(not str(out).startswith(('\\\\', '//')) and '..' not in out.parts, 'local output required')
    for node in out.parents:
        s = node.lstat()
        require(stat.S_ISDIR(s.st_mode) and not getattr(s, 'st_reparse_tag', 0),
                'output ancestors must be local directories without links')
    require(os.name != 'nt' or sys.version_info >= (3, 13), 'private Windows output needs Python 3.13')
    if incremental:
        report = air.inspect_capture(capture, rollback, base_include=base_include)
        require(report.entries, 'no complete new shaders')
        blobs = sorted([*report.base_blobs, *(bytes(e.content) for e in report.entries.values())],
                       key=lambda b: b[64:96])
    else:
        blobs = verify(capture, private, rollback)
    data = render(blobs, incremental=incremental)
    out.mkdir(mode=0o700, exist_ok=False)
    s = out.lstat()
    require(stat.S_ISDIR(s.st_mode) and not getattr(s, 'st_reparse_tag', 0)
            and (os.name == 'nt' or not s.st_mode & 0o077), 'private output mode unavailable')
    # The current loader pins the 31-entry R344 include. A combined set
    # can also exceed its 32-slot limit. Never emit a drop-in replacement.
    target = out / (REVIEW if incremental else INCLUDE)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(target, flags, 0o600), 'wb') as f:
        f.write(data)
    require(private_read(target, len(data)) == data, 'private include readback failed')
    result = dict(files=len(blobs), bytes=sum(map(len, blobs)), include_sha256=sha256(data).hexdigest())
    if incremental:
        result.update(review_only=True, file=REVIEW,
                      base_files=len(report.base_blobs), new_files=len(report.entries),
                      nmac_sha256=sha256(b''.join(blobs)).hexdigest())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='closed run/handset-cdc/shutdown.raw')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--private', type=Path, help='complete standalone parser output')
    source.add_argument('--base-include', type=Path, help='pinned R344 include for offline review')
    parser.add_argument('--out', type=Path, required=True, help='new private output directory')
    parser.add_argument('--rollback', type=Path, help='R295 rollback directory if stored elsewhere')
    args = parser.parse_args()
    try:
        print(json.dumps(generate(args.capture, args.private, args.out, args.rollback,
                                  base_include=args.base_include), sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
