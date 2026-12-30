"""Plan a bounded offline snapshot of the 24A446 16 GiB HFSX replay targets.

The inputs are the six pages returned by nx769j_hfs_checkpoint.capture and
the fixed internal journal, optionally without its already captured page.
This module never attaches to hardware, mounts a volume or writes a file.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import stat
import struct
import subprocess
import sys

PAGE = 4096
FIRST = 119807744
BLOCKS = 4194304
OFFSETS = (0, 1, 25, 26, 4858, BLOCKS - 1)
SIZE = len(OFFSETS) * PAGE
JOURNAL = 2048 * PAGE
TAIL = JOURNAL - PAGE
JOURNAL_FIRST = 26
JOURNAL_END = JOURNAL_FIRST + JOURNAL // PAGE
CHECKSUMS, FIRST_HEADER = 1, 2


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inspect(checkpoint, checker):
    """Use the production checkJournal. Clean unmount is a separate property."""
    require(type(checkpoint) is bytes and len(checkpoint) == SIZE, 'checkpoint size')
    result = subprocess.run([str(Path(checker).resolve(strict=True))], input=checkpoint,
                            capture_output=True, timeout=10, check=False)
    require(result.returncode == 0, result.stderr.decode(errors='replace')[:180].strip())
    info = json.loads(result.stdout)
    require((info['blocks'], info['info'], info['first'], info['journal_pages']) ==
            (BLOCKS, 25, JOURNAL_FIRST, 2048), 'wrong HFSX geometry')
    header = checkpoint[3*PAGE:4*PAGE]
    order = '>' if header[:4] == b'JNLx' else '<'
    start, end, size, list_bytes, _, sector, sequence = struct.unpack_from(order+'QQQIIII', header, 8)
    require(size == JOURNAL and sector == info['sector'], 'journal geometry')
    # replay_journal wraps the sentinel before deciding whether to scan.
    start = sector if start == size else start
    end = sector if end == size else end
    require(info['dirty'] is (start != end), 'journal state')
    clean = not info['dirty'] and (info['attributes'] & 0x0900) == 0x0100
    return dict(info, checkpoint_sha256=sha256(checkpoint).hexdigest(), clean=clean,
                start=start, end=end, journal_sequence=sequence, list_bytes=list_bytes,
                order=order)


def checksum(data):
    value = 0
    for byte in data:
        value = ((value << 8) ^ (value + byte)) & 0xffffffff
    return value ^ 0xffffffff


def _scan(checkpoint, log, info):
    """Walk hfs_journal.c replay_journal from reference 2399474b.

    Keep the union of all destinations, including overwritten metadata.
    Reject malformed committed lists and ambiguous salvage/retry cases.
    No journal byte or metadata payload is included in the returned report.
    """
    sector, order, width = info['sector'], info['order'], info['list_bytes']
    capacity = JOURNAL - sector
    def advance(pos, length):
        return sector + (pos - sector + length) % capacity

    def fetch(pos, length):
        require(sector <= pos < JOURNAL and 0 < length <= capacity, 'journal read bounds')
        first = min(length, JOURNAL - pos)
        return log[pos:pos+first] + log[sector:sector+length-first]

    pos, end = info['start'], info['end']
    pending = (end - pos) % capacity
    consumed = lists = extras = transactions = entries = killed = unchecked = 0
    last = first_sequence = None
    targets = set()
    overlay = bytearray(checkpoint)
    stop = 'empty'
    while info['dirty']:
        # Scan even after the advertised end, but never traverse the ring twice.
        extra = consumed >= pending
        header = fetch(pos, width)
        maximum, count, used, saved, flags = struct.unpack_from(order+'HHiII', header)
        sequence, = struct.unpack_from(order+'I', header, 28)
        if checksum(header[:8] + bytes(4) + header[12:32]) != saved:
            require(extra, 'committed block list checksum')
            stop = 'past-end-checksum'
            break
        if last and sequence and sequence not in (last, (last + 1) & 0xffffffff):
            require(extra, 'committed transaction sequence')
            stop = 'past-end-sequence'
            break
        if extra and pos == end and not sequence:
            stop = 'past-end-zero-sequence'
            break
        require(0 < count <= maximum <= min(JOURNAL // sector, width // 16 - 1),
                'block list count')
        require(flags & ~(CHECKSUMS | FIRST_HEADER) == 0, 'unknown block list flags')
        require(width <= used <= capacity - consumed and used % 512 == 0, 'block list size or cycle')
        require(extra or consumed + used <= pending, 'list crosses advertised end')
        if first_sequence is None:
            first_sequence = sequence
        if flags & FIRST_HEADER:
            transactions += 1
        cursor = width
        for i in range(1, count):
            number, length, expected = struct.unpack_from(order+'qiI', header, 16 + 16*i)
            require(0 < length <= used - cursor and length % 512 == 0, 'block size')
            payload = fetch(advance(pos, cursor), length)
            cursor += length
            # Killed blocks occupy log space but never supply a destination.
            if number == -1:
                killed += 1
                continue
            start = number * sector
            limit = start + length
            require(0 <= start < limit <= BLOCKS * PAGE, 'target outside Data')
            require(limit <= JOURNAL_FIRST * PAGE or start >= JOURNAL_END * PAGE,
                    'target overlaps journal')
            if flags & CHECKSUMS and expected:
                require(checksum(payload) == expected, 'journal payload checksum')
            else:
                unchecked += 1
            entries += 1
            targets.update(range(start // PAGE, (limit + PAGE - 1) // PAGE))
            # The last logged bytes win. Recheck any projected volume headers,
            # JIB or reserved bitmap bits in a private six-page working copy.
            for page_index, page in enumerate(OFFSETS):
                a, b = max(start, page*PAGE), min(limit, (page+1)*PAGE)
                if a < b:
                    dst = page_index * PAGE + (a - page*PAGE)
                    overlay[dst:dst+b-a] = payload[a-start:b-start]
        require(cursor == used, 'block list payload length')
        last = sequence
        lists += 1
        extras += int(extra)
        consumed += used
        pos = advance(pos, used)
        require(consumed < capacity, 'unbounded journal traversal')
    stats = dict(effective_end=pos, scan_stop=stop, committed_bytes=pending,
                 scanned_bytes=consumed, lists=lists, extra_lists=extras,
                 transactions=transactions, entries=entries, killed=killed,
                 unchecked=unchecked, first_sequence=first_sequence, last_sequence=last)
    return stats, targets, bytes(overlay)


def analyze(checkpoint, journal, checker):
    """Return non-overlapping 4 KiB reads, excluding pages already captured."""
    info = inspect(checkpoint, checker)
    require(type(journal) is bytes and len(journal) in (TAIL, JOURNAL), 'journal length')
    header = checkpoint[3*PAGE:4*PAGE]
    if len(journal) == TAIL:
        journal = header + journal
    require(journal[:PAGE] == header, 'journal header differs from checkpoint')
    stats, targets, overlay = _scan(checkpoint, journal, info)
    projected = inspect(overlay, checker) if overlay != checkpoint else info
    reads = []
    missing = sorted(targets.difference(OFFSETS))
    for page in missing:
        if reads and reads[-1]['offset'] + reads[-1]['sectors'] == page:
            reads[-1]['sectors'] += 1
        else:
            reads.append(dict(offset=page, lba=FIRST + page, sectors=1))
    return dict(info, **stats, lun=0, page_bytes=PAGE, journal_sha256=sha256(journal).hexdigest(),
                target_pages=len(targets), covered_pages=sorted(targets.intersection(OFFSETS)),
                preimage_pages=len(missing), preimage_bytes=len(missing)*PAGE,
                projected_free=projected['free'], projected_write_count=projected['write_count'],
                reads=reads, writes=[], authorizes_write=False, replayed=False)


def _file(path, *lengths):
    entry = path.lstat()
    require(stat.S_ISREG(entry.st_mode) and entry.st_size in lengths, 'expected bounded regular file')
    with path.open('rb') as stream:
        return stream.read(entry.st_size + 1)


def render(plan):
    """Use the same bytes and line endings for the private plan on all hosts."""
    return (json.dumps(plan, indent=2, sort_keys=True) + '\n').encode('ascii')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path, required=True)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--checker', type=Path, required=True)
    args = parser.parse_args()
    sys.stdout.buffer.write(render(analyze(_file(args.checkpoint, SIZE),
                                            _file(args.journal, TAIL, JOURNAL), args.checker)))
