#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Audit a closed NX769J R272 AIR export. Never install or execute a shader.

The kernel exporter must establish the writer and shadow ownership. The host
binds the local run records, excludes the saved R295 cache and validates the
wire records and NMAC bytes. No raw payload, key or shader name goes to stdout.
"""
import argparse
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

if __package__:
    from . import nx769j_display_widget_archive as hfs
    from . import nx769j_display_widget_trace as trace
else:
    import nx769j_display_widget_archive as hfs
    import nx769j_display_widget_trace as trace


R272 = 'd0975010b355939a736bcd6316c99f02518bd586b2d535f0a5b4cefcf1701c9d'
CATALOG = 'f2cdbe039eacbdb207795c15220b663266e3416425318d034133158478e1e5a2'
REVISION = (b'air-to-nir-v121-tpcap0-w128r20mw6w4i2750-a750r3-up67-aliasrt-preimm-'
            b'ldga-ldgk-ubo19-earlypre-t2clamp-ibf32-mipw+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d')
CHIP = 0x43051401
MAX_FILES, MAX_FILE, MAX_TOTAL, CHUNK = 32, 65536, 512 * 1024, 96
# The only accepted incremental base is the independently verified R344 include.
BASE_COUNT, BASE_BYTES = 31, 205743
BASE_INCLUDE_SHA256 = 'd9eee7414d862a86588dd980cc096c10d9e884402afec80510150657a258c4ac'
BASE_NMAC_SHA256 = '1a5d37c81f6f4d04759e4da0f0ab875231c5df88fca09dd4345dc5e203cf1608'
MAX_MERGED = BASE_COUNT + MAX_FILES
HEADER = struct.Struct('<4s15I32s32s')
REFLECTION = struct.Struct('<118I')
# air_cache.cpp decode_cache_blob, in the order of the seven counts in the header.
# Each tuple holds the record size, maximum count and optional fixed string size.
TABLES = ((104, 4096, 64), (108, 1024, 64), (108, 1024, 64), (80, 4096, 64),
          (24, 4096, 0), (136, 256, 64), (4, 65536, 0))
KEY = re.compile(r'[0-9a-f]{64}')
ROW = re.compile(rb'(?:\[ *[0-9]{1,10}\.[0-9]{1,7}\]: )?NX769J AIR([BDE]) i=([1-9][0-9]?)'
                 rb'( [^\r\n]*)?\r?\n')
BEGIN = re.compile(rb' k=([0-9a-f]{64}) n=([1-9][0-9]{2,4})')
DATA = re.compile(rb' o=(0|[1-9][0-9]{0,4}) v=([0-9A-Fa-f]{2,192})')
MARKER = re.compile(rb'NX769J AIR[BDE]\b(?: i=([0-9]{1,2})\b)?')
SUMMARY = re.compile(rb'(?:\[ *[0-9]{1,10}\.[0-9]{1,7}\]: )?NX769J AIR '
                     rb'(?:end sent=([0-9]{1,2}) bytes=([0-9]{1,6})|'
                     rb'eligible=([0-9]{1,10}(?:/[0-9]{1,10}){5}))\r?\n')
SEED_STATUS = b'NX769J AIR seed added=31 count=31 status=0'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate_blob(blob, key):
    """Check the R272 encoder's layout, reflection tables and both digests."""
    require(129 <= len(blob) <= MAX_FILE and KEY.fullmatch(key), 'invalid size or key')
    magic, fmt, abi, chip, payload, rev_len, ir3_len, *tail = HEADER.unpack_from(blob)
    counts = tail[:7]
    require((magic, fmt, abi, chip) == (b'NMAC', 12, 6, CHIP), 'wrong cache profile')
    require(tail[7:9] == [0, 0] and tail[9] == bytes.fromhex(key), 'header or key mismatch')
    require(payload == len(blob) - HEADER.size and rev_len == len(REVISION), 'length mismatch')
    require(sha256(blob[:96] + blob[128:]).digest() == tail[10], 'file digest mismatch')
    start = HEADER.size + rev_len
    require(blob[HEADER.size:start] == REVISION, 'compiler revision mismatch')
    code = start + REFLECTION.size
    end = code + ir3_len
    require(ir3_len and ir3_len % 128 == 0 and end <= len(blob), 'invalid IR3 extent')
    r = REFLECTION.unpack_from(blob, start)
    require(r[0] == CHIP and r[1] in (0, 1, 2) and r[3] == ir3_len,
            'reflection identity mismatch')
    # R272 stores padded IR3. The instruction count may cover a shorter prefix.
    require(0 < r[2] * 4 <= ir3_len and r[2] % 2 == 0 and 0 < r[5] * 128 <= ir3_len and
            r[35] + r[36] <= ir3_len and r[80] <= 4 and r[101] <= 8, 'bad reflection counts')
    require(sha256(blob[code:end]).digest() == blob[start + 76:start + 108],
            'IR3 digest mismatch')
    for n, (size, maximum, name_size) in zip(counts, TABLES):
        require(n <= maximum and end + n * size <= len(blob), 'bad table extent')
        if name_size:
            for pos in range(end + size, end + n * size + 1, size):
                name = blob[pos - name_size:pos]
                zero = name.find(b'\0')
                require(zero >= 0 and not any(name[zero:]), 'bad fixed string')
        end += n * size
    require(end == len(blob), 'unexpected table tail')
    return r[1]


@dataclass
class Entry:
    key: str = field(repr=False)
    size: int
    content: bytearray = field(default_factory=bytearray, repr=False)
    complete: bool = False
    stage: int | None = None


@dataclass
class Report:
    entries: dict = field(default_factory=dict, repr=False)
    rejected: dict = field(default_factory=dict)
    malformed: int = 0
    echoes: int = 0
    source_sha256: str = ''
    base_blobs: tuple = field(default=(), repr=False)

    def reject(self, index, reason):
        self.entries.pop(index, None)
        self.rejected.setdefault(index, reason)

    def summary(self):
        result = dict(valid=len(self.entries), bytes=sum(e.size for e in self.entries.values()),
                      rejected=self.rejected, malformed=self.malformed, echoes=self.echoes)
        if self.base_blobs:
            result.update(base_files=len(self.base_blobs), base_bytes=sum(map(len, self.base_blobs)))
        return result


def parse_stream(stream, previous):
    """Reassemble independent file IDs. Any conflict permanently revokes that ID."""
    out = Report()
    keys = {}
    reserved = consumed = 0
    digest = sha256()
    while raw := stream.readline(65537):
        consumed += len(raw)
        require(len(raw) <= 65536 and consumed <= 64 << 20, 'shutdown stream too large')
        digest.update(raw)
        if b'NX769J AIR' not in raw:
            continue
        row = ROW.fullmatch(raw)
        if not row or int(row[2]) > MAX_FILES or raw.count(b'NX769J AIR') != 1:
            markers = list(MARKER.finditer(raw))
            if markers:
                out.malformed += 1
                for marker in markers:
                    if marker[1]:
                        bad = int(marker[1])
                        if 1 <= bad <= MAX_FILES:
                            out.reject(bad, 'malformed row')
                    else:
                        for idx, item in list(out.entries.items()):
                            if not item.complete:
                                out.reject(idx, 'unattributed fragment')
            continue
        index, body = int(row[2]), row[3] or b''
        if index in out.rejected:
            continue
        entry = out.entries.get(index)
        try:
            if row[1] == b'B':
                header = BEGIN.fullmatch(body)
                require(header, 'invalid begin')
                key, size = header[1].decode('ascii'), int(header[2])
                if entry:
                    require((entry.key, entry.size) == (key, size), 'conflicting begin')
                    out.echoes += 1
                    continue
                require(129 <= size <= MAX_FILE, 'file limit')
                require(key not in previous, 'existing R295 entry')
                if key in keys:
                    out.reject(keys[key], 'duplicate key')
                    raise ValueError('duplicate key')
                require(reserved + size <= MAX_TOTAL, 'capture limit')
                keys[key] = index
                reserved += size
                out.entries[index] = Entry(key, size)
                continue
            require(entry, 'missing begin')
            if row[1] == b'D':
                part = DATA.fullmatch(body)
                require(part and not len(part[2]) % 2, 'invalid data')
                offset, value = int(part[1]), bytes.fromhex(part[2].decode('ascii'))
                require(offset % CHUNK == 0 and offset <= len(entry.content) and
                        len(value) == min(CHUNK, entry.size - offset), 'bad offset or chunk length')
                if offset < len(entry.content):
                    require(entry.content[offset:offset + len(value)] == value, 'conflicting echo')
                    out.echoes += 1
                else:
                    require(not entry.complete, 'data after end')
                    entry.content.extend(value)
            else:
                require(not body and len(entry.content) == entry.size, 'invalid end')
                if entry.complete:
                    out.echoes += 1
                else:
                    entry.stage = validate_blob(entry.content, entry.key)
                    entry.complete = True
        except ValueError as exc:
            out.reject(index, str(exc))
    for index, entry in list(out.entries.items()):
        if not entry.complete:
            out.reject(index, 'missing end')
    out.source_sha256 = digest.hexdigest()
    return out


def check_counts(capture, report, *, incremental=False):
    """Require a frozen producer snapshot and an exact trailer for incremental exports."""
    previous = None
    records = ended = False
    fingerprint = sha256()
    consumed = 0
    with capture.open('rb') as stream:
        while line := stream.readline(65537):
            consumed += len(line)
            require(len(line) <= 65536 and consumed <= 64 << 20, 'invalid shutdown size')
            fingerprint.update(line)
            if incremental:
                require(not any(m in line for m in (trace.BOOT_LEASE, b'panic(cpu', b'NX769J EARLY panic',
                                                    b'NX769J WD RESET')), 'unexpected boot in shutdown')
                if b'NX769J AIR' in line:
                    require(ROW.fullmatch(line) or SUMMARY.fullmatch(line),
                            'unexpected incremental AIR row')
            if incremental and MARKER.search(line):
                require(previous is not None and not ended, 'AIR record outside producer summaries')
                records = True
            if b'NX769J AIR end' not in line and b'NX769J AIR eligible' not in line:
                continue
            match = SUMMARY.fullmatch(line)
            require(match, 'damaged producer summary')
            if match[3]:
                require(not incremental or not (records or ended), 'late producer snapshot')
                counts = tuple(map(int, match[3].split(b'/')))
                require(counts[0] <= 0xffffffff and previous in (None, counts) and counts[-1] == len(report.entries)
                        and all(a >= b for a, b in zip(counts, counts[1:])),
                        'incomplete or conflicting producer counts')
                previous = counts
            else:
                require(not incremental or previous is not None, 'missing producer snapshot')
                ended = True
                require(int(match[1]) == len(report.entries) and int(match[2]) == report.summary()['bytes'],
                        'incomplete or conflicting producer summary')
    require(not incremental or ended, 'missing producer end')
    require(fingerprint.hexdigest() == report.source_sha256, 'changed shutdown capture')


def private_read(path, expected_size):
    before = hfs.local(path)
    s = path.lstat()
    require(s.st_nlink == 1 and s.st_size == expected_size, 'private file size or link mismatch')
    if os.name == 'posix':
        require(s.st_uid == os.geteuid() and not s.st_mode & 0o077, 'non-private input file')
    with path.open('rb') as f:
        data = f.read(expected_size + 1)
    require(len(data) == expected_size and hfs.local(path) == before, 'changed private file')
    return data


def read_base(path):
    """Decode only the pinned private R344 include. Do not evaluate C expressions."""
    before = hfs.local(path)
    require(0 < before[2] <= 3 << 20, 'invalid base include size')
    folder = path.parent.lstat()
    if os.name == 'posix':
        require(folder.st_uid == os.geteuid() and not folder.st_mode & 0o077,
                'base directory must be private')
    data = private_read(path, before[2])
    require(sha256(data).hexdigest() == BASE_INCLUDE_SHA256, 'wrong R344 base include')
    ranges = re.findall(rb'(?m)^    \{([0-9]+)u, ([0-9]+)u\},$', data)
    packed = bytes.fromhex(b''.join(re.findall(rb'0x([0-9a-f]{2}),', data)).decode('ascii'))
    require(len(ranges) == BASE_COUNT and len(packed) == BASE_BYTES and
            sha256(packed).hexdigest() == BASE_NMAC_SHA256, 'wrong R344 NMAC inventory')
    index, blobs = 0, []
    for offset, extent in ranges:
        require(int(offset) == index and int(extent) <= BASE_BYTES - index, 'bad R344 extent')
        blob = packed[index:index + int(extent)]
        validate_blob(blob, blob[64:96].hex())
        require(not blobs or blobs[-1][64:96] < blob[64:96], 'unordered R344 inventory')
        blobs.append(blob)
        index += len(blob)
    require(index == BASE_BYTES and before == hfs.local(path), 'incomplete or changed R344 base')
    return tuple(blobs)


def check_install(primary):
    """Require the timestamped install result in this boot's closed primary stream."""
    raw = trace.closed_raw(primary)
    diag = trace.transport(raw)
    require(diag['leases'] == 1 and b'panic(cpu' not in raw and not any(diag[k] for k in (
        'drop_reports', 'partial_drop_markers', 'wd_reset', 'panic')), 'invalid primary boot stream')
    boot = raw.index(trace.BOOT_LEASE) + len(trace.BOOT_LEASE)
    timed = echoes = 0
    for line in trace.console(raw[boot:], diag):
        if b'NX769J AIR seed' not in line:
            continue
        clock = trace.CLOCK.match(line)
        require(line[clock.end() if clock else 0:] == SEED_STATUS, 'wrong AIR seed result')
        if clock:
            timed += 1
        else:
            echoes += 1
    require(timed == 1 and echoes <= 1 and raw.count(b'NX769J AIR seed') == timed + echoes
            and not diag['early_failure'], 'missing or ambiguous AIR seed installation')


def prior_keys(rollback):
    """Read only the pinned R295 catalog extents in the first backup chunk."""
    chunk = rollback / 'backup-00/data.bin'
    identity = hfs.local(chunk)
    require(identity[2] == 512 << 20, 'wrong R295 chunk size')
    with chunk.open('rb') as source:
        source.seek(1024)
        volume = source.read(512)
        require(sha256(volume).hexdigest() == hfs.SLICES['header'][2], 'wrong R295 header')
        size, spans = hfs.fork(volume, 272)
        require(size == 12 << 20 and spans == ((19994, 1536), (21548, 1536)),
                'wrong R295 catalog extent')
        catalog = bytearray()
        for start, count in spans:
            source.seek(4096 * start)
            catalog.extend(source.read(4096 * count))
    require(hfs.local(chunk) == identity and sha256(catalog).hexdigest() == CATALOG,
            'wrong or changing R295 catalog')
    # The catalog digest pins directory 852 to mobile/Library/Caches/com.apple.backboardd/air-v3.
    dirs = {852: ''}
    files = []
    for (parent, name), row in hfs.records(catalog):
        if parent not in dirs or hfs.u16(row, 0) not in (1, 2):
            continue
        leaf = name.decode('utf-16be')
        if hfs.u16(row, 0) == 1 and re.fullmatch('[0-9a-f]{2}', leaf):
            dirs[hfs.u32(row, 8)] = dirs[parent] + leaf
        elif leaf.endswith('.nmir3'):
            key = leaf[:-6]
            require(KEY.fullmatch(key) and key[:4] == dirs[parent], 'bad R295 cache layout')
            files.append(key)
    require(len(files) == len(set(files)) == 114, 'incomplete R295 cache inventory')
    return set(files)


def metadata(path):
    before = hfs.local(path)
    require(0 < before[2] <= 1 << 20, 'invalid run metadata size')
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), 'ambiguous run metadata')
        return result

    obj = json.loads(path.read_bytes(), object_pairs_hook=unique)
    require(isinstance(obj, dict) and hfs.local(path) == before, 'invalid or changing metadata')
    return obj


def inspect_capture(capture, rollback=None, *, base_include=None):
    capture = capture.absolute()
    require(capture.name == 'shutdown.raw' and capture.parent.name == 'handset-cdc',
            'expected the closed handset-cdc/shutdown.raw')
    before = hfs.local(capture)
    require(0 < before[2] <= 64 << 20, 'invalid shutdown size')
    receipt = capture.with_name('record.json')
    run = capture.parent.parent
    profile = run / 'inputs/inputs.json'
    stamps = hfs.local(receipt), hfs.local(profile)
    rec, inputs = metadata(receipt), metadata(profile)
    require(rec.get('reason') == 'complete' and rec.get('orderly_attempted') is True
            and rec.get('orderly_receipt') is True and before[3] <= stamps[0][3],
            'missing final orderly receipt')
    members = inputs.get('members')
    command = inputs.get('command')
    incremental = base_include is not None
    mode = 'nx-air=3' if incremental else 'nx-air=1'
    require(inputs.get('target') == 'ios-27.0.1-24A446' and inputs.get('metal_profile') == 'r272'
            and inputs.get('hfs_mode') == 'shadow' and inputs.get('air_capture') is True
            and inputs.get('shadow_grow') is True and isinstance(command, str)
            and inputs.get('air_seed', False) is incremental
            and inputs.get('air_incremental', False) is incremental
            and [a for a in command.split() if a.partition('=')[0] == 'nx-air'] == [mode]
            and isinstance(members, dict) and members.get('gpuaddon') == R272,
            'expected the R272 shadow AIR capture profile')
    if incremental:
        rx = rec.get('rx')
        require(isinstance(rx, dict) and type(rx.get('bytes_read')) is int and
                rx['bytes_read'] == rec.get('bytes'), 'missing primary capture byte count')
        primary = capture.with_name('cdc.raw')
        base_include = base_include.absolute()
        proof = hfs.local(primary), hfs.local(base_include)
        check_install(primary)
        base = read_base(base_include)
    old = prior_keys(rollback if rollback is not None else run.parent / 'r295-reader/rollback')
    with capture.open('rb') as stream:
        report = parse_stream(stream, old)
    if incremental:
        require(not report.rejected and not report.malformed, 'incomplete incremental AIR records')
        check_counts(capture, report, incremental=True)
        keys = {blob[64:96].hex() for blob in base}
        require(not keys.intersection(old) and all(e.key not in keys for e in report.entries.values()),
                'duplicate base shader')
        require(len(base) + len(report.entries) <= MAX_MERGED and
                BASE_BYTES + report.summary()['bytes'] <= MAX_TOTAL, 'merged AIR limit exceeded')
        require(proof == (hfs.local(primary), hfs.local(base_include)),
                'incremental inputs changed during audit')
        report.base_blobs = base
    require(before == hfs.local(capture) and stamps == (hfs.local(receipt), hfs.local(profile)),
            'run changed during audit')
    return report


def save_private(report, path):
    """Write a private audit set with opaque filenames outside any live cache."""
    require(not report.base_blobs, 'incremental exports produce only a merged include')
    require(report.entries, 'no complete new shaders')
    path = path.absolute()
    require(not str(path).startswith(('\\\\', '//')) and '..' not in path.parts,
            'expected a local output')
    for parent in path.parents:
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_reparse_tag', 0),
                'output parent must be a local directory without links')
    require(os.name != 'nt' or sys.version_info >= (3, 13), 'private Windows output needs Python 3.13')
    path.mkdir(mode=0o700, exist_ok=False)
    # Some shared mounts ignore POSIX modes. Refuse to place even the first
    # byte there when the freshly created directory is visible to other users.
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_reparse_tag', 0)
            and (os.name == 'nt' or not info.st_mode & 0o077), 'private output mode unavailable')

    def put(name, content):
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
        with os.fdopen(os.open(path / name, flags, 0o600), 'wb') as dest:
            dest.write(content)

    files = []
    for index, item in sorted(report.entries.items()):
        name = f'shader-{index:02d}.nmir3'
        put(name, item.content)
        files.append(dict(id=index, file=name, key=item.key, bytes=item.size, stage=item.stage,
                          sha256=sha256(item.content).hexdigest()))
    manifest = dict(shutdown_sha256=report.source_sha256, gpuaddon_sha256=R272,
                    files=files, audit=report.summary())
    put('manifest.json', (json.dumps(manifest, indent=2) + '\n').encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='run/handset-cdc/shutdown.raw')
    parser.add_argument('--rollback', type=Path, help='R295 rollback directory if stored elsewhere')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--out', type=Path, help='new private directory for standalone capture files')
    mode.add_argument('--base-include', type=Path, help='audit incremental capture with the R344 include')
    args = parser.parse_args()
    try:
        report = inspect_capture(args.capture, args.rollback, base_include=args.base_include)
        print(json.dumps(report.summary(), sort_keys=True))
        if not report.entries:
            return 1
        if args.out:
            save_private(report, args.out)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
