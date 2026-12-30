"""Prepare the isolated Resident HFSX window. A nonempty target is never reusable."""
from pathlib import Path
import argparse
import hashlib
import json
import runpy
import shutil
import struct
import tomllib

import nx769j_owner_snapshot as disk
from nx769j_owner_snapshot import require

DEVICE = Path(__file__).resolve().parents[1]
FIRST = 119807744
BLOCKS = 786432
PAGE = disk.PAGE
BYTES = BLOCKS * PAGE
CHUNK = disk.CHUNK
MANIFEST = '9e7d341d9ecac1b5b93629d78ce923111df46030b0411da86f601bcfa3e74977'
ZERO = '9acca8e8c22201155389f65abbf6bc9723edc7384ead80503839f49dcc56d767'
STEP = 1024  # 4 MiB of HFSX at a time


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_window(start, count):
    require(FIRST <= start < FIRST+BLOCKS and 0 < count <= FIRST+BLOCKS-start,
            'outside HFSX')


def geometry():
    spec = tomllib.loads((DEVICE/'board.toml').read_text(encoding='utf-8'))['userdata']
    disk.plan()
    require((spec['hfs_first_lba'], spec['hfs_blocks']) == (FIRST, BLOCKS) and
            FIRST == disk.UNIXNU[0]+16*262144 and FIRST+BLOCKS+262144 == disk.FIRST,
            'HFSX board bounds')
    report = json.loads((DEVICE/'.cache/verified-root/policies/ios-27.0.1-24A446/unixnu.json').read_bytes())
    require(report['manifest_sha256'] == MANIFEST and
            report['image_bytes'] == 16375611392 and report['image_bytes']+(4 << 20) <= 16 << 30,
            'root envelope')
    return [(FIRST+i, CHUNK) for i in range(0, BLOCKS, CHUNK)]


def plan(image, report, inputs):
    require(image.is_file() and image.stat().st_size == BYTES, 'HFSX image')
    seed = runpy.run_path(str(DEVICE/'scripts/build-nx769j-hfs-seed.py'))
    require(report['build'] == '24A446' and report['source_sha256'] == seed['R255'] and
            report['readonly_remount'] is True and report['bytes'] == BYTES and
            report['marker'] == seed['MARKER'], 'HFSX seed report')
    with image.open('rb') as f:
        identities = []
        for pos in (1024, BYTES-1024):
            f.seek(pos)
            header = f.read(512)
            seed['check_header'](header)
            require(struct.unpack_from('>I', header, 4)[0] & 0x100, 'unclean seed')
            identities.append(struct.unpack_from('>II', header, 104))
        require(identities[0] == identities[1] and any(identities[0]), 'seed ID')
        args = (inputs/'cmdline').read_bytes()
        require(args.endswith(b' nx-owner-disk=1 nx-hfs=1 nx-hfs-hi=0x%08x nx-hfs-lo=0x%08x\0' %
                              identities[0]) and digest(inputs/'ramdisk') == seed['R255'], 'candidate ID')
        f.seek(0)
        data_hash = hashlib.sha256()
        rows = []
        zero = bytes(STEP*PAGE)
        for i in range(0, BLOCKS, STEP):
            buf = f.read(len(zero))
            require(len(buf) == len(zero), 'short seed')
            data_hash.update(buf)
            if buf != zero:
                check_window(FIRST+i, STEP)
                rows.append((FIRST+i, STEP, hashlib.sha256(buf).hexdigest()))
        require(data_hash.hexdigest() == report['sha256'] and rows and
                rows[0][0] == FIRST and rows[-1][0]+STEP == FIRST+BLOCKS, 'seed contents')
    # Install the primary volume header last, after every other written range.
    return rows[1:] + rows[:1]


def transaction(image, report, rows, out, read, program, owner):
    parts = geometry()

    def identity(phase):
        require(disk.table_digest(read, phase) == owner['gpt_sha256'], 'GPT changed')
        require(digest(read(phase+'-root', disk.UNIXNU[0], 1)) == MANIFEST, 'root changed')
        require(disk.validate_container(read(phase+'-owner', disk.FIRST, 1).read_bytes()) ==
                owner['nxsb0_xid'], 'owner changed')
        guards = [FIRST-1, FIRST+BLOCKS]
        return [digest(read(phase+'-guard'+str(i), pos, 1)) for i, pos in enumerate(guards)]

    before = identity('before')
    for i, (start, n) in enumerate(parts):
        path = read(f'backup-{i}', start, n)
        require(path.stat().st_size == n*PAGE and digest(path) == ZERO, 'HFSX target is not blank')
    require(identity('ready') == before, 'guard changed')
    with image.open('rb') as f:
        for i, (start, count, sha) in enumerate(rows):
            check_window(start, count)
            require(count == STEP and (start-FIRST) % STEP == 0, 'unexpected HFSX extent')
            f.seek((start-FIRST)*PAGE)
            buf = f.read(count*PAGE)
            require(len(buf) == count*PAGE and hashlib.sha256(buf).hexdigest() == sha, 'seed changed')
            program(i, start, count, buf)
    h = hashlib.sha256()
    for i, (start, n) in enumerate(parts):
        path = read(f'verify-{i}', start, n)
        require(path.stat().st_size == n*PAGE, 'short HFSX readback')
        with path.open('rb') as f:
            for buf in iter(lambda: f.read(1 << 20), b''):
                h.update(buf)
    require(h.hexdigest() == report['sha256'] and identity('after') == before,
            'HFSX readback or guard mismatch')
    result = dict(lun=0, first_lba=FIRST, sectors=BLOCKS, writes=rows, guards=before,
                  readback_sha256=h.hexdigest(), gpt_sha256=owner['gpt_sha256'],
                  manifest=MANIFEST, verified=True, reset=False)
    with (out/'verified.json').open('x') as f:
        json.dump(result, f, indent=2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('image', 'report', 'inputs', 'snapshot'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--install-blank', type=Path, metavar='FRESH_DIRECTORY')
    args = parser.parse_args()
    parts = geometry()
    report = json.loads(args.report.read_bytes())
    rows = plan(args.image, report, args.inputs)
    owner = json.loads((args.snapshot/'snapshot.json').read_bytes())
    require(owner['writes'] == [] and owner['copies'][0] == owner['copies'][1] and
            (owner['lun'],owner['first'],owner['sectors'],owner['sector_bytes']) ==
            (0,disk.FIRST,disk.COUNT,PAGE), 'no double-read OwnerData backup')
    print('HFSX', report['sha256'], 'nonzero extents', len(rows), flush=True)
    if not args.install_blank:
        print('offline check only')
        return
    out = args.install_blank.resolve()
    require(shutil.disk_usage(out.parent).free > 10 << 30, 'backup space')
    out.mkdir(exist_ok=False)
    loop = runpy.run_path(str(disk.provision.WORKFLOW_PATH))
    port = disk.provision.require_exact_edl
    tk = loop['find_toolkit'](None)
    session = loop['attach_and_configure'](tk, port(), loop['find_programmer'](None), out)
    (out/'plan.json').write_text(json.dumps(dict(session=session, rows=rows, seed=report), indent=2))

    def read(name, at, n):
        require((at,n) in [(1,2),disk.BACKUP,(disk.UNIXNU[0],1),(disk.FIRST,1),
                           (FIRST-1,1),(FIRST+BLOCKS,1),*parts], 'read scope')
        return loop['read_partitions'](tk,port(),out,name,[(name,0,at,n,'data.bin')])/'data.bin'

    def program(i, at, n, data):
        check_window(at,n)
        directory = out/f'write-{i:03}'
        directory.mkdir()
        staged = directory/'extent.bin'
        staged.write_bytes(data)
        require((at,n,digest(staged)) == rows[i] and staged.stat().st_size == n*PAGE, 'staged range')
        xml = loop['build_transfer_xml']([('nxvar',0,at,n,staged.name)])
        loop['run_tool'](tk,port(),directory,'fh_loader.exe',
                         ['--skip_config','--search_path='+str(directory)],loop['ACK'],120,
                         xml,create=False)

    result = transaction(args.image,report,rows,out,read,program,owner)
    print('HFSX full readback',result['readback_sha256'])


if __name__ == '__main__':
    main()
