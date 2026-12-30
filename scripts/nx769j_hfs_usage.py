#!/usr/bin/env python3
"""Compare saved 24A446 physical HFSX checkpoints without opening a device.

Supply run directories in capture order. Optional catalog evidence is historical
and never contributes an extra interval to the totals. No HFSX file payloads are read.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import struct

if __package__:
    from . import nx769j_display_widget_archive as hfs
else:
    import nx769j_display_widget_archive as hfs

PAGE, BLOCKS, FIRST = 4096, 4194304, 119807744
RANGES = ((0, 2), (25, 2), (4858, 1), (BLOCKS - 1, 1))
STAMP = rb'^\[\s*\d+\.\d+\]: '
STAT = re.compile(STAMP + rb'NX769J HFSX statfs bsize=4096 blocks=4194304 free=(\d+) avail=(\d+)\r?$', re.M)
CLEANER = re.compile(STAMP + rb'NX769J exit pid=(\d+) name=dirs_cleaner status=(0x[0-9a-f]+) ', re.M)


def read(path, limit):
    info = path.lstat()
    hfs.require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, 'Invalid input ' + path.name)
    data = path.read_bytes()
    hfs.require(len(data) == info.st_size, 'Input changed during read')
    return data


def document(path):
    return json.loads(read(path, 1 << 20))


def metadata(run):
    sources = [p for p in (run / 'handset', run / 'preboot') if (p / 'metadata/reads.json').is_file()]
    hfs.require(len(sources) == 1, 'Expected one checkpoint under ' + run.name)
    base = sources[0]
    record = document(base / 'metadata/reads.json')
    hfs.require(record['lun'] == 0 and record['bytes'] == 6 * PAGE and record['writes'] == [] and
                len(record['reads']) == len(RANGES), 'Unexpected checkpoint layout')
    parts = []
    for (offset, count), row in zip(RANGES, record['reads']):
        part = read(base / 'metadata' / str(offset) / 'data.bin', count * PAGE)
        hfs.require(row['lba'] == FIRST + offset and row['sectors'] == count and
                    len(part) == count * PAGE and sha256(part).hexdigest() == row['sha256'],
                    'Mismatched checkpoint extent')
        parts.append(part)
    blob = b''.join(parts)
    hfs.require(sha256(blob).hexdigest() == record['sha256'], 'Mismatched checkpoint digest')
    if base.name == 'handset':
        receipt = document(base / 'volume.json')
        install = document(base / 'install-record.json')
        hfs.require(install['verified'] is True and install['physical16'] is True and
                    install['checkpoint'] == record['sha256'], 'Mismatched install checkpoint')
    elif (base / 'checkpoint.json').is_file():
        restart = document(base / 'checkpoint.json')
        hfs.require(restart['writes'] == [], 'Unexpected restart writes')
        receipt = restart['data']
    else:
        receipt = document(run / 'logs/checkpoint.json')
    return decode(blob, receipt)


def decode(blob, receipt):
    hfs.require(len(blob) == 6 * PAGE, 'Expected six sectors')
    vh = blob[1024:1536]
    forks = hfs.header(vh)
    hfs.header(blob[-1024:-512])  # identity and geometry only, counters may lag
    info, journal = blob[2*PAGE:3*PAGE], blob[3*PAGE:4*PAGE]
    hfs.require(hfs.u32(vh, 4) & 0x0900 == 0x0100 and not hfs.journal(info, journal),
                'Unclean volume or pending journal')
    order = '<' if journal[:4] == b'xLNJ' else '>'
    fields = dict(blocks=BLOCKS, free=hfs.u32(vh, 48), files=hfs.u32(vh, 32), folders=hfs.u32(vh, 36),
                  modified_hfs=hfs.u32(vh, 20), write_count=hfs.u32(vh, 68),
                  sector=struct.unpack_from(order + 'I', journal, 40)[0],
                  journal_sequence=struct.unpack_from(order + 'I', journal, 44)[0],
                  bytes=len(blob), sha256=sha256(blob).hexdigest())
    hfs.require(receipt.get('clean') is True and fields['sector'] == PAGE and
                all(receipt.get(k) == value for k, value in fields.items()), 'Checkpoint receipt mismatch')
    spans = sorted((start, start + count) for _, fork in forks for start, count in fork)
    hfs.require(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])) and
                all(end <= 25 or start >= 2074 for start, end in spans), 'Overlapping metadata')
    size, extents = forks[2]
    hfs.require(size and size == sum(count for _, count in extents) * PAGE, 'Incomplete catalog extents')
    fields.update(next_catalog_id=hfs.u32(vh, 64), metadata_sha256=sha256(vh[112:]).hexdigest(),
                  metadata_blocks=sum(end - start for start, end in spans),
                  catalog_bytes=size, catalog_lun0=[(FIRST + offset, count) for offset, count in extents])
    # Only the first and last bitmap pages were sampled. They cover 1/64
    # of the volume and their net change is already in the free-block delta.
    bitmap = blob[PAGE:2*PAGE] + blob[4*PAGE:5*PAGE]
    return fields, int.from_bytes(bitmap, 'big')


def console(raw, expected):
    statfs = STAT.findall(raw)
    hfs.require(len(statfs) == 1 and tuple(map(int, statfs[0])) == (expected, expected),
                'Missing, repeated or conflicting HFSX mount')
    return dict(cdc_sha256=sha256(raw).hexdigest(),
                cleaner_exits=[dict(pid=int(pid), status=int(status, 16)) for pid, status in CLEANER.findall(raw)],
                low_space_rows=len(re.findall(STAMP + rb'hfs: set (?:VeryLow|NearLow|Low)Disk:', raw, re.M)))


def compare(samples, historical=None):
    seen, intervals = set(), []
    previous = None
    for current, bits in samples:
        hfs.require(current['sha256'] not in seen, 'Duplicate checkpoint')
        seen.add(current['sha256'])
        if previous is not None:
            old, before = previous
            hfs.require(current['write_count'] > old['write_count'] and
                        current['journal_sequence'] > old['journal_sequence'], 'Unproven checkpoint order')
            net = old['free'] - current['free']
            new = (bits & ~before).bit_count()
            cleared = before & ~bits
            released = cleared.bit_count()
            row = dict(start=old['run'], end=current['run'], net_blocks=net, net_mib=net / 256,
                       files=current['files'] - old['files'], folders=current['folders'] - old['folders'],
                       metadata_unchanged=old['metadata_sha256'] == current['metadata_sha256'],
                       sampled_set=new, sampled_cleared=released, outside_sample_net=net - new + released)
            if historical is not None:
                labels = Counter()
                while cleared:
                    index = 16 * PAGE - cleared.bit_length()
                    block = index if index < 8 * PAGE else BLOCKS + index - 16 * PAGE
                    labels[historical.get(block, 'unclassified')] += 1
                    cleared ^= 1 << (cleared.bit_length() - 1)
                row['cleared_overlap_with_older_inline_extents_only'] = dict(labels)
            intervals.append(row)
        previous = current, bits
    hfs.require(len(samples) >= 2, 'Need two distinct checkpoints')
    total = sum(row['net_blocks'] for row in intervals)
    return dict(checkpoints=[item for item, _ in samples], intervals=intervals,
                net_blocks=total, net_mib=total / 256,
                coverage='Endpoint differences only. Historical overlap does not establish current ownership.')


def reference(run, prior_tmp=None):
    """Inspect the earlier catalog without exporting individual file or directory names."""
    sample, _ = metadata(run)
    saved = document(run / 'logs/rebuilt.json')
    hfs.require(saved['writes'] == [] and sample['catalog_bytes'] <= 64 << 20, 'Unexpected catalog receipt')
    parts = []
    for i, (lba, count) in enumerate(sample['catalog_lun0'], 1):
        label = 'catalog' + str(i)
        record = saved['reads'][label]
        part = read(run / 'preboot' / label / 'data.bin', count * PAGE)
        hfs.require((record['lun'], record['lba'], record['blocks']) == (0, lba, count) and
                    len(part) == count * PAGE and sha256(part).hexdigest() == record['sha256'],
                    'Unexpected catalog extent')
        parts.append(part)
    tree = b''.join(parts)
    summary, owners = classify(hfs.records(tree), sample['files'], sample['folders'])
    summary['cache_index_replay'] = cache_probe(tree, prior_tmp)
    summary.update(run=run.name, catalog_sha256=sha256(tree).hexdigest(), checkpoint=sample['sha256'],
                   write_count=sample['write_count'], journal_sequence=sample['journal_sequence'])
    return summary, owners


def cache_probe(tree, prior_tmp=None):
    """Model selective lookups on an already saved catalog. Never persist raw nodes or names."""
    u16, u32, check = hfs.u16, hfs.u32, hfs.require
    check(len(tree) >= PAGE and tree[8] == 1 and tree[51] == 0xbc, 'Expected binary HFSX catalog')
    size, count, depth, root = u16(tree, 32), u32(tree, 36), u16(tree, 14), u32(tree, 16)
    check(size in (4096, 8192, 16384, 32768) and size * count == len(tree) and 1 <= depth <= 8,
          'Bad catalog header')
    visited = {0}

    def node(index, level):
        check(0 < index < count, 'Invalid catalog node')
        visited.add(index)
        check(len(visited) <= 128, 'Catalog lookup exceeded node budget')
        block = tree[index * size:(index + 1) * size]
        n = u16(block, 10)
        check(block[8] == (255 if level == 1 else 0) and block[9] == level and 0 < n < size // 10,
              'Malformed catalog node')
        keys, rows = [], []
        for i in range(n):
            start, end = u16(block, size - 2*i - 2), u16(block, size - 2*i - 4)
            check(14 <= start < end <= size - 2*(n + 1) and end - start >= 10, 'Bad record limits')
            row = block[start:end]
            pos = u16(row, 0) + 2
            check(pos == 8 + 2*u16(row, 6) and pos <= min(518, len(row) - 2), 'Bad catalog key')
            check(level == 1 or len(row) == pos + 4, 'Bad catalog child')
            key = (u32(row, 2), row[8:pos])
            check(not keys or key > keys[-1], 'Unordered catalog node')
            keys.append(key)
            rows.append(row[pos:])
        return keys, rows

    def leaf(key):
        index = root
        for level in range(depth, 1, -1):
            keys, rows = node(index, level)
            choice = bisect_right(keys, key) - 1
            check(choice >= 0, 'Missing catalog branch')
            index = u32(rows[choice], 0)
        return index

    def lookup(parent, name=b''):
        key = (parent, name)
        keys, rows = node(leaf(key), 1)
        choice = bisect_right(keys, key) - 1
        check(choice >= 0 and keys[choice] == key, 'Missing catalog record')
        return rows[choice]

    def directory(parent, name):
        row = lookup(parent, name)
        check(len(row) >= 88 and u16(row, 0) == 1, 'Unexpected directory type')
        fid = u32(row, 8)
        thread = lookup(fid)
        check(len(thread) >= 10 and u16(thread, 0) == 3 and u32(thread, 4) == parent and
              len(name) == 2*u16(thread, 8) and thread[10:10+len(name)] == name, 'Directory thread mismatch')
        return fid

    def key(name):
        return name.encode('utf-16-be')

    extents, identities = [], set()

    def cache(tmp):
        start = directory(directory(tmp, key('com.apple.audiomxd')), key('Cache'))
        pending = [start]
        records = []
        while pending:
            parent = pending.pop()
            check(parent not in identities and len(identities) < 512, 'Unexpected cache tree')
            identities.add(parent)
            thread = lookup(parent)
            row = lookup(u32(thread, 4), thread[10:10+2*u16(thread, 8)])
            check(len(row) >= 88 and u16(row, 0) == 1 and u32(row, 8) == parent, 'Bad cache parent')
            # The thread is the first key for this parent. The valence
            # bounds how many child keys belong to this directory.
            n = u32(row, 4)
            check(n <= 256, 'Unexpected directory size')
            index, last, leaves = leaf((parent, b'')), b'', set()
            while True:
                check(index not in leaves, 'Catalog leaf cycle')
                leaves.add(index)
                keys, rows = node(index, 1)
                pos = bisect_right(keys, (parent, b'')) if len(leaves) == 1 else 0
                for (owner, name), child in zip(keys[pos:], rows[pos:]):
                    if owner > parent:
                        break
                    check(n and len(child) >= 12 and owner == parent and name > last, 'Bad cache valence')
                    last = name
                    kind, fid = u16(child, 0), u32(child, 8)
                    if kind == 1:
                        check(directory(parent, name) == fid, 'Moved cache directory')
                        pending.append(fid)
                    else:
                        check(kind == 2 and len(child) >= 248 and fid not in identities and
                              stat.S_ISREG(u16(child, 42)) and u32(child, 44) == 1 and
                              not u16(child, 2) & 0x20, 'Unexpected cache file or alias')
                        identities.add(fid)
                        proof = lookup(fid)
                        check(u16(proof, 0) == 4 and u32(proof, 4) == parent and
                              len(name) == 2*u16(proof, 8) and proof[10:10+len(name)] == name,
                              'File thread mismatch')
                        forks = [hfs.fork(child, off) for off in (88, 168)]
                        for _, spans in forks:
                            extents.extend((s, s + length) for s, length in spans)
                        records.append((fid, parent, forks))
                    n -= 1
                nxt = u32(tree, index * size)
                if keys[-1][0] > parent or not nxt:
                    check(not n, 'Incomplete cache directory')
                    break
                check(0 < nxt < count and u32(tree, nxt * size + 4) == index, 'Bad leaf link')
                index = nxt
        payload = json.dumps(sorted(records), separators=(',', ':')).encode()
        return dict(tmp_cnid=tmp, files=len(records), allocation_sha256=sha256(payload).hexdigest(),
                    blocks=sum(n for _, _, forks in records for _, spans in forks for _, n in spans))

    active = directory(directory(2, key('mobile')), key('tmp'))
    result = dict(active=cache(active), active_nodes=len(visited))
    if prior_tmp is not None:
        parent = directory(2, key('dirs_cleaner'))
        thread = lookup(prior_tmp)
        check(len(thread) >= 10 and u16(thread, 0) == 3 and u32(thread, 4) == parent and
              directory(parent, thread[10:10+2*u16(thread, 8)]) == prior_tmp, 'Previous tmp is not rotated')
        result['rotated'] = cache(prior_tmp)
    extents.sort()
    check(all(a[1] <= b[0] for a, b in zip(extents, extents[1:])), 'Overlapping cache forks')
    return dict(result, node_bytes=size, distinct_nodes=len(visited), catalog_bytes_touched=size * len(visited))


def classify(records, files, folders):
    nodes, threads = {}, {}
    for (parent, name), row in records:
        kind = hfs.u16(row, 0)
        if kind in (3, 4):
            hfs.require(not name and len(row) >= 10 and len(row) >= 10 + 2 * hfs.u16(row, 8) and parent not in threads,
                        'Malformed catalog thread')
            threads[parent] = (kind - 2, hfs.u32(row, 4), row[10:10 + 2 * hfs.u16(row, 8)])
            continue
        hfs.require(kind in (1, 2) and name and len(row) >= (88 if kind == 1 else 248), 'Malformed catalog node')
        fid = hfs.u32(row, 8)
        hfs.require(fid >= 2 and fid not in nodes, 'Duplicate catalog ID')
        nodes[fid] = (kind, parent, name, row)
    hfs.require(len(nodes) == files + folders + 1 and sum(v[0] == 2 for v in nodes.values()) == files and
                nodes.keys() == threads.keys() and 2 in nodes and nodes[2][:2] == (1, 1),
                'Catalog counts or root do not match the volume')
    owners, sets = {}, {}
    flags = Counter()
    for fid, (kind, parent, name, row) in nodes.items():
        hfs.require(threads[fid] == (kind, parent, name), 'Incorrect catalog parent or thread')
        chain, visited = [], set()
        while fid != 2:
            hfs.require(fid not in visited and len(visited) < 256, 'Catalog parent cycle')
            visited.add(fid)
            _, fid, item, _ = nodes[fid]
            chain.append(item.decode('utf-16-be', errors='surrogatepass'))
            hfs.require(fid in nodes and nodes[fid][0] == 1, 'Invalid parent directory')
        path = chain[::-1]
        orphan = path[:1] == ['dirs_cleaner']
        active = path[:2] == ['mobile', 'tmp']
        if orphan or active:
            group = 'rotated' if orphan else 'active'
            flags[group + '_nodes'] += 1
            flags[group + '_bsd_flags'] += int(bool(hfs.u16(row, 40)))
            flags[group + '_locked_files'] += int(kind == 2 and bool(hfs.u16(row, 2) & 1))
        cache = (orphan or active) and path[2:4] == ['com.apple.audiomxd', 'Cache']
        if cache:
            group = sets.setdefault(tuple(path[:2]), Counter())
            group['files'] += int(kind == 2)
            if kind == 2:
                group['ir'] += int(path[-1].endswith('.ir'))
        if kind != 2:
            continue
        label = 'other'
        if cache:
            label = 'audio_cache'
        elif path[:3] == ['db', 'diagnostics', 'Persist'] and path[-1].endswith('.tracev3'):
            label = 'diagnostics_trace'
        elif path[:1] == ['MobileAsset'] and 'history' in path and path[-1].endswith('.txt'):
            label = 'asset_history'
        for fork in (88, 168):
            # Only identify inline extents, never guess overflow ownership.
            for offset in range(fork + 16, fork + 80, 8):
                start, count = struct.unpack_from('>II', row, offset)
                hfs.require((not count and not start) or (count and 0 < start <= BLOCKS - 1 - count),
                            'Invalid inline extent')
                for lo, hi in ((0, PAGE * 8), (BLOCKS - PAGE * 8, BLOCKS)):
                    for block in range(max(start, lo), min(start + count, hi)):
                        hfs.require(block not in owners, 'Overlapping historical inline extents')
                        owners[block] = label
    flags['rotated_cache_dirs'] = sum(p[0] == 'dirs_cleaner' for p in sets)
    flags['rotated_empty_caches'] = sum(p[0] == 'dirs_cleaner' and not v['files'] for p, v in sets.items())
    flags['audio_ir_files'] = sum(v['ir'] for v in sets.values())
    return dict(flags), owners


def analyze(runs, older=None, *, checkpoint_only=False, prior_tmp=None):
    hfs.require(len(runs) >= 2, 'Need two distinct checkpoints')
    hfs.require(older or prior_tmp is None, 'A previous tmp ID requires the saved catalog')
    history, owners = reference(older, prior_tmp) if older else (None, None)
    samples = []
    for i, run in enumerate(runs):
        sample, bits = metadata(run)
        sample.update(run=run.name, mount_checked=not (checkpoint_only and i == len(runs) - 1))
        if sample['mount_checked']:
            sample.update(console(read(run / 'handset-cdc/cdc.raw', 256 << 20), sample['free']))
        samples.append((sample, bits))
    if history:
        first = samples[0][0]
        hfs.require(history['write_count'] < first['write_count'] and
                    history['journal_sequence'] < first['journal_sequence'], 'Catalog must predate both endpoints')
    return dict(compare(samples, owners), older_catalog=history)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs='+')
    parser.add_argument('--older-catalog', type=Path, help='earlier restart with saved catalog extents')
    parser.add_argument('--prior-tmp', type=int, help='earlier tmp CNID to locate under dirs_cleaner in that catalog')
    parser.add_argument('--checkpoint-only-last', action='store_true', help='only compare saved metadata for the last run')
    args = parser.parse_args()
    print(json.dumps(analyze(args.runs, args.older_catalog, checkpoint_only=args.checkpoint_only_last,
                             prior_tmp=args.prior_tmp), indent=2))
