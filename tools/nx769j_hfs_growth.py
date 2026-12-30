"""Plan the 24A446 HFSX growth from the frozen, pre-migration LUN0 images.

No USB access. All offsets in the plan refer to 4096-byte physical sectors.
Only changed extents and their preimages are staged. The primary header is
a separate, final operation in both directions.
"""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import struct

import nx769j_hfs_survey as survey
from nx769j_owner_snapshot import require

FIRST = survey.hfs.FIRST
PAGE = survey.PAGE
END = survey.disk.UNIXNU[1] + 1
CHUNK = survey.CHUNK
UNIT = 64  # 256 KiB
BATCH = 16384  # 64 MiB
SOURCE = '2dd1a0dbd75747342a6f99bb33106c9f642929f236d3019bcc5c572517b3151e'
TARGET = '9bb0a32f5a86d759ae738ab77cc855f8731a320be9ac4c68df5e5ff0ecc38a33'
SURVEY = '1451044a5060fa655775c72ce46196861333421e7b8d195b817c1a12cb83b986'
GROWTH = '2d3479ddc588ac265e26b33d62047a5ae7fea2ca71621d4b05411fc5c47c7c0d'
PLAN = 'e42a41ef610f6b5aa2fd4663003adcdd9f61af0d92847bd83ae7477f6a6b8582'
# The callback API receives only the ordered rows from this exact plan.
EXPECTED_ROWS = (92, 'ac4061b66c0e367c3ab05eba2e3e9027101b9c44febe6eb96ebc2dc236c1fcef')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, pin):
    data = survey.local_file(path).read_bytes()
    require(sha(data) == pin, f'unexpected receipt {path.name}')
    return json.loads(data)


def header(block, alternate, blocks):
    pos = PAGE - 1024 if alternate else 1024
    data = block[pos:pos+512]
    require(len(block) == PAGE and data[:4] == b'HX\x00\x05' and
            struct.unpack_from('>II', data, 40) == (PAGE, blocks) and
            data[104:112].hex() == survey.ID and
            struct.unpack_from('>I', data, 16)[0] == 3881100154, 'HFSX identity')
    if blocks == END-FIRST:
        # HFSX can leave the alternate header one metadata update behind.
        # The clean bit and journal checkpoint belong to the primary.
        flags = struct.unpack_from('>I', data, 4)[0]
        require((flags & 0x2800) == 0x2000 and (alternate or flags & 0x100) and
                struct.unpack_from('>Q', data, 112)[0] == 524288, 'unclean or short allocation map')


def validate(rows):
    require(END-FIRST == 4194304 and len(rows) >= 2 and
            rows[-1]['lba'] == FIRST and rows[-1]['sectors'] == 1 and
            rows[-2]['lba'] + rows[-2]['sectors'] == END, 'missing headers or primary not last')
    last, total, offset = FIRST + 1, 0, 0
    for i, r in enumerate(rows):
        start, count = r['lba'], r['sectors']
        require(type(start) is int and type(count) is int and type(r['offset']) is int and
                all(type(r[k]) is str and re.fullmatch('[0-9a-f]{64}', r[k]) for k in ('old', 'new')) and
                FIRST <= start < END and 0 < count <= min(END-start, BATCH) and
                (i == len(rows)-1 or start >= last) and r['offset'] == offset and
                r['old'] != r['new'], 'invalid or overlapping delta')
        last = start + count
        total += count
        offset += count*PAGE
    require(total < (END-FIRST)//2, 'unexpectedly large delta')
    return offset


def read_plan(root):
    plan = json.loads(survey.local_file(root/'delta.json').read_bytes())
    require(sha(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()) == PLAN,
            'unexpected migration plan')
    size = validate(plan['rows'])
    for key, name in [('old', 'before.bin'), ('new', 'after.bin')]:
        with survey.local_file(root/name, size).open('rb') as f:
            for row in plan['rows']:
                require(f.tell() == row['offset'] and
                        sha(f.read(row['sectors']*PAGE)) == row[key], 'changed staging file')
    return plan


def bound_rows(rows):
    rows = tuple(dict(r) for r in rows)
    size = validate(rows)
    digest = sha(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode())
    require((len(rows), digest) == EXPECTED_ROWS, 'unexpected migration rows')
    return rows, size


def sync_directory(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def exclusive(ledger, create=False):
    """Serialize recovery, reversal and the irreversible mount handoff."""
    if create:
        ledger.mkdir(exist_ok=False)
        sync_directory(ledger.parent)
    require(ledger.is_dir() and not ledger.is_symlink() and
            not getattr(ledger, 'is_junction', lambda: False)(), 'invalid migration ledger')
    gate = ledger/'.lock'
    if not create:
        survey.local_file(gate)
    with gate.open('x+b' if create else 'r+b') as f:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the descriptor releases either lock, including on exception.


def commit(path, data):
    """Publish only complete records. An unpublished scratch file carries no intent."""
    require(not path.exists() and not path.is_symlink(), 'duplicate migration event')
    scratch = path.parent/'.pending'
    if scratch.exists() or scratch.is_symlink():
        require(survey.local_file(scratch).stat().st_nlink == 1, 'linked journal scratch')
        scratch.unlink()
    with scratch.open('xb') as out:
        require(out.write(data) == len(data), 'short journal write')
        out.flush()
        os.fsync(out.fileno())
    scratch.rename(path)
    sync_directory(path.parent)


def journal(directory, phase, i):
    commit(directory/f'{i:03d}-{phase}', f'{PLAN} {phase} {i}\n'.encode())


def check_session(ledger, checkpoint, phase, *, first=False):
    state = checkpoint(phase)
    require(type(state) is dict and set(state) == {'session', 'never_mounted'} and
            type(state['session']) is str and
            0 < len(state['session']) <= 256 and state['session'].strip() == state['session'],
            'missing EDL session identity')
    binding = sha((PLAN + '\n' + state['session']).encode()).encode()
    if first:
        commit(ledger/'session', binding)
    else:
        require(survey.local_file(ledger/'session', 64).read_bytes() == binding, 'EDL session changed')
    if state.get('never_mounted') is False:
        journal(ledger, 'mounted', 0)
    require(state.get('never_mounted') is True, 'unmounted session not confirmed')


def history(ledger):
    """Parse two contiguous prefixes. No unknown entry may be ignored."""
    binding = survey.local_file(ledger/'session', 64).read_bytes()
    require(re.fullmatch(b'[0-9a-f]{64}', binding), 'invalid session record')
    entries = {}
    for path in ledger.iterdir():
        if path.name in ('.lock', 'session'):
            continue
        info = survey.local_file(path).stat()
        require(info.st_nlink == 1 and info.st_size <= 160, 'invalid journal file')
        if path.name != '.pending':
            entries[path.name] = path.read_bytes()

    def recorded(phase, i):
        entry = entries.pop(f'{i:03d}-{phase}', None)
        if entry is None:
            return False
        require(entry == f'{PLAN} {phase} {i}\n'.encode(), 'incomplete journal entry')
        return True

    def prefix(intent, verified, limit):
        done = 0
        while done < limit and recorded(intent, done):
            if not recorded(verified, done):
                return done, True
            done += 1
        return done, False

    require(recorded('grow', 0), 'missing forward transaction')
    count = EXPECTED_ROWS[0]
    done, pending = prefix('intent', 'verified', count)
    limit = done + int(pending)
    complete = recorded('complete', count)
    require(not complete or done == count, 'premature completion')
    frozen = None
    if pending and '000-undo' in entries:
        # During a second interruption two writes may have outstanding
        # intents. The original torn extent must stay byte-identical until
        # its own restore begins, even as earlier rows are being restored.
        event = entries.pop('000-undo')
        match = re.fullmatch(PLAN.encode() + rb' undo 0 ([0-9a-f]{64})\n', event)
        require(match, 'missing interrupted extent receipt')
        frozen = match[1].decode()
        restoring = True
    else:
        restoring = recorded('reverse' if complete else 'undo', 0)
    restored, retry = prefix('undo-intent', 'restored', limit) if restoring else (0, False)
    require(not entries, 'mounted, closed or out-of-order transaction')
    return complete, restoring, done, limit, restored, retry, frozen


def mark_mounted(ledger):
    """Seal a completed growth before any boot or mount, even a read-only one."""
    with exclusive(ledger):
        complete, restoring, *_ = history(ledger)
        require(complete and not restoring, 'growth is incomplete or reversing')
        journal(ledger, 'mounted', 0)


def payload(stream, row, key):
    stream.seek(row['offset'])
    data = stream.read(row['sectors']*PAGE)
    require(type(data) is bytes and len(data) == row['sectors']*PAGE and
            sha(data) == row[key], 'payload changed')
    return data


def actual(compare, phase, i, row):
    data = compare(phase, i, row['lba'], row['sectors'])
    require(type(data) is bytes and len(data) == row['sectors']*PAGE,
            f'expected a fresh, complete read of extent {i}')
    return data


def write_rows(rows, stream, compare, program, checkpoint, ledger, indices, *,
               restore, recover=False, retry=False, already_old=()):
    key = 'old' if restore else 'new'
    intent, verified = ('undo-intent', 'restored') if restore else ('intent', 'verified')
    written = []
    for i in indices:
        row = rows[i]
        if i not in already_old:
            data = payload(stream, row, key)
            phase = 'precommit' if i == len(rows)-1 else 'program'
            check_session(ledger, checkpoint, ('recover-' if recover else '') + phase)
        if not retry:
            journal(ledger, intent, i)
        retry = False
        if i not in already_old:
            require(program(i, row['lba'], row['sectors'], data) is not False,
                    f'program failed at extent {i}')
            del data
            check = actual(compare, 'restored' if recover else 'verify', i, row)
            require(sha(check) == row[key], f'extent readback mismatch {i}')
            del check
            written.append(i)
        journal(ledger, verified, i)
    check_session(ledger, checkpoint, 'recover-after' if recover else 'after')
    journal(ledger, 'rolled-back' if restore else 'complete', indices.stop)
    return written


def apply_delta(rows, stream, compare, program, checkpoint, *, reverse=False, ledger):
    """Use callbacks on an offline fixture or a separately authorized session.

    Pass read_plan(root)['rows'] and after.bin for growth. Reverse uses
    before.bin and the same completed ledger before any mount. compare must
    return freshly read bytes for the exact LUN0 range or raise. checkpoint
    verifies device, GPT and boot history, returning a unique session string
    and never_mounted=True in a dict. The per-write 'program' check can use
    the live session identity. Both I/O callbacks must refuse a reconnected
    or booted device. Call mark_mounted before letting the device boot.
    """
    rows, size = bound_rows(rows)
    require(type(reverse) is bool, 'invalid direction')
    before = 'new' if reverse else 'old'
    with exclusive(ledger, create=not reverse):
        if reverse:
            complete, restoring, *_ = history(ledger)
            require(complete and not restoring, 'expected a completed unmounted growth')
        check_session(ledger, checkpoint, 'before', first=not reverse)
        for i, row in enumerate(rows):
            require(sha(actual(compare, 'source', i, row)) == row[before],
                    f'changed source extent {i}')
        check_session(ledger, checkpoint, 'ready')
        journal(ledger, 'reverse' if reverse else 'grow', 0)
        write_rows(rows, stream, compare, program, checkpoint, ledger, range(len(rows)), restore=reverse)
    return dict(direction='restore' if reverse else 'grow', verified_extents=len(rows),
                readback_bytes=size, full_readback=False, primary_last=True,
                untouched_policy='Retain the matched snapshot outside the changed extents')


def undo_interrupted(rows, stream, compare, program, checkpoint, ledger, *, grown=None):
    """Restore before.bin after interrupted growth, reversal or rollback.

    Each direction may have one outstanding intent. Only those extents may
    be torn. Every byte must match before.bin or after.bin at that position.
    Pass after.bin as grown to validate torn data. Unknown bytes, changed
    prefixes/suffixes, mount evidence or a changed session stop all writes.
    Return the indices actually programmed during this recovery attempt.
    """
    rows, _ = bound_rows(rows)
    with exclusive(ledger):
        complete, restoring, done, limit, restored, retry, frozen = history(ledger)
        require(not complete or restoring, 'completed growth requires explicit reverse')
        check_session(ledger, checkpoint, 'recover-before')
        already_old = set()
        for i, row in enumerate(rows):
            data = actual(compare, 'recover', i, row)
            got = sha(data)
            if i == done and i < limit and i >= restored and not (retry and i == restored):
                require(frozen is None or got == frozen, 'interrupted extent changed during recovery')
                frozen = got
            if i < restored or i >= limit:
                require(got == row['old'], f'unexpected data during rollback {i}')
            elif i < done and not (retry and i == restored):
                require(got == row['new'], f'unexpected data during rollback {i}')
            elif got == row['old']:
                already_old.add(i)
            elif got != row['new']:
                require(grown is not None, 'torn extent needs both staging files')
                a, b = payload(stream, row, 'old'), payload(grown, row, 'new')
                require(all(x == y or x == z for x, y, z in zip(data, a, b)),
                        f'foreign bytes in torn extent {i}')
                del a, b
            del data
        check_session(ledger, checkpoint, 'recover-ready')
        if not restoring and frozen:
            commit(ledger/'000-undo', f'{PLAN} undo 0 {frozen}\n'.encode())
        elif not restoring:
            journal(ledger, 'undo', 0)
        return write_rows(rows, stream, compare, program, checkpoint, ledger,
                          range(restored, limit), restore=True, recover=True,
                          retry=retry, already_old=already_old)


def diff(source, target, before, after):
    """Consume (lba, preimage) chunks. Retain just one run and one header."""
    rows, old, new = [], bytearray(), bytearray()
    cursor = FIRST
    primary = None

    def emit(at):
        if not old:
            return
        rows.append(dict(lba=at-len(old)//PAGE, sectors=len(old)//PAGE,
                         offset=before.tell(), old=sha(old), new=sha(new)))
        before.write(old)
        after.write(new)
        old.clear()
        new.clear()

    for start, buf in source:
        require(start == cursor and len(buf) and len(buf) % PAGE == 0, 'discontinuous backup')
        grown = target.read(len(buf))
        require(len(grown) == len(buf), 'short candidate')
        if start == FIRST:
            primary = buf[:PAGE], grown[:PAGE]
            require(primary[0] != primary[1], 'unchanged primary')
            cursor += 1
        stop = start + len(buf)//PAGE
        require(stop <= END, 'backup beyond unixnu')
        if buf == grown:
            emit(cursor)
            cursor = stop
            continue
        while cursor < stop:
            count = min(UNIT - (cursor-FIRST) % UNIT, stop-cursor)
            pos = (cursor-start)*PAGE
            a, b = buf[pos:pos+count*PAGE], grown[pos:pos+count*PAGE]
            if a == b or len(old) + len(a) > BATCH*PAGE:
                emit(cursor)
            if a != b:
                old.extend(a)
                new.extend(b)
            cursor += count
    require(cursor == END and not target.read(1), 'unexpected image length')
    emit(cursor)
    old.extend(primary[0])
    new.extend(primary[1])
    emit(FIRST+1)
    require(validate(rows) == before.tell() == after.tell(), 'staging length')
    return rows


def stage(rollback, study, out):
    info = pinned(rollback/'survey.json', SURVEY)
    grow = pinned(study/'exact-growth.json', GROWTH)
    require(info['gpt'] == survey.GPT and info['manifest'] == survey.hfs.MANIFEST and
            info['hfs'] == grow['source_sha256'] == SOURCE and info['owner'] == survey.OWNER and
            info['writes'] == [] and info['passes'][0] == info['passes'][1] and
            grow['sha256'] == TARGET and grow['inventory']['all_regular_files_decoded'] and
            grow['fsck_hfs'] == '-fn passed' and grow['high_probe']['verified'], 'receipt inputs')
    parts = survey.geometry()
    records = {r['index']: (phase, r) for phase, group in
               [('scan', info['passes'][0]), ('backup', info['passes'][2])] for r in group}
    require(len(records) == len(parts) == 32, 'missing rollback chunk')
    archive = survey.local_file(study/'r291b-16GiB-host.raw.gz', 1376872668)
    whole, hfs, owner = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()

    def chunks():
        for i, (start, n) in enumerate(parts):
            phase, row = records[i]
            require((row['lba'], row['sectors']) == (start, n), 'snapshot LBA')
            path = survey.local_file(rollback/f'{phase}-{i:02}'/'data.bin', n*PAGE)
            digest = hashlib.sha256()
            with path.open('rb') as f:
                for index in range(0, n, 1024):
                    block = f.read(1024*PAGE)
                    require(len(block) == 1024*PAGE, 'short rollback')
                    if i == 0 and not index:
                        header(block[:PAGE], False, survey.hfs.BLOCKS)
                    if i == 5 and index+1024 == n:
                        header(block[-PAGE:], True, survey.hfs.BLOCKS)
                    digest.update(block)
                    whole.update(block)
                    if i < 6:
                        hfs.update(block)
                    if 8 <= i < 16:
                        owner.update(block)
                    yield start+index, block
                require(not f.read(1) and digest.hexdigest() == row['sha256'], f'rollback {i}')
        require(hfs.hexdigest() == SOURCE and owner.hexdigest() == survey.OWNER, 'store hashes')

    class Grown:
        def __init__(self, stream):
            self.stream = stream
            self.digest = hashlib.sha256()

        def read(self, length):
            block = self.stream.read(length)
            self.digest.update(block)
            return block

    out.mkdir(exist_ok=False)
    with gzip.open(archive, 'rb') as stream, (out/'before.bin').open('xb') as old, \
            (out/'after.bin').open('xb') as new:
        target = Grown(stream)
        rows = diff(chunks(), target, old, new)
        require(target.digest.hexdigest() == TARGET, 'grown image hash')
    size = validate(rows)
    with (out/'after.bin').open('rb') as f:
        f.seek(-PAGE, 2)
        header(f.read(PAGE), False, END-FIRST)
        f.seek(-2*PAGE, 2)
        header(f.read(PAGE), True, END-FIRST)
    receipt = dict(lun=0, first=FIRST, end_exclusive=END, sector_bytes=PAGE,
                   survey=SURVEY, gpt=survey.GPT, manifest=survey.hfs.MANIFEST,
                   source_hfs=SOURCE, source_upper=whole.hexdigest(), target=TARGET,
                   changed_extent_bytes=size, unchanged_bytes=(END-FIRST)*PAGE-size,
                   primary_last=True, device_access=False, rows=rows)
    with (out/'delta.json').open('x') as f:
        json.dump(receipt, f, indent=2)
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('rollback', 'study', 'out'):
        parser.add_argument('--'+key, type=Path, required=True)
    result = stage(**vars(parser.parse_args()))
    print('Offline growth', len(result.pop('rows')), 'ranges', result)
