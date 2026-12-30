#!/usr/bin/env python3
"""Verify the R257 unixnu [16,32) GiB evidence and optionally recreate that byte range.

The default mode verifies files only. --output creates a new raw file, never
a device restore. --candidate compares the separate grow2 image for impact.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from nx769j_hfs_snapshot import inspect as inspect_hfs
from nx769j_owner_snapshot import require, validate_container, validate_tables


# These are immutable R257 recovery coordinates, independent of a future board layout.
FIRST = 119807744
SECTORS = 131072
PAGE = 4096
MIB = 1 << 20
GPT = 'd9f0797ee22c8f4351ea75b6fd7d27398eca71fa14ef2c5b1644609ce4480cf0'
MANIFEST = '9e7d341d9ecac1b5b93629d78ce923111df46030b0411da86f601bcfa3e74977'
OWNER = '3b362513450f648b24adcc8aa2f08d99949fc66b70c6b5570e7e12247f064484'
HFS = '1191bf669fe4403ee9adb8f18cd6d5f10076f6907f68f7829f988912b3362a7b'
SEED = '3e924e1093704c039ae6fa673225ab02219249946e53e7a8ef5fb1fda855c4cc'
VOLUME = '145e162485db3cbd'
GROW2 = '6689c3050e1353ac0396e27d80071bd1dbacba966d3c3369ac76a306fe91c22a'
RANGES = (('hfsx', 0, 6), ('guard', 6, 8), ('owner_apfs', 8, 16), ('tail', 16, 32))
RESERVED = [6, 7, *range(16, 32)]
VOLUMES = [*range(6), *range(8, 16)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def local(path):
    absolute = path.absolute()
    require(not str(absolute).startswith(('\\\\', '//')) and
            not any(':' in p or p == '..' for p in absolute.parts[1:]) and
            not getattr(os.path, 'isreserved', lambda p: False)(absolute) and
            not (os.name == 'posix' and absolute.parts[1:2] in (('dev',), ('proc',), ('sys',))),
            'Local file path required')
    for part in (absolute, *absolute.parents):
        require(not part.is_symlink() and not getattr(part, 'is_junction', lambda: False)(),
                'Link or junction in evidence path')
    return absolute


def regular(path, size=None):
    path = local(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and (size is None or info.st_size == size),
            f'Invalid file type or length at {path.name}')
    return path


def read_json(path):
    require(regular(path).stat().st_size <= 4 << 20, 'Oversized manifest')
    return json.loads(path.read_bytes())


def capture(root, label, count=1):
    return regular(root / label / 'data.bin', count * PAGE)


def fragment(var, offset, length):
    index, pos = divmod(offset, SECTORS * PAGE)
    require(0 <= index < 6 and pos + length <= SECTORS * PAGE, 'Invalid HFSX offset')
    with capture(var, f'chunk-{index}', SECTORS).open('rb') as stream:
        stream.seek(pos)
        return stream.read(length)


def check_tables(root, phase, manifest=True):
    primary = capture(root, phase + '-primary', 2).read_bytes()
    backup = capture(root, phase + '-backup', 5).read_bytes()
    validate_tables(primary, backup)
    require(sha(primary + backup) == GPT, 'GPT identity')
    if manifest:
        require(sha(capture(root, phase + '-root').read_bytes()) == MANIFEST, 'Root identity')


def validate(survey, var, owner):
    record = read_json(survey / 'survey.json')
    a = read_json(var / 'snapshot.json')
    b = read_json(owner / 'snapshot.json')
    require(record['writes'] == a['writes'] == b['writes'] == [] and
            record['reuse_authorized'] is False and record['lun'] == b['lun'] == 0 and
            record['sector_bytes'] == b['sector_bytes'] == PAGE and
            record['gpt'] == a['gpt'] == b['gpt_sha256'] == GPT and
            record['manifest'] == a['manifest'] == MANIFEST and
            record['hfs'] == a['sha256'] == HFS and a['seed'] == SEED and
            record['owner'] == OWNER, 'Mismatch in R257 evidence')
    require(len(a['chunks']) == 6 and b['first'] == FIRST + 8 * SECTORS and
            b['sectors'] == 8 * SECTORS and len(b['copies']) == 2 and
            b['copies'][0] == b['copies'][1] and b['copies'][0]['sha256'] == OWNER and
            len(b['copies'][0]['chunks']) == 8, 'Backup coverage')
    scan, verify, backup = record['passes']
    require(scan == verify and [r['index'] for r in scan] == RESERVED and
            [r['index'] for r in backup] == VOLUMES, 'Survey passes incomplete or unequal')
    rows = sorted(scan + backup, key=lambda r: r['index'])
    for i, row in enumerate(rows):
        require((row['index'], row['lba'], row['sectors']) == (i, FIRST + i * SECTORS, SECTORS),
                f'Unexpected LBA or sector count at {i}')
        if i < 6:
            require(a['chunks'][i] == row['sha256'], 'HFSX backup pin')
        if 8 <= i < 16:
            require(b['copies'][0]['chunks'][i - 8] ==
                    dict(lba=row['lba'], sectors=SECTORS, sha256=row['sha256']), 'APFS backup pin')
    head = capture(owner, 'nxsb').read_bytes()
    require(validate_container(head) == b['nxsb0_xid'], 'OwnerData checkpoint')
    hfs = inspect_hfs(lambda off, n: fragment(var, off, n), VOLUME)
    require(hfs['headers'] == a['headers'] and hfs['journal'] == a['journal'], 'HFSX journal or headers')
    pages = {FIRST: fragment(var, 0, PAGE), FIRST + 6 * SECTORS - 1: fragment(var, (6 * SECTORS - 1) * PAGE, PAGE),
             FIRST + 8 * SECTORS: head}
    for phase in ('before', 'scan', 'verify', 'backup'):
        check_tables(survey, phase)
        for lba, page in pages.items():
            require(capture(survey, f'{phase}-{lba}').read_bytes() == page, 'Survey boundary changed')
    for phase in ('before', 'after'):
        check_tables(owner, phase, False)
        check_tables(var, phase)
        require(capture(var, phase + '-owner').read_bytes() == head, 'APFS boundary changed')
    guards = [capture(var, 'before-guard' + str(i)).read_bytes() for i in (0, 1)]
    require(guards == [capture(var, 'after-guard' + str(i)).read_bytes() for i in (0, 1)],
            'HFSX guards changed')
    return rows, guards, head


def sources(index):
    if index in RESERVED:
        return [('survey', f'scan-{index:02}'), ('survey', f'verify-{index:02}')]
    if index < 6:
        earlier = [('var', f'chunk-{index}')]
    else:
        earlier = [('owner', f'{which}-{index - 8:02}') for which in ('copy', 'verify')]
    return earlier + [('survey', f'backup-{index:02}')]


def reconstruct(roots, rows, guards, head, output, candidate):
    whole, replacement = hashlib.sha256(), hashlib.sha256()
    zero = bytes(MIB)
    sections, chunks = {}, []
    for label, start, end in RANGES:
        part = hashlib.sha256()
        different, nonzero = 0, 0
        for i in range(start, end):
            names = sources(i)
            digest = hashlib.sha256()
            occupied, changed = [], []
            with ExitStack() as stack:
                streams = [stack.enter_context(capture(roots[key], name, SECTORS).open('rb')) for key, name in names]
                ids = [(s.st_dev, s.st_ino) for s in (os.fstat(f.fileno()) for f in streams)]
                require(len(set(ids)) == len(ids), 'Aliased source copies')
                for j in range(SECTORS * PAGE // MIB):
                    buf = streams[0].read(MIB)
                    require(len(buf) == MIB and all(s.read(MIB) == buf for s in streams[1:]),
                            f'Copies differ at chunk {i}, unit {j}')
                    if i == 6 and j == 0:
                        require(buf[:PAGE] == guards[1], 'Guard does not match the volume snapshot')
                    if i == 8 and j == 0:
                        require(buf[:PAGE] == head, 'OwnerData head mismatch')
                    whole.update(buf)
                    part.update(buf)
                    digest.update(buf)
                    if buf != zero:
                        occupied.append(j)
                    if output:
                        if buf == zero:
                            output.seek(MIB, os.SEEK_CUR)
                        else:
                            output.write(buf)
                    if candidate:
                        other = candidate.read(MIB)
                        require(len(other) == MIB, 'Short candidate')
                        replacement.update(other)
                        if other != buf:
                            changed.append(j)
                require(all(not s.read(1) for s in streams), 'Source grew during verification')
            require(digest.hexdigest() == rows[i]['sha256'] and occupied == rows[i]['nonzero_mib'],
                    f'Chunk {i} hash or extent mismatch')
            nonzero += len(occupied)
            different += len(changed)
            chunks.append(dict(**rows[i], offset_bytes=i * SECTORS * PAGE,
                               sources=[f'{key}/{name}/data.bin' for key, name in names],
                               changed_mib=changed if candidate else None))
        sections[label] = dict(sha256=part.hexdigest(), offset_bytes=start * SECTORS * PAGE,
                               bytes=(end - start) * SECTORS * PAGE, nonzero_mib=nonzero,
                               changed_mib=different if candidate else None)
    require(sections['hfsx']['sha256'] == HFS and sections['owner_apfs']['sha256'] == OWNER,
            'Whole volume digest mismatch')
    require(not candidate or not candidate.read(1), 'Overlong candidate')
    return dict(sha256=whole.hexdigest(), sections=sections, chunks=chunks,
                candidate_sha256=replacement.hexdigest() if candidate else None)


def check_candidate(stream, size):
    for pos in (1024, size - 1024):
        stream.seek(pos)
        header = stream.read(512)
        require(header[:4] == b'HX\0\x05' and header[104:112].hex() == VOLUME and
                struct.unpack_from('>II', header, 40) == (PAGE, size // PAGE) and
                struct.unpack_from('>I', header, 4)[0] & 0x2000, 'Invalid expanded HFSX')
    stream.seek(0)


def readback(path, report):
    full = hashlib.sha256()
    with path.open('rb') as stream:
        for row in report['chunks']:
            chunk = hashlib.sha256()
            for _ in range(SECTORS * PAGE // MIB):
                data = stream.read(MIB)
                require(len(data) == MIB, 'Short recovery readback')
                full.update(data)
                chunk.update(data)
            require(chunk.hexdigest() == row['sha256'], 'Recovery chunk readback')
        require(not stream.read(1) and full.hexdigest() == report['sha256'], 'Recovery full readback')


def recover(survey, var, owner, *, output=None, report=None, candidate=None, candidate_sha256=None,
            expected_sha256=None):
    roots = dict(survey=local(survey), var=local(var), owner=local(owner))
    require(candidate or not candidate_sha256, 'Missing candidate')
    require(not output or output.suffix.lower() == '.raw', 'Use a fresh .raw file')
    require(not report or report.suffix.lower() == '.json', 'Use a fresh .json report')
    for path in (output, report):
        if path:
            local(path)
            require(not os.path.lexists(path) and path.parent.is_dir() and
                    all(root.resolve() not in path.resolve().parents for root in roots.values()),
                    'Output exists or overlaps evidence')
    rows, guards, head = validate(survey, var, owner)
    size = 32 * SECTORS * PAGE
    with ExitStack() as stack:
        dst = comparison = None
        if output:
            temp = stack.enter_context(tempfile.TemporaryDirectory(dir=output.parent))
            partial = Path(temp) / 'original.raw'
            dst = stack.enter_context(partial.open('xb'))
        if candidate:
            comparison = stack.enter_context(regular(candidate, size).open('rb'))
            check_candidate(comparison, size)
        result = reconstruct(roots, rows, guards, head, dst, comparison)
        require(not candidate or result['candidate_sha256'] == (candidate_sha256 or GROW2),
                'Expanded image digest mismatch')
        require(not expected_sha256 or result['sha256'] == expected_sha256, 'Original range digest mismatch')
        result.update(lun=0, first_lba=FIRST, sectors=32 * SECTORS, bytes=size, sector_bytes=PAGE,
                      gpt=GPT, manifest=MANIFEST, preceding_guard_sha256=sha(guards[0]),
                      device_access=False, writes=[], reuse_authorized=False, deployment='blocked',
                      reason='The expanded range contains OwnerData and reserved sectors.',
                      readback_verified=False)
        if dst:
            dst.truncate(size)
            dst.flush()
            os.fsync(dst.fileno())
            dst.close()
            readback(partial, result)
            result['readback_verified'] = True
            os.link(partial, output)
        if report:
            with report.open('x', encoding='utf-8') as f:
                json.dump(result, f, indent=2)
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('survey', 'var-backup', 'owner-backup'):
        cli.add_argument('--' + name, type=Path, required=True)
    for name in ('output', 'report', 'candidate'):
        cli.add_argument('--' + name, type=Path)
    cli.add_argument('--candidate-sha256', type=str.lower, help='Defaults to the verified grow2 SHA-256')
    cli.add_argument('--expected-sha256', type=str.lower, help='Full original range from a previous verification')
    args = cli.parse_args()
    result = recover(args.survey, args.var_backup, args.owner_backup, output=args.output,
                     report=args.report, candidate=args.candidate, candidate_sha256=args.candidate_sha256,
                     expected_sha256=args.expected_sha256)
    if args.report:
        result.pop('chunks')
    print(json.dumps(result, indent=2))
