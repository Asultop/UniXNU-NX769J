"""Survey LUN0 or inspect the historical SHNGDATA overlay in local survey files."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import stat
import struct
import zlib

import nx769j_hfs_window as hfs
from nx769j_owner_snapshot import require

disk = hfs.disk
CHUNK = disk.CHUNK
PAGE = disk.PAGE
MIB = 1 << 20
ID = '145e162485db3cbd'
GPT = 'd9f0797ee22c8f4351ea75b6fd7d27398eca71fa14ef2c5b1644609ce4480cf0'
OWNER = '3b362513450f648b24adcc8aa2f08d99949fc66b70c6b5570e7e12247f064484'

# Historical RamBlock v1 window documented in IOS-ROOT-STORAGE.md. The seed
# identity is SHNGSEED2, distinct from the packed or raw file digest.
OVERLAY_FIRST = 122691295
OVERLAY_LAST = 123739903
OVERLAY_PAGES = 1048576
BITMAP_BLOCKS = 32
OVERLAY_SEED = 'a332d7a8e920f54045d3ebede2fba43127392fa72bc503a2410230cb6541c01b'


def overlay_metadata(header, bitmap, page0):
    """Interpret only the metadata. An unset bit always refers to the original seed."""
    require(len(header) == len(page0) == PAGE and len(bitmap) == BITMAP_BLOCKS * PAGE,
            'short overlay metadata')
    result = dict(first_lba=OVERLAY_FIRST, last_lba=OVERLAY_LAST, preserve=True,
                  reuse_authorized=False, standalone_apfs_verified=False, seed_verified=False,
                  page_data_verified=False, status='unknown_format')
    if header[:8] != b'SHNGDATA':
        return result
    version, size, pages, seed, generation, saved = struct.unpack_from('<IIQ32sII', header, 8)
    result.update(version=version, header_bytes=size, crc32_ok=saved == zlib.crc32(header[:60]))
    if version != 1 or size != 64 or not result['crc32_ok']:
        result['status'] = 'invalid_header'
        return result
    result.update(generation=generation, pages=pages, seed_identity=seed.hex(),
                  historical_seed_match=seed.hex() == OVERLAY_SEED,
                  nonzero_header_padding=any(header[64:]))
    if pages != OVERLAY_PAGES or (pages + PAGE * 8 - 1) // (PAGE * 8) != BITMAP_BLOCKS:
        result['status'] = 'foreign_geometry'
        return result
    bits = int.from_bytes(bitmap, 'little')
    if bits >> pages:
        result['status'] = 'out_of_bounds_bitmap'
        return result
    count = bits.bit_count()
    result.update(bitmap_blocks=BITMAP_BLOCKS, present_pages=count, missing_pages=pages-count,
                  seed_required=count < pages, highest_present_page=bits.bit_length()-1 if bits else None,
                  status='historical_overlay' if result['historical_seed_match'] else 'foreign_seed')
    nx = dict(present=bool(bits & 1), valid=False)
    if nx['present']:
        magic, block_size, block_count = struct.unpack_from('<4sIQ', page0, 32)
        geometry_ok = (magic, block_size, block_count) == (b'NXSB', PAGE, pages)
        checksum_ok = disk.provision.fletcher64(page0[8:]) == int.from_bytes(page0[:8], 'little')
        nx.update(geometry_ok=geometry_ok, checksum_ok=checksum_ok, valid=geometry_ok and checksum_ok)
        if nx['valid']:
            nx['xid'] = int.from_bytes(page0[16:24], 'little')
        else:
            result['status'] = 'invalid_nxsb'
    result['nxsb'] = nx
    return result


def local_file(path, size=None):
    require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(), 'linked input')
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and (size is None or info.st_size == size), 'survey file type or length')
    return path


def pair(root, index):
    paths = []
    for phase in ('scan', 'verify'):
        directory = root/f'{phase}-{index:02}'
        require(stat.S_ISDIR(directory.lstat().st_mode) and
                not getattr(directory, 'is_junction', lambda: False)(), 'linked survey directory')
        paths.append(local_file(directory/'data.bin', CHUNK*PAGE))
    require(not paths[0].samefile(paths[1]), 'aliased survey captures')
    return paths


def verify_pages(root, rows, metadata, bitmap, page0):
    """Check both captures, including unmarked storage, without constructing APFS."""
    first_data = OVERLAY_FIRST + 1 + BITMAP_BLOCKS
    start = (first_data - hfs.FIRST) // CHUNK
    require(first_data == hfs.FIRST + start*CHUNK and CHUNK*PAGE % MIB == 0 and
            OVERLAY_PAGES % CHUNK == 0, 'unsupported overlay alignment')
    empty, empty_page = bytes(MIB), bytes(PAGE)
    full = hashlib.sha256()
    marked = marked_zero = unmarked_nonzero = 0
    for index in range(start - 1, start + OVERLAY_PAGES // CHUNK):
        left, right = pair(root, index)
        digest, nonzero = hashlib.sha256(), []
        with left.open('rb') as a, right.open('rb') as b:
            for unit in range(CHUNK * PAGE // MIB):
                buf = a.read(MIB)
                require(len(buf) == MIB and b.read(MIB) == buf, 'overlay captures differ')
                digest.update(buf)
                if buf != empty:
                    nonzero.append(unit)
                if index < start:
                    # Only the final 33 blocks belong to the overlay.
                    if unit == CHUNK*PAGE//MIB - 1:
                        require(buf.endswith(metadata), 'overlay metadata changed')
                        full.update(metadata)
                    continue
                if index == start and not unit:
                    require(buf[:PAGE] == page0, 'overlay first page changed')
                full.update(buf)
                offset = (index-start)*CHUNK + unit*(MIB//PAGE)
                mask = int.from_bytes(bitmap[offset//8:(offset+MIB//PAGE)//8], 'little')
                marked += mask.bit_count()
                if buf == empty:
                    marked_zero += mask.bit_count()
                    continue
                for j in range(MIB//PAGE):
                    zero = buf[j*PAGE:(j+1)*PAGE] == empty_page
                    if (mask >> j) & 1:
                        marked_zero += int(zero)
                    else:
                        unmarked_nonzero += int(not zero)
            require(not a.read(1) and not b.read(1), 'long overlay capture')
        require(rows[index]['sha256'] == digest.hexdigest() and rows[index]['nonzero_mib'] == nonzero,
                'overlay survey digest or nonzero inventory')
    return dict(page_data_verified=True, checked_present_pages=marked, present_zero_pages=marked_zero,
                unmarked_nonzero_pages=unmarked_nonzero, overlay_sha256=full.hexdigest())


def inspect_only(root, verify=False):
    """Read two local metadata copies. No board resolution, toolkits or device sessions."""
    root = root.absolute()
    require(not str(root).startswith(('\\\\', '//')) and
            all(not p.is_symlink() and not getattr(p, 'is_junction', lambda: False)()
                for p in (root, *root.parents)), 'local survey directory required')
    manifest = local_file(root/'survey.json')
    require(manifest.stat().st_size <= 4*MIB, 'oversized survey')
    record = json.loads(manifest.read_bytes())
    require(record['lun'] == 0 and record['sector_bytes'] == PAGE and record['gpt'] == GPT and
            record['manifest'] == hfs.MANIFEST and record['owner'] == OWNER and
            record['writes'] == [] and record['reuse_authorized'] is False, 'survey identity')
    scan_rows, verify_rows, backup_rows = record['passes']
    require(scan_rows == verify_rows and [r['index'] for r in scan_rows] == [6, 7, *range(16, 32)] and
            [r['index'] for r in backup_rows] == [*range(6), *range(8, 16)], 'incomplete survey')
    rows = {r['index']: r for r in scan_rows}
    index, offset = divmod(OVERLAY_FIRST - hfs.FIRST, CHUNK)
    require(offset + BITMAP_BLOCKS + 1 == CHUNK and OVERLAY_FIRST + BITMAP_BLOCKS + OVERLAY_PAGES
            == OVERLAY_LAST and (BITMAP_BLOCKS + 1) * PAGE <= MIB, 'overlay window')
    for i in range(index, (OVERLAY_LAST - hfs.FIRST)//CHUNK + 1):
        require(rows[i]['lba'] == hfs.FIRST + i*CHUNK and rows[i]['sectors'] == CHUNK, 'survey LBA')

    def both(i, start, count):
        blocks = []
        for path in pair(root, i):
            with path.open('rb') as stream:
                stream.seek(start * PAGE)
                blocks.append(stream.read(count * PAGE))
        require(blocks[0] == blocks[1] and len(blocks[0]) == count * PAGE, 'overlay metadata disagreement')
        return blocks[0]

    metadata = both(index, offset, BITMAP_BLOCKS + 1)
    page0 = both(index + 1, 0, 1)
    bitmap = metadata[PAGE:]
    result = overlay_metadata(metadata[:PAGE], bitmap, page0)
    result.update(device_access=False, writes=[], metadata_copies=2)
    if verify and 'present_pages' in result:
        result.update(verify_pages(root, rows, metadata, bitmap, page0))
        require(result['present_pages'] == result['checked_present_pages'], 'overlay page count')
    return result


def geometry():
    parts = [(hfs.FIRST+i*CHUNK, CHUNK) for i in range(32)]
    require(hfs.geometry() == parts[:6] and disk.plan() == parts[8:16] and
            sum(parts[-1]) == disk.UNIXNU[1]+1 and CHUNK*PAGE == 512*MIB, 'layout')
    return parts


def scan(path, size, aggregate=None):
    require(path.stat().st_size == size and size % MIB == 0, 'read length')
    sha = hashlib.sha256()
    nonzero = []
    empty = bytes(MIB)
    with path.open('rb') as src:
        for index in range(size // MIB):
            buf = src.read(MIB)
            require(len(buf) == MIB, 'truncated read')
            sha.update(buf)
            if aggregate is not None:
                aggregate.update(buf)
            if buf != empty:
                nonzero.append(index)
        require(not src.read(1), 'long read')
    return dict(sha256=sha.hexdigest(), nonzero_mib=nonzero)


def baseline(var, owner):
    a, b = [json.loads((path/'snapshot.json').read_bytes()) for path in (var, owner)]
    require(a['writes'] == b['writes'] == [] and a['gpt'] == b['gpt_sha256'] == GPT
            and a['manifest'] == hfs.MANIFEST and len(a['chunks']) == 6
            and [h['volume_id'] for h in a['headers']] == [ID, ID], 'snapshot identity')
    require(len(b['copies']) == 2 and b['copies'][0] == b['copies'][1]
            and b['copies'][0]['sha256'] == OWNER, 'owner backups')
    chunks = b['copies'][0]['chunks']
    require([(c['lba'], c['sectors']) for c in chunks] == disk.plan(), 'owner layout')
    head = (owner/'nxsb/data.bin').read_bytes()
    disk.validate_container(head)
    pins = dict(enumerate(a['chunks']))
    pins.update({8+i: c['sha256'] for i, c in enumerate(chunks)})
    for i, prefix, start, count, expected in ((0, 'chunk-', var, 6, a['sha256']),
                                              (8, 'copy-', owner, 8, OWNER)):
        whole = hashlib.sha256()
        for n in range(count):
            path = start/(prefix+(str(n) if not i else f'{n:02}'))/'data.bin'
            require(scan(path, CHUNK*PAGE, whole)['sha256'] == pins[i+n], 'local backup chunk')
        require(whole.hexdigest() == expected, 'local backup digest')
    pages = {disk.FIRST: head}
    for i, offset in [(0, 0), (5, (CHUNK-1)*PAGE)]:
        with (var/f'chunk-{i}'/'data.bin').open('rb') as f:
            f.seek(offset)
            buf = f.read(PAGE)
        p = 1024 if not i else PAGE-1024
        require(buf[p:p+4] == b'HX\0\x05' and buf[p+104:p+112].hex() == ID, 'HFSX head')
        pages[hfs.FIRST+i*CHUNK+offset//PAGE] = buf
    return pins, pages, a['sha256']


def require_phase_space(out, chunks):
    """Budget the next whole pass at uncompressed size plus logs and scratch."""
    require(0 < chunks <= 18 and shutil.disk_usage(out).free > chunks * CHUNK * PAGE + (2 << 30),
            'insufficient space for next read-only pass')


def survey(out, read, parts, pins, pages, var_hash):
    def check(phase):
        require(disk.table_digest(read, phase) == GPT, 'GPT changed')
        require(hfs.digest(read(phase+'-root', disk.UNIXNU[0], 1)) == hfs.MANIFEST, 'manifest')
        for lba, page in pages.items():
            require(read(f'{phase}-{lba}', lba, 1).read_bytes() == page, 'volume changed')

    check('before')
    unknown = [i for i in range(len(parts)) if i not in pins]
    require(unknown == [6, 7, *range(16, 32)], 'unexpected backup coverage')
    passes = []
    for phase, indices in (('scan', unknown), ('verify', unknown), ('backup', sorted(pins))):
        require_phase_space(out, len(indices))
        rows = []
        for index in indices:
            first, count = parts[index]
            require_phase_space(out, 1)
            p = read(f'{phase}-{index:02}', first, count)
            row = dict(index=index, lba=first, sectors=count, **scan(p, count*PAGE))
            print(phase, index, first, len(row['nonzero_mib']), row['sha256'], flush=True)
            if phase == 'verify':
                require(row == passes[0][len(rows)], 'reserved range changed')
            if phase == 'backup':
                require(row['sha256'] == pins[index], 'volume backup changed')
            rows.append(row)
        passes.append(rows)
        check(phase)
    result = dict(lun=0, sector_bytes=PAGE, gpt=GPT, manifest=hfs.MANIFEST, owner=OWNER,
                  hfs=var_hash, passes=passes, writes=[], reuse_authorized=False)
    with (out/'survey.json').open('x') as f:
        json.dump(result, f, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--read-only', type=Path, metavar='FRESH_DIRECTORY')
    mode.add_argument('--inspect-only', type=Path, metavar='DIR',
                      help='Read only the SHNGDATA metadata from two existing local captures')
    parser.add_argument('--verify-overlay-pages', action='store_true',
                        help='Also verify both copies of all nine local chunks containing the overlay')
    parser.add_argument('--var-backup', type=Path)
    parser.add_argument('--owner-backup', type=Path)
    args = parser.parse_args()
    if args.inspect_only:
        if args.var_backup or args.owner_backup:
            parser.error('--inspect-only takes only the local survey directory')
        try:
            result = inspect_only(args.inspect_only, args.verify_overlay_pages)
        except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error):
            print(json.dumps(dict(status='unverified', preserve=True, reuse_authorized=False,
                                  device_access=False, writes=[], standalone_apfs_verified=False)))
            raise SystemExit(1)
        print(json.dumps(result, indent=2))
        return
    if args.verify_overlay_pages:
        parser.error('--verify-overlay-pages requires --inspect-only')
    parts = geometry()
    if not args.read_only:
        print(json.dumps(dict(device_access=False, ranges=parts)))
        return
    if not args.var_backup or not args.owner_backup:
        parser.error('both prior snapshots are required')
    out = args.read_only.resolve()
    # A compressed host may reclaim most of the sparse tail. Measure the
    # actual remaining space again before each independent pass and chunk.
    require_phase_space(out.parent, 18)
    pins, pages, digest = baseline(args.var_backup, args.owner_backup)
    out.mkdir(exist_ok=False)
    loop = runpy.run_path(str(disk.provision.WORKFLOW_PATH))
    port = disk.provision.require_exact_edl
    tk = loop['find_toolkit'](None)
    loop['attach_and_configure'](tk, port(), loop['find_programmer'](None), out)
    allowed = {(1, 2), disk.BACKUP, (disk.UNIXNU[0], 1), *parts, *((at, 1) for at in pages)}

    def read(name, at, n):
        require((at, n) in allowed, 'read scope')
        return loop['read_partitions'](tk, port(), out, name,
                                       [(name, 0, at, n, 'data.bin')])/'data.bin'

    survey(out, read, parts, pins, pages, digest)
    print('PASS read-only survey')


if __name__ == '__main__':
    main()
