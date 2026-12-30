#!/usr/bin/env python3
"""Read-only HFSX widget-store preflight and interrupted-pair classification.

Inspect a closed 16 GiB raw clone, or reconstruct selected R292 windows from
the pinned R315 growth plan and R295 rollback. No mount, replay or writes.
No output from this tool can authorize a device operation.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'tools')]
try:
    import nx769j_hfs_growth as growth
    from nx769j_display_calendar import CHUNK, SLICES, require
    from nx769j_display_calendar_parent import STORES
finally:
    del sys.path[:2]

PAGE = 4096
BLOCKS = 4194304
BASE = 786432
CATALOG = '601e3c74376af6affda13937a258b74303a2e8e7ee203050c989d254b3498f68'
PRIMARY = '0806aea3825d3aea30805e3ea6f9c6a589a0182c578f954ee54daaf7fade5b39'
ALTERNATE = '42a3e7f2a88851384931e7600b87a958243909a8ad5364e012c0324ce6211c02'
JOURNAL_MAP = 'b9b79c64bfaf18b6c2d421f6f6d1a2580bcce2478d6ea4ae9b9f0f9f87b7a5c3'
ACTIVE = 'com.apple.LaunchServices-33554481-v2.csstore'
NAMES = (ACTIVE, 'SystemDataOnly-' + ACTIVE, '.nx769j-widget-main', '.nx769j-widget-system')
HISTORY = ('.nx769j-' + ACTIVE, '.nx769j-r281-' + ACTIVE)
CHAIN = ((53, 'mobile'), (281, 'Containers'), (291, 'Data'), (294, 'InternalDaemon'),
         (6728, None), (6730, 'Library'), (6732, 'Caches'))


def u16(data, offset):
    return struct.unpack_from('>H', data, offset)[0]


def u32(data, offset):
    return struct.unpack_from('>I', data, offset)[0]


def local(path):
    require(not str(path).startswith(('\\\\', '//')) and '..' not in path.parts,
            'Expected a local path')
    for node in [*reversed(path.absolute().parents), path.absolute()]:
        info = node.lstat()
        require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_reparse_tag', 0),
                'Symlink or reparse point in offline input')
    require(stat.S_ISREG(info.st_mode), 'Expected a regular file')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class OfflineRanges:
    """Bound local reads, including hash verification of touched delta rows."""
    def __init__(self, *, image=None, plan=None, rollback=None):
        self.image, self.plan, self.rollback = image, plan, rollback
        self.files, self.touched, self.total = {}, set(), 0
        if image is not None:
            require(plan is None and rollback is None and image.suffix.lower() == '.raw',
                    'Use one closed .raw image')
            self.check(image, BLOCKS * PAGE)
            return
        require(plan and rollback, 'The plan requires its R295 rollback')
        path = plan / 'delta.json'
        length = local(path)[2]
        require(0 < length < 1 << 20, 'Bad plan size')
        manifest = json.loads(self.slice(path, length, 0, length))
        canonical = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()
        require(sha256(canonical).hexdigest() == growth.PLAN and
                manifest['target'] == growth.TARGET, 'Unexpected R315 plan')
        rows, self.length = growth.bound_rows(manifest['rows'])
        self.rows = sorted(rows, key=lambda row: row['lba'])
        self.check(plan / 'after.bin', self.length)
        start, size, expected = SLICES['header']
        require(sha256(self.original(start, size)).hexdigest() == expected, 'Wrong rollback')

    def check(self, file, length):
        info = local(file)
        require(info[2] == length and self.files.setdefault(file, info) == info, 'Changed input')

    def slice(self, file, length, offset, size):
        require(0 <= offset <= length - size and 0 < size <= 32 << 20 and
                self.total + size <= 96 << 20, 'Read outside the offline budget')
        self.check(file, length)
        with file.open('rb') as stream:
            info = os.fstat(stream.fileno())
            require((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) == self.files[file],
                    'Changed file handle')
            stream.seek(offset)
            result = stream.read(size)
        require(len(result) == size, 'Short offline read')
        self.total += size
        return result

    def original(self, offset, length):
        require(0 <= offset <= BASE * PAGE - length, 'Uncovered rollback range')
        data = bytearray()
        while length:
            index, start = divmod(offset, CHUNK)
            count = min(length, CHUNK - start)
            path = self.rollback / f'backup-{index:02d}' / 'data.bin'
            data.extend(self.slice(path, CHUNK, start, count))
            offset += count
            length -= count
        return bytes(data)

    def read(self, start, count):
        require(0 <= start <= BLOCKS - count and 0 < count <= 8192, 'Invalid block window')
        if self.image is not None:
            return self.slice(self.image, BLOCKS * PAGE, start * PAGE, count * PAGE)
        end, cursor, data = start + count, start, bytearray()
        for row in self.rows:
            first = row['lba'] - growth.FIRST
            last = first + row['sectors']
            if last <= cursor or first >= end:
                continue
            if cursor < first:
                data.extend(self.original(cursor * PAGE, (first - cursor) * PAGE))
                cursor = first
            raw = self.slice(self.plan / 'after.bin', self.length, row['offset'], row['sectors'] * PAGE)
            require(sha256(raw).hexdigest() == row['new'], 'Changed R315 target row')
            self.touched.add(first)
            data.extend(raw[(cursor - first) * PAGE:(min(end, last) - first) * PAGE])
            cursor = min(end, last)
        if cursor < end:
            data.extend(self.original(cursor * PAGE, (end - cursor) * PAGE))
        require(len(data) == count * PAGE, 'Incomplete target window')
        return bytes(data)

    def finish(self):
        for file, old in self.files.items():
            require(local(file) == old, 'Input changed during inspection')
        return dict(source='raw_clone' if self.image else 'R315_plan_and_R295_rollback',
                    bytes_read=self.total, delta_rows_checked=len(self.touched))


def fork(raw, pos):
    size, _, blocks = struct.unpack_from('>QII', raw, pos)
    ranges = []
    for i in range(8):
        start, count = struct.unpack_from('>II', raw, pos + 16 + i * 8)
        if not count:
            require(not start, 'Invalid empty extent')
            continue
        require(i == len(ranges) and 0 < start <= BLOCKS - 1 - count, 'Bad inline extent')
        ranges.append((start, count))
    require(sum(n for _, n in ranges) == blocks and size <= blocks * PAGE,
            'Incomplete or overflowing fork')
    return size, tuple(ranges)


def header(page):
    require(len(page) == 512 and page[:4] == b'HX\x00\x05' and u32(page, 4) & 0x2800 == 0x2000
            and u32(page, 12) == 25 and u32(page, 16) == 3881100154 and
            page[104:112].hex() == '145e162485db3cbd' and
            struct.unpack_from('>II', page, 40) == (PAGE, BLOCKS) and u32(page, 48) <= BLOCKS,
            'Unexpected 16 GiB HFSX header')
    forks = [fork(page, pos) for pos in range(112, 512, 80)]
    require(forks[0] == (524288, ((1, 24), (4755, 104))), 'Unexpected allocation file')
    return forks


def journal(info, data):
    require(u32(info, 0) == 1 and struct.unpack_from('>QQ', info, 36) == (26 * PAGE, 2048 * PAGE),
            'Unexpected internal journal')
    order = '<' if data[:4] == b'xLNJ' else '>'
    magic, endian, start, end, size, lists, checksum, sector = struct.unpack_from(order + 'IIQQQIII', data)
    total = 0
    for i, byte in enumerate(data[:44]):
        total = ((total << 8) ^ (total + (0 if 36 <= i < 40 else byte))) & 0xffffffff
    require((magic, endian, size, checksum) == (0x4a4e4c78, 0x12345678, 2048 * PAGE, total ^ 0xffffffff)
            and sector in (512, 1024, 2048, 4096) and sector <= lists <= 96 * 1024 and not lists % sector
            and sector <= start <= size and sector <= end <= size and not (start | end) % 512,
            'Invalid journal header or checksum')
    return (sector if start == size else start) != (sector if end == size else end)


def records(data):
    require(len(data) >= 4096 and data[8] == 1 and data[51] == 0xbc, 'Expected binary HFSX catalog')
    size, first, last, nodes = u16(data, 32), u32(data, 24), u32(data, 28), u32(data, 36)
    require(size in (4096, 8192, 16384, 32768) and size * nodes == len(data), 'Bad B-tree geometry')
    current, previous, count, visited = first, 0, 0, set()
    prior_key = None
    while current:
        require(current < nodes and current not in visited, 'Invalid leaf chain')
        visited.add(current)
        leaf = data[current * size:(current + 1) * size]
        n = u16(leaf, 10)
        require(leaf[8:10] == b'\xff\x01' and u32(leaf, 4) == previous and 0 < n < size // 10,
                'Invalid catalog leaf')
        for index in range(n):
            start = u16(leaf, size - 2 * (index + 1))
            end = u16(leaf, size - 2 * (index + 2))
            require(14 <= start < end <= size - 2 * (n + 1) and end - start >= 10, 'Bad leaf record')
            row = leaf[start:end]
            offset = 2 + u16(row, 0)
            require(offset == 8 + 2 * u16(row, 6) and offset <= min(518, len(row) - 2), 'Bad catalog name')
            key = u32(row, 2), row[8:offset]
            require(prior_key is None or prior_key < key, 'Duplicate or disordered catalog key')
            yield key, row[offset:]
            prior_key = key
            count += 1
        previous, current = current, u32(leaf, 0)
    require(previous == last and count == u32(data, 20) and count, 'Incomplete catalog')


def catalog(data):
    names = {name.encode('utf-16be'): index for index, name in enumerate(NAMES + HISTORY)}
    files, threads, slots = {}, {}, [None] * len(names)
    for key, row in records(data):
        kind = u16(row, 0)
        if kind in (3, 4):
            require(not key[1] and len(row) >= 10 and len(row) >= 10 + 2 * u16(row, 8),
                    'Invalid catalog thread')
            threads[key[0]] = (kind - 2, (u32(row, 4), row[10:10 + 2 * u16(row, 8)]))
            continue
        require(kind in (1, 2) and len(row) >= (88 if kind == 1 else 248), 'Invalid catalog record')
        fid = u32(row, 8)
        require(fid >= 2 and fid not in files and key[1], 'Duplicate or invalid catalog ID')
        files[fid] = (kind, key, row)
        if key[0] == 6732 and key[1] in names:
            slots[names[key[1]]] = fid

    def checked(fid, kind):
        require(fid in files and files[fid][0] == kind and threads.get(fid) == files[fid][:2],
                'Missing record or inconsistent catalog thread')
        row = files[fid][2]
        require(u32(row, 32) == u32(row, 36) == 501 and u16(row, 40) == 0 and u32(row, 44) == 1,
                'Unexpected owner, flags or link count')
        return row

    require(2 in files and files[2][0] == 1 and files[2][1][0] == 1
            and threads.get(2) == files[2][:2] and u16(files[2][2], 42) == 0o40755,
            'Unexpected catalog root')
    parent = 2
    for fid, name in CHAIN:
        row = checked(fid, 1)
        p, actual = files[fid][1]
        require(p == parent and (name is None or actual == name.encode('utf-16be')) and
                u16(row, 42) == (0o40711 if fid == 53 else 0o40755), 'Unexpected daemon directory')
        parent = fid
    require(tuple(slots[4:]) == tuple(item[0] for item in STORES[2:]),
            'Unexpected historical archive identity')
    for fid in slots:
        if fid is None:
            continue
        row = checked(fid, 2)
        require(u16(row, 42) == 0o100660 and not any(row[48:56]) and fork(row, 168) == (0, ()),
                'Unexpected file mode, type or resource fork')
    return slots[:4], files


def classify(slots):
    """Recognize the normal order and conservatively preserve every other state."""
    main, system = STORES[0][0], STORES[1][0]
    active, saved = tuple(slots[:2]), tuple(slots[2:])
    empty = (None, None)
    if saved == empty:
        return 'pinned_pair' if active == (main, system) else 'changed_or_missing'
    if saved == (main, None) and active == (None, system):
        return 'interrupted_after_main'
    if saved == (main, system) and not ({main, system} & set(active)):
        if active == empty:
            return 'both_archived'
        return 'partial_replacement' if None in active else 'replacements_present'
    return 'conflicting_names'


def inspect(read):
    result = dict(offline_preconditions_met=False, authorizes_write=False,
                  full_volume_verified=False, journal_replayed=False)
    primary = read(0, 1)[1024:1536]
    alternate = read(BLOCKS - 1, 1)[PAGE - 1024:PAGE - 512]
    metadata = header(primary)
    header(alternate)
    info, log = read(25, 1), read(26, 1)
    pending = journal(info, log)
    if pending or not u32(primary, 4) & 0x100:
        return dict(result, state='journal_replay_required' if pending else 'unclean_snapshot')

    def payload(spec):
        size, spans = spec
        require(0 < size <= 32 << 20 and sum(n for _, n in spans) <= 8192, 'Excessive fork length')
        data = b''.join(read(a, n) for a, n in spans)
        require(len(data) >= size, 'Short fork')
        return data[:size]

    bitmap = payload(metadata[0])
    used = []

    def reserve(spans):
        for start, n in spans:
            require(not any(a < start + n and start < b for a, b in used), 'Overlapping pinned ranges')
            require(all(bitmap[i // 8] & (0x80 >> (i % 8)) for i in range(start, start + n)),
                    'Unallocated metadata or store extent')
            used.append((start, start + n))

    reserve(((0, 1), (25, 2049), (BLOCKS - 1, 1)))
    for _, spans in metadata:
        reserve(spans)
    tree = payload(metadata[2])
    slots, files = catalog(tree)
    pinned, historical = [], []
    for index, (fid, size, spans, digest) in enumerate(STORES):
        if index < 2:
            if fid not in slots:
                continue
            require(fid in (slots[index], slots[index + 2]), 'Store IDs crossed')
        current = fork(files[fid][2], 88)
        require(current == (size, spans) and all(start + n <= BASE for start, n in spans),
                'Unexpected original file extents')
        reserve(spans)
        require(sha256(payload(current)).hexdigest() == digest, 'Changed original store contents')
        if index < 2:
            pinned.append(fid)
        else:
            historical.append(fid)
    state = classify(slots)
    exact = (sha256(primary).hexdigest(), sha256(alternate).hexdigest(),
             sha256(tree).hexdigest(), sha256(info + log + bitmap).hexdigest()) == (
                 PRIMARY, ALTERNATE, CATALOG, JOURNAL_MAP)
    if state == 'pinned_pair' and not exact:
        state = 'pinned_pair_changed_context'
    result.update(state=state, verified_original_ids=pinned, verified_historical_ids=historical,
                  exact_metadata_windows=exact,
                  offline_preconditions_met=state == 'pinned_pair')
    return result


def audit(**inputs):
    source = OfflineRanges(**inputs)
    result = inspect(source.read)
    result.update(source.finish())
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument('--image', type=Path, help='Closed 16 GiB HFSX .raw clone')
    source.add_argument('--plan', type=Path, help='Pinned R315 growth plan directory')
    cli.add_argument('--rollback', type=Path, help='R295 rollback directory for --plan')
    args = cli.parse_args()
    try:
        print(json.dumps(audit(**vars(args)), indent=2))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, struct.error) as error:
        cli.error(str(error))
