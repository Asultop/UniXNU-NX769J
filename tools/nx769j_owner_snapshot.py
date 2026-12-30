"""Read the existing NX769J OwnerData twice without a write or reset command."""
from pathlib import Path
import argparse
import hashlib
import json
import runpy
import shutil
import struct
import zlib

import nx769j_data_provision as provision

PAGE = 4096
LAST = 124002303
# LUN0 reserves four sectors for each GPT array. Only the first holds entries.
BACKUP = (LAST-4, 5)
UNIXNU = (115613440, 124002047)
FIRST = 120856320
COUNT = 1048576
CHUNK = 131072
CONTAINER = bytes.fromhex('5870bae77ad44782a1d79ab483b98882')


def require(ok, why):
    if not ok:
        raise ValueError(why)


def gpt(header, table, at):
    require(len(header) == len(table) == PAGE, 'short LUN0 GPT')
    magic, version, size, saved, reserved, current, peer, lo, hi = struct.unpack_from(
        '<8sIIIIQQQQ', header)
    require((magic, version, size, reserved) == (b'EFI PART', 65536, 92, 0), 'GPT format')
    require((current, peer) == (at, LAST if at == 1 else 1), 'GPT peer')
    require(zlib.crc32(header[:16]+bytes(4)+header[20:size]) == saved, 'GPT header CRC')
    start, count, width, crc = struct.unpack_from('<QIII', header, 72)
    require((start, count, width) == (2 if at == 1 else BACKUP[0], 32, 128), 'GPT array')
    require(zlib.crc32(table) == crc, 'GPT table CRC')
    require(5 < lo <= UNIXNU[0] < UNIXNU[1] <= hi < BACKUP[0], 'usable LBAs')
    partitions = {}
    for i in range(0, PAGE, width):
        entry = table[i:i+width]
        if not any(entry[:16]):
            continue
        name = entry[56:].decode('utf-16le').split('\0', 1)[0]
        first, last = struct.unpack_from('<QQ', entry, 32)
        require(name and name not in partitions and lo <= first <= last <= hi, 'GPT entry')
        require(all(last < a or first > b for a, b in partitions.values()), 'GPT overlap')
        partitions[name] = (first, last)
    require(partitions.get('unixnu') == UNIXNU, 'unixnu bounds')
    require(partitions.get('userdata', (0, 0))[1] == UNIXNU[0]-1, 'userdata end')
    return header[40:72], table


def validate_tables(primary, alternate):
    require(len(alternate) == BACKUP[1]*PAGE, 'short backup GPT')
    require(gpt(primary[:PAGE], primary[PAGE:], 1) ==
            gpt(alternate[-PAGE:], alternate[:PAGE], LAST), 'LUN0 GPT copies differ')


def validate_container(block):
    require(len(block) == PAGE and block[72:88] == CONTAINER, 'OwnerData UUID')
    require(struct.unpack_from('<4sIQ', block, 32) == (b'NXSB', PAGE, COUNT), 'APFS geometry')
    require(provision.fletcher64(block[8:]) == int.from_bytes(block[:8], 'little'), 'NXSB checksum')
    return struct.unpack_from('<Q', block, 16)[0]


def plan():
    geo = provision.validate_board_geometry(target_lba=FIRST, target_count=COUNT)
    require((geo.first_lba, geo.last_lba) == UNIXNU, 'board bounds')
    return [(FIRST+i, min(CHUNK, COUNT-i)) for i in range(0, COUNT, CHUNK)]


def table_digest(read, phase):
    primary = read(phase+'-primary', 1, 2).read_bytes()
    backup = read(phase+'-backup', *BACKUP).read_bytes()
    validate_tables(primary, backup)
    return hashlib.sha256(primary+backup).hexdigest()


def snapshot(out, read):
    parts = plan()
    before = table_digest(read, 'before')
    head = read('nxsb', FIRST, 1).read_bytes()
    xid = validate_container(head)
    passes = []
    for phase in ('copy', 'verify'):
        digest = hashlib.sha256()
        rows = []
        for i, (lba, n) in enumerate(parts):
            path = read(f'{phase}-{i:02}', lba, n)
            require(path.stat().st_size == n*PAGE, 'short OwnerData read')
            block_hash = hashlib.sha256()
            with path.open('rb') as stream:
                if i == 0:
                    require(stream.read(PAGE) == head, 'NXSB changed')
                    stream.seek(0)
                for buf in iter(lambda: stream.read(1 << 20), b''):
                    digest.update(buf)
                    block_hash.update(buf)
            rows.append(dict(lba=lba, sectors=n, sha256=block_hash.hexdigest()))
            if passes:
                require(rows[-1] == passes[0]['chunks'][i], f'changed chunk {i}')
        passes.append(dict(chunks=rows, sha256=digest.hexdigest()))
    require(passes[0] == passes[1] and before == table_digest(read, 'after'), 'changed snapshot')
    result = dict(lun=0, first=FIRST, sectors=COUNT, sector_bytes=PAGE,
                  nxsb0_xid=xid, gpt_sha256=before, copies=passes, writes=[])
    with (out/'snapshot.json').open('x') as stream:
        json.dump(result, stream, indent=2)
    return result


def assemble(source, destination):
    """Recheck both local copies and publish one clone without opening a port."""
    record = json.loads((source/'snapshot.json').read_text())
    require((record['lun'], record['first'], record['sectors'], record['sector_bytes'],
             record['writes']) == (0, FIRST, COUNT, PAGE, []), 'snapshot geometry')
    copies = record['copies']
    parts = plan()
    require(len(copies) == 2 and copies[0] == copies[1] and
            len(copies[0]['chunks']) == len(parts), 'snapshot passes')

    def local(label, start, count):
        path = source/label/'data.bin'
        require(path.is_file() and path.stat().st_size == count*PAGE, 'local read size')
        return path

    for phase in ('before', 'after'):
        require(table_digest(local, phase) == record['gpt_sha256'], 'local GPT')
    head = local('nxsb', FIRST, 1).read_bytes()
    require(validate_container(head) == record['nxsb0_xid'], 'local NXSB')
    import tempfile
    import os
    require(not destination.exists(), 'destination exists')
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        partial = Path(tmp)/'clone.raw'
        with partial.open('xb') as dst:
            for i, (lba, n) in enumerate(parts):
                chunk = hashlib.sha256()
                with local(f'copy-{i:02}', lba, n).open('rb') as a, \
                        local(f'verify-{i:02}', lba, n).open('rb') as b:
                    if i == 0:
                        require(a.read(PAGE) == head, 'local container')
                        a.seek(0)
                    for buf in iter(lambda: a.read(1 << 20), b''):
                        require(b.read(len(buf)) == buf, 'local copies differ')
                        digest.update(buf)
                        chunk.update(buf)
                        dst.write(buf)
                    require(not b.read(1), 'extra bytes')
                require(copies[0]['chunks'][i] == dict(lba=lba, sectors=n,
                        sha256=chunk.hexdigest()), 'local chunk digest')
            require(digest.hexdigest() == copies[0]['sha256'], 'local digest')
            dst.flush()
            os.fsync(dst.fileno())
        with partial.open('rb') as image:
            require(hashlib.file_digest(image, 'sha256').digest() == digest.digest(), 'clone digest')
        os.link(partial, destination)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--read-only', type=Path, metavar='FRESH_DIRECTORY')
    modes.add_argument('--assemble', nargs=2, type=Path, metavar=('SNAPSHOT', 'NEW_RAW_FILE'))
    args = parser.parse_args()
    if args.assemble:
        print('Verified local OwnerData clone', assemble(*args.assemble))
        return
    parts = plan()
    if not args.read_only:
        print(json.dumps({'lun': 0, 'chunks': parts, 'device_access': False}))
        return
    out = args.read_only.resolve()
    require(shutil.disk_usage(out.parent).free > 9 << 30, 'snapshot space')
    loop = runpy.run_path(str(provision.WORKFLOW_PATH))
    port = provision.require_exact_edl()
    toolkit = loop['find_toolkit'](None)
    programmer = loop['find_programmer'](None)
    out.mkdir(exist_ok=False)
    session = loop['attach_and_configure'](toolkit, port, programmer, out)
    (out/'session.json').write_text(json.dumps(session, indent=2))

    def read(label, start, count):
        require((start, count) in [(1, 2), BACKUP, (FIRST, 1), *parts], 'read scope')
        current = provision.require_exact_edl()
        directory = loop['read_partitions'](toolkit, current, out, label,
                                             [(label, 0, start, count, 'data.bin')])
        return directory/'data.bin'

    record = snapshot(out, read)
    print('Verified two OwnerData reads', record['copies'][0]['sha256'])


if __name__ == '__main__':
    main()
