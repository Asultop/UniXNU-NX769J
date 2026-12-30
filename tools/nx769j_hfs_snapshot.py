"""Read the existing Resident HFSX volume. Never install, mount or reset it."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import struct

import nx769j_hfs_window as win
from nx769j_owner_snapshot import require


def inspect(read_at, expected):
    """Inspect both headers and the embedded journal without replaying it."""
    headers = []
    for pos in (1024, win.BYTES - 1024):
        h = read_at(pos, 512)
        require(len(h) == 512 and h[:4] == b'HX\0\x05', 'HFSX signature')
        flags, _, jib = struct.unpack_from('>III', h, 4)
        page, count, free = struct.unpack_from('>III', h, 40)
        require(flags & 0x2000 and page == win.PAGE and count == win.BLOCKS
                and free <= count and 0 < jib < count - 1, 'HFSX geometry')
        require(h[104:112].hex() == expected and any(h[104:112]), 'HFSX identity')
        headers.append(dict(volume_id=expected, flags=hex(flags), clean=bool(flags & 256),
                            free=free, jib=jib, writes=int.from_bytes(h[68:72], 'big'),
                            files=int.from_bytes(h[32:36], 'big')))
    require(headers[0]['jib'] == headers[1]['jib'], 'different journal locations')
    jib = headers[0]['jib'] * win.PAGE
    info = read_at(jib, 52)
    require(len(info) == 52 and info[:4] == b'\0\0\0\1', 'internal journal required')
    offset, size = struct.unpack_from('>QQ', info, 36)
    require(offset >= win.PAGE and offset % win.PAGE == 0 and size >= win.PAGE
            and size % win.PAGE == 0 and offset + size <= win.BYTES - win.PAGE
            and not offset <= jib < offset + size, 'journal extent')
    header = read_at(offset, 48)
    require(len(header) == 48, 'short journal header')
    order = '<' if header[:4] == b'xLNJ' else '>'
    magic, endian, start, end, length, _, _, block, sequence = struct.unpack(
        order + 'IIQQQIIII', header)
    require(magic == 0x4a4e4c78 and endian == 0x12345678 and length == size
            and block in (512, 1024, 2048, 4096) and block <= start <= size and block <= end <= size
            and start % 512 == end % 512 == 0, 'journal header')
    pending = (block if start == size else start) != (block if end == size else end)
    return dict(headers=headers, journal=dict(offset=offset, length=size, start=start,
                end=end, block=block, sequence=sequence, pending=pending))


def capture(out, installed, owner_head, seed_id, read):
    disk = win.disk
    require(installed['verified'] and (installed['first_lba'], installed['sectors'],
            installed['lun'], installed['manifest']) == (win.FIRST, win.BLOCKS, 0, win.MANIFEST),
            'install receipt')
    disk.validate_container(owner_head)

    def identity(phase):
        require(disk.table_digest(read, phase) == installed['gpt_sha256'], 'GPT changed')
        require(win.digest(read(phase+'-root', disk.UNIXNU[0], 1)) == win.MANIFEST,
                'manifest changed')
        require(read(phase+'-owner', disk.FIRST, 1).read_bytes() == owner_head,
                'OwnerData primary changed')
        for i, pos in enumerate((win.FIRST - 1, win.FIRST + win.BLOCKS)):
            require(win.digest(read(phase+'-guard'+str(i), pos, 1)) == installed['guards'][i],
                    'guard changed')

    identity('before')
    parts = win.geometry()
    files = []
    for i, (first, count) in enumerate(parts):
        path = read(f'chunk-{i}', first, count)
        require(path.stat().st_size == count * win.PAGE, 'short read')
        files.append(path)
    identity('after')

    def read_at(offset, size):
        index, at = divmod(offset, win.CHUNK * win.PAGE)
        with files[index].open('rb') as src:
            src.seek(at)
            return src.read(size)

    sha = hashlib.sha256()
    chunks = []
    with gzip.open(out/'clone.raw.gz', 'xb', compresslevel=1) as dst:
        for path in files:
            chunk = hashlib.sha256()
            with path.open('rb') as src:
                for buf in iter(lambda: src.read(1 << 20), b''):
                    sha.update(buf)
                    chunk.update(buf)
                    dst.write(buf)
            chunks.append(chunk.hexdigest())
    report = dict(sha256=sha.hexdigest(), chunks=chunks, writes=[], gpt=installed['gpt_sha256'],
                  manifest=win.MANIFEST, seed=installed['readback_sha256'],
                  **inspect(read_at, seed_id))
    with (out/'snapshot.json').open('x') as f:
        json.dump(report, f, indent=2)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--read-only', type=Path, metavar='FRESH_DIRECTORY')
    parser.add_argument('--install-record', type=Path)
    parser.add_argument('--owner-head', type=Path)
    parser.add_argument('--seed-id')
    args = parser.parse_args()
    parts = win.geometry()
    if not args.read_only:
        print(json.dumps(dict(read_ranges=parts, device_access=False)))
        return
    if not (args.install_record and args.owner_head and args.seed_id
            and len(args.seed_id) == 16 and any(bytes.fromhex(args.seed_id))):
        parser.error('supply install receipt, saved OwnerData head and 16-digit hex seed ID')
    installed = json.loads(args.install_record.read_bytes())
    owner = args.owner_head.read_bytes()
    out = args.read_only.resolve()
    require(shutil.disk_usage(out.parent).free > 7 << 30, 'snapshot space')
    out.mkdir(exist_ok=False)
    disk = win.disk
    loop = runpy.run_path(str(disk.provision.WORKFLOW_PATH))
    port = disk.provision.require_exact_edl
    tk = loop['find_toolkit'](None)
    loop['attach_and_configure'](tk, port(), loop['find_programmer'](None), out)

    def read(name, at, n):
        require((at, n) in [(1, 2), disk.BACKUP, (disk.UNIXNU[0], 1), (disk.FIRST, 1),
                            (win.FIRST-1, 1), (win.FIRST+win.BLOCKS, 1), *parts], 'read scope')
        return loop['read_partitions'](tk, port(), out, name,
                                       [(name, 0, at, n, 'data.bin')])/'data.bin'

    print(json.dumps(capture(out, installed, owner, args.seed_id.lower(), read)))


if __name__ == '__main__':
    main()
