#!/usr/bin/env python3
"""Verify the historical NX769J SHNGDATA v1 volume using local files only.

Use --evidence DIR to replay a compact backup, or --boot-dir DIR --survey DIR
to extract the historical seed from both 96 MiB boot carriers. The optional
--rollback FILE checks the preserved ranges in an upper-half snapshot.
The default only prints a receipt. Host exports require a new --out directory.
"""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
from uuid import UUID
import zlib

import nx769j_hfs_survey as survey
from nx769j_owner_snapshot import require
from nx769j_data_provision import fletcher64

PAGE = survey.PAGE
COUNT = survey.OVERLAY_PAGES
SIZE = COUNT * PAGE
CHUNK = survey.CHUNK * PAGE
FIRST = survey.hfs.FIRST
METADATA = survey.OVERLAY_FIRST
BLOCKS = 1 + survey.BITMAP_BLOCKS
DATA = METADATA + BLOCKS
MARKED = 52
SEED_PAGES = 356
PACKED_SIZE = 1458320
DBRS = ('legacy64.dbr', 'legacy64-epoch.dbr')
ZERO = bytes(1 << 20)
EMPTY = bytes(PAGE)
CARRIERS = {
    'boot-legacy64.img': 'dfcf8f0bd0ec07617abd908e10009544004e86b35b9b348a60024ff1b4ead924',
    'boot-legacy64-epoch.img': 'f0d44f8f6ae8bd602585df6d0aba629249f0252d0da6e416ed0377d88b85e4dd',
}
PACKED = '09ec91c102655901cf43e05b191de6bf63cd7d0ffe340ae52dbae2bd6e2605dd'
SEED = survey.OVERLAY_SEED
RAW = '555c7b598c24ee8e5f7536c51d3b874bfdc7bf7b37ddaa02a157040b46c06341'
OVERLAY = '5f4e7b4a5b9d87fa77ede1ffe4c57b9c28cc077c3041d9c2683b831b3bfddbe4'
MERGED = 'f2a6bb04abf3b65d21464ba138acb251efe30dc5c38652a07d3724a789f4d9e0'
GUARD = '49bc20df15e412a64472421e13fe86ff1c5165e18b2afccf160d4dc19fe68a14'
TAIL = 'fc077290a5319e41ad03c27549b5f5508fa4fd2fff4edb8e975635cf093baf20'
COMPACT = '79e1d7e611ec1a4ffce09e7932b85e9db0f02be56508bcbf85f418fb75988c5f'
CONTAINER = UUID('1b106b31-2487-44be-93d8-084aba90671f')
VOLUME = UUID('69971f45-b35f-4712-9051-376f36b9ddbc')
MEMBER = 'EFI/UniXNU/Payloads/scratch-data.img'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def local(path, *, directory=False):
    """Refuse devices, remote names and linked ancestors, including Windows junctions."""
    path = Path(path)
    require('..' not in path.parts and not str(path).startswith(('\\\\', '//')), 'non-local path')
    path = path.absolute()
    require(not str(path).startswith(('\\\\', '//')) and
            (os.name != 'posix' or path.parts[1:2] not in (('dev',), ('proc',), ('sys',))),
            'non-local path')
    for p in (*reversed(path.parents), path):
        info = p.lstat()
        require(not stat.S_ISLNK(info.st_mode) and
                not (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                'linked path')
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode),
            'unexpected file type')
    return path


def regular(path, size=None):
    p = local(path)
    require(size is None or p.stat().st_size == size, 'source size mismatch')
    return p


def fresh_output(path, inputs):
    parent = local(path.parent, directory=True)
    name = path.name
    require(name not in ('', '.', '..') and ':' not in name and '\\' not in name and
            name == name.rstrip(' .'), 'unsafe output name')
    dest = parent / name
    require(not os.path.lexists(dest), 'output must be new')
    for source in inputs:
        if source is not None:
            require(not dest.is_relative_to(local(source, directory=True)),
                    'output would change an input directory')
    return dest


def read_exact(f, n):
    b = f.read(n)
    require(len(b) == n, 'short read')
    return b


class ReadOnly(io.BytesIO):
    def writable(self):
        return False

    def write(self, data):
        raise OSError('read-only FAT')


def extract(path, expected):
    from pyfatfs.PyFat import PyFat
    image = regular(path, 96 << 20).read_bytes()
    require(sha(image) == expected, 'unexpected boot image')
    require(image[:8] == b'ANDROID!' and struct.unpack_from('<I', image, 40)[0] == 4,
            'Android format')
    size, = struct.unpack_from('<I', image, 8)
    require(0 < size <= len(image) - PAGE, 'gzip extent')
    stream = zlib.decompressobj(31)
    cap = 0x2b21000 + (64 << 20)
    raw = stream.decompress(memoryview(image)[PAGE:PAGE + size], cap + 1)
    require(stream.eof and stream.unused_data and len(raw) == cap, 'gzip or FAT extent')
    payload = raw[0x2b21000:]
    fat = PyFat()
    fat.set_fp(ReadOnly(payload))
    try:
        require(fat.is_read_only, 'FAT opened writable')
        entry = fat.root_dir.get_entry(MEMBER)
        require(entry.filesize == PACKED_SIZE, 'unexpected seed size')
        chain = list(fat.get_cluster_chain(entry.get_cluster()))
        require(chain == list(range(28032, 28745)), 'unexpected seed cluster chain')
        packed = b''.join(fat.read_cluster_contents(k) for k in chain)[:entry.filesize]
        require(sha(packed) == PACKED, 'seed digest mismatch')
        return packed, dict(path=str(path), boot_sha256=expected, fat_sha256=sha(payload),
                            member=MEMBER, bytes=len(packed), packed_sha256=sha(packed))
    finally:
        fat.close()


def decode(packed):
    require(len(packed) == PACKED_SIZE, 'DBR byte count')
    head = struct.unpack_from('<8sIIQQ', packed)
    require(head == (b'DBRDISK1', 1, PAGE, SIZE, 7), 'DBR header')
    pages = {}
    end, cursor = 0, 32 + 16 * head[4]
    identity = hashlib.sha256(b'SHNGSEED2' + struct.pack('<Q', SIZE))
    for i in range(head[4]):
        off, n = struct.unpack_from('<QQ', packed, 32 + 16 * i)
        require(off >= end and (off | n) % PAGE == 0 and
                0 < n <= SIZE - off and n <= len(packed) - cursor, 'DBR extent')
        for j in range(0, n, PAGE):
            idx = (off + j) // PAGE
            p = packed[cursor + j:cursor + j + PAGE]
            if p != EMPTY:
                pages[idx] = p
                identity.update(struct.pack('<Q', idx))
                identity.update(p)
        end, cursor = off + n, cursor + n
    require(cursor == len(packed) and len(pages) == SEED_PAGES, 'DBR extent total')
    require(identity.hexdigest() == SEED and sha(packed) == PACKED, 'SHNGSEED2 identity')
    return pages


def runs(pages, size):
    """Yield ordered (offset, nonzero block) pairs and an EOF sentinel."""
    require(0 < size <= SIZE and not size % PAGE, 'logical size')
    for i, data in sorted(pages.items()):
        require(type(i) is int and 0 <= i < size // PAGE and len(data) == PAGE, 'page geometry')
        if data != EMPTY:
            yield i * PAGE, data
    yield size, b''


def emit(pages, size=None, stream=None, sparse=False, prefix=b''):
    """Hash every logical byte. Only explicit exports have an output stream."""
    if size is None:
        size = SIZE
    require(not prefix or stream is None, 'prefixed hash cannot be exported')
    digest = hashlib.sha256(prefix)
    end = 0
    for off, data in runs(pages, size):
        if stream is not None and sparse:
            stream.seek(off)
        while end < off:
            take = min(off - end, len(ZERO))
            zeros = memoryview(ZERO)[:take]
            digest.update(zeros)
            if stream is not None and not sparse:
                require(stream.write(zeros) == take, 'short zero write')
            end += take
        if data:
            digest.update(data)
            if stream is not None:
                require(stream.write(data) == len(data), 'short data write')
            end += len(data)
    if stream is not None and sparse:
        stream.truncate(size)
    require(end == size, 'logical length')
    return digest.hexdigest()


def indices(metadata):
    require(len(metadata) == BLOCKS * PAGE, 'overlay metadata length')
    header, bitmap = metadata[:PAGE], metadata[PAGE:]
    fields = struct.unpack_from('<8sIIQ32sII', header)
    require(fields[:4] == (b'SHNGDATA', 1, 64, COUNT) and fields[4].hex() == SEED,
            'overlay seed or geometry')
    require(fields[5] == 1 and fields[6] == zlib.crc32(header[:60]) and
            not any(header[64:]), 'overlay generation, CRC or padding')
    bits = int.from_bytes(bitmap, 'little')
    require(bits.bit_count() == MARKED and bits.bit_length() <= COUNT and bits & 1,
            'unexpected historical bitmap')
    marked = []
    while bits:
        low = bits & -bits
        marked.append(low.bit_length() - 1)
        bits ^= low
    return marked


def unpack_overlay(compact):
    """The small recovery bundle is metadata followed by pages in bitmap order."""
    metadata = compact[:BLOCKS * PAGE]
    marked = indices(metadata)
    require(len(compact) == len(metadata) + len(marked) * PAGE, 'overlay compact size')
    require(sha(compact) == COMPACT, 'compact overlay digest')
    pages = {idx: compact[off:off + PAGE] for idx, off in zip(
        marked, range(len(metadata), len(compact), PAGE), strict=True)}
    # R257 has no nonzero unmarked pages. Authenticate its complete raw region.
    require(emit(pages, prefix=metadata) == OVERLAY, 'full overlay digest')
    return pages


def apfs_checksum(page):
    return len(page) == PAGE and fletcher64(page[8:]) == int.from_bytes(page[:8], 'little')


def inspect_seed(pages):
    page = pages.get(0, b'')
    require(apfs_checksum(page) and page[32:36] == b'NXSB' and
            struct.unpack_from('<IQ', page, 36) == (PAGE, COUNT) and
            UUID(bytes=page[72:88]) == CONTAINER, 'bad NXSB')
    xid, = struct.unpack_from('<Q', page, 16)
    volumes = [i for i, p in pages.items() if p[32:36] == b'APSB' and
               struct.unpack_from('<Q', p, 16)[0] == xid and UUID(bytes=p[240:256]) == VOLUME
               and apfs_checksum(p)]
    require(len(volumes) == 1, 'expected one matching APSB')
    return dict(container=str(CONTAINER), volume=str(VOLUME), xid=xid, apsb_page=volumes[0],
                nonzero_pages=sum(p != EMPTY for p in pages.values()))


def read_survey(root, rollback=None):
    """Read all guard and tail sectors from the two original survey copies.

    Compare the same regions with the 16..32 GiB rollback, if supplied.
    A new input survey is accepted only for identical preserved ranges.
    """
    mf = regular(root / 'survey.json')
    require(mf.stat().st_size <= 4 << 20, 'survey receipt too large')
    record = mf.read_bytes()
    doc = json.loads(record)
    require(doc['lun'] == 0 and doc['sector_bytes'] == PAGE and doc['gpt'] == survey.GPT and
            doc['manifest'] == survey.hfs.MANIFEST and doc['owner'] == survey.OWNER and
            doc['writes'] == [] and doc['reuse_authorized'] is False, 'unexpected survey identity')
    rows, again, backup = doc['passes']
    plan = [6, 7, *range(16, 32)]
    require(rows == again and [r['index'] for r in rows] == plan and
            [r['index'] for r in backup] == [*range(6), *range(8, 16)], 'survey coverage')
    guard, tail = hashlib.sha256(), hashlib.sha256()
    header_pos = (METADATA - FIRST) * PAGE
    data_pos = (DATA - FIRST) * PAGE
    end_pos = data_pos + SIZE
    metadata = bytearray()
    payload = bytearray()
    overlay_hash = hashlib.sha256()
    marked = []
    require(header_pos == 22 * CHUNK - BLOCKS * PAGE and BLOCKS * PAGE <= len(ZERO) and
            end_pos == 30 * CHUNK and CHUNK % len(ZERO) == 0 and len(ZERO) % PAGE == 0,
            'unexpected overlay position')
    with ExitStack() as stack:
        rb = stack.enter_context(regular(rollback, 32 * CHUNK).open('rb')) if rollback else None
        for row in rows:
            i = row['index']
            require(row['lba'] == FIRST + i * (CHUNK // PAGE) and row['sectors'] == CHUNK // PAGE,
                    'survey LBA')
            src = [regular(root / f'{part}-{i:02d}' / 'data.bin', CHUNK) for part in ('scan', 'verify')]
            require(not src[0].samefile(src[1]), 'aliased survey captures')
            h = hashlib.sha256()
            with src[0].open('rb') as left, src[1].open('rb') as right:
                if rb:
                    rb.seek(i * CHUNK)
                for unit in range(0, CHUNK, len(ZERO)):
                    raw = read_exact(left, len(ZERO))
                    require(raw == read_exact(right, len(ZERO)), 'scan and verify differ')
                    if rb:
                        require(raw == read_exact(rb, len(ZERO)), 'rollback differs')
                    h.update(raw)
                    pos = i * CHUNK + unit
                    if i in (6, 7):
                        require(raw == ZERO, 'nonzero guard')
                        guard.update(raw)
                        continue
                    tail.update(raw)
                    first, last = max(pos, header_pos), min(pos + len(raw), end_pos)
                    if first >= last:
                        continue
                    span = raw[first - pos:last - pos]
                    overlay_hash.update(span)
                    if first == header_pos:
                        require(len(span) == BLOCKS * PAGE, 'metadata boundary')
                        metadata.extend(span)
                        marked = indices(metadata)
                        continue
                    start = (first - data_pos) // PAGE
                    for idx in marked:
                        if start <= idx < start + len(span) // PAGE:
                            off = (idx - start) * PAGE
                            payload.extend(span[off:off + PAGE])
            require(h.hexdigest() == row['sha256'], 'survey chunk digest')
    require(guard.hexdigest() == GUARD and tail.hexdigest() == TAIL, 'reserved range digest')
    require(overlay_hash.hexdigest() == OVERLAY, 'overlay readback digest')
    require(mf.read_bytes() == record, 'survey receipt changed')
    return bytes(metadata + payload), dict(
        directory=str(root), survey_sha256=sha(record), backup=str(rollback) if rollback else None,
        copies=3 if rollback else 2, bytes_per_copy=len(plan) * CHUNK,
        tail_sha256=TAIL, guard_sha256=GUARD, raw_overlay_sha256=OVERLAY)


def export(pages, path, kind, expected, size):
    """Create a regular file exclusively and verify the complete logical stream."""
    require(kind in ('gzip', 'sparse'), 'bad export')
    # A normal Windows file can allocate the entire logical disk on truncate.
    require(kind != 'sparse' or os.name == 'posix', 'sparse requires POSIX')
    with path.open('xb') as target:
        if kind == 'gzip':
            with gzip.GzipFile(filename='', mode='wb', fileobj=target, mtime=0) as packed:
                got = emit(pages, size, packed)
        else:
            got = emit(pages, size, target, True)
    require(got == expected, 'export digest')
    reopen = gzip.open if kind == 'gzip' else open
    with reopen(path, 'rb') as src:
        h = hashlib.sha256()
        for offset in range(0, size, len(ZERO)):
            n = min(len(ZERO), size - offset)
            h.update(read_exact(src, n))
        require(not src.read(1) and h.hexdigest() == expected, 'export readback')
    return dict(name=path.name, bytes=path.stat().st_size, readback_sha256=expected)


def save(dest, packed, compact, merged, result, kind):
    """Publish a receipt only after bytewise readback of every requested output."""
    dest.mkdir(mode=0o700)
    local(dest, directory=True)
    for name, data in zip((*DBRS, 'overlay.bin'), [*packed, compact], strict=True):
        path = dest / name
        with path.open('xb') as f:
            require(f.write(data) == len(data), 'short evidence write')
        require(regular(path, len(data)).read_bytes() == data, 'evidence readback')
    if kind:
        name = 'merged.raw.gz' if kind == 'gzip' else 'merged.raw'
        result['export'] = export(merged, dest / name, kind, MERGED, SIZE)
    with (dest / 'receipt.json').open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
        f.write('\n')


def recover(*, evidence=None, boot_dir=None, survey_dir=None, rollback=None, out=None, kind=None):
    require(bool(evidence) != bool(boot_dir), 'choose exactly one input source')
    require(not boot_dir or survey_dir, 'the two boot carriers require a matching survey')
    require(not rollback or survey_dir, '--rollback requires --survey')
    require(kind in (None, 'gzip', 'sparse') and (not kind or out), '--export requires --out')
    require(kind != 'sparse' or os.name == 'posix', 'sparse requires POSIX')
    dest = fresh_output(out, (evidence, boot_dir, survey_dir)) if out else None

    compact = None
    carriers = []
    surveys = []
    if evidence:
        paths = [regular(evidence / name, PACKED_SIZE) for name in DBRS]
        require(not paths[0].samefile(paths[1]), 'aliased seed evidence')
        packed = [p.read_bytes() for p in paths]
        compact = regular(evidence / 'overlay.bin', (BLOCKS + MARKED) * PAGE).read_bytes()
    else:
        paths = [regular(boot_dir / name, 96 << 20) for name in CARRIERS]
        require(not paths[0].samefile(paths[1]), 'aliased boot carriers')
        pairs = [extract(p, CARRIERS[p.name]) for p in paths]
        packed = [data for data, _ in pairs]
        carriers = [receipt for _, receipt in pairs]

    require(packed[0] == packed[1], 'two extracted DBRs differ')
    original = decode(packed[0])
    require(emit(original) == RAW, 'expanded seed digest')
    if survey_dir:
        fresh, receipt = read_survey(survey_dir, rollback)
        require(compact is None or compact == fresh, 'compact overlay differs from survey')
        compact = fresh
        surveys.append(receipt)
    changes = unpack_overlay(compact)
    merged = original | changes
    require(emit(merged) == MERGED, 'merged logical digest')
    result = dict(profile='historical-20F66', device_access=False, device_writes=[],
                  reuse_authorized=False, standalone_fsck=False, logical_bytes=SIZE,
                  carriers=carriers, compact_input=str(evidence) if evidence else None,
                  survey_receipts=surveys, packed_seed_sha256=PACKED, seed_identity=SEED,
                  raw_seed_sha256=RAW, overlay_bytes=len(compact), compact_overlay_sha256=sha(compact),
                  first_lba=METADATA, last_lba=DATA + COUNT - 1, present_pages=len(changes),
                  seed_backed_pages=COUNT - len(changes),
                  changed_pages=sum(x != original.get(i, EMPTY) for i, x in changes.items()),
                  original=inspect_seed(original), merged=inspect_seed(merged),
                  merged_sha256=MERGED, page_indexes=sorted(changes))
    require(result['original']['xid'] == 10 and result['merged']['xid'] == 14,
            'unexpected historical transactions')
    if dest:
        save(dest, packed, compact, merged, result, kind)
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sources = cli.add_mutually_exclusive_group(required=True)
    sources.add_argument('--boot-dir', type=Path, help='directory with both original boot-legacy64 images')
    sources.add_argument('--evidence', type=Path, help='directory with both extracted DBRs and overlay.bin')
    cli.add_argument('--survey', dest='survey_dir', type=Path, help='local dual-read survey directory')
    cli.add_argument('--rollback', type=Path, help='additional 16..32 GiB backup to compare')
    cli.add_argument('--out', type=Path, help='write compact evidence and receipt into a new directory')
    cli.add_argument('--export', dest='kind', choices=('gzip', 'sparse'),
                     help='also export the merged logical stream, requires --out')
    args = cli.parse_args(argv)
    try:
        result = recover(**vars(args))
    except (OSError, ValueError, KeyError, TypeError, ImportError, struct.error, zlib.error) as exc:
        cli.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
