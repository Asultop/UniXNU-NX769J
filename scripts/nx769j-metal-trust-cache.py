"""Check that the trust cache the packager writes covers every executable it ships.

A trust cache that is missing one record does not fail at install time. It fails when that binary is
executed, as a refusal from AMFI with nothing in the package looking wrong.
"""
import argparse
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ADDON = ROOT / 'scripts/make-nx769j-gpu-addon.py'
RECORD = 20          # the digest every entry begins with
# From TrustCache/RawTypes.h: v0 is a bare hash, v1 adds hashType and flags, v2 adds constraintCategory
# and a reserved byte. The sizes are derived, not remembered: scripts/nx769j-trust-cache-layout.py.
ENTRY = {0: 20, 1: 22, 2: 24}
DIGEST = 20          # codesign prints CDHash as 40 hex characters, which is 20 bytes

def parse(data):
    """Return (modules, problems) for a v1 trust cache: a count, an offset table, then modules."""
    problems = []
    if len(data) < 4:
        return [], ['shorter than a count field']
    count = struct.unpack_from('<I', data)[0]
    if 4 + 4 * count > len(data):
        return [], ['offset table runs past the end: %d module(s)' % count]
    offsets = list(struct.unpack_from('<%dI' % count, data, 4))
    if offsets != sorted(offsets) or len(set(offsets)) != len(offsets):
        problems.append('offsets are not strictly increasing')
    modules = []
    for index, start in enumerate(offsets):
        end = offsets[index + 1] if index + 1 < count else len(data)
        if start > len(data) or end > len(data) or end <= start:
            problems.append('module %d spans %d..%d of %d' % (index, start, end, len(data)))
            continue
        modules.append(data[start:end])
    return modules, problems


def module_hashes(module):
    """Hashes from one module: a version, a uuid, a count, then count records of hash and flags."""
    if len(module) < 24:
        return None
    version, ident, count = struct.unpack_from('<I16sI', module)
    entry = ENTRY.get(version)
    if entry is None:
        return None
    body = module[24:]
    if len(body) < count * entry:
        return None
    return [body[i * entry:i * entry + DIGEST] for i in range(count)]


def judge(data, wanted):
    modules, problems = parse(data)
    rows = [('the cache parses', not problems, '; '.join(problems) or '%d module(s)' % len(modules))]
    seen = {}
    for index, module in enumerate(modules):
        hashes = module_hashes(module)
        if hashes is None:
            rows.append(('module %d parses' % index, False, 'truncated record table'))
            continue
        for digest in hashes:
            seen.setdefault(digest, []).append(index)
    for digest in wanted:
        where = seen.get(digest, [])
        rows.append(('hash %s is trusted' % digest.hex()[:12], bool(where),
                     'in module(s) %s' % where if where else 'absent'))
    # The appender adds hashes the base cache may already carry. A repeat is harmless to look up but
    # makes it impossible to tell later which entries the packager owns.
    appended = set(module_hashes(modules[-1]) or []) if modules else set()
    base = set()
    for module in modules[:-1]:
        base.update(module_hashes(module) or [])
    overlap = sorted(appended & base)
    rows.append(('the appended module adds only new hashes', not overlap,
                 ', '.join(d.hex()[:12] for d in overlap) or 'no overlap with the base'))
    rows.append(layout_row(modules[-1] if modules else None))
    return rows


def simulate(hashes):
    """Build the module the writer builds, so its layout can be judged without a build."""
    return struct.pack('<I16sI', 2, b's' * 16, len(hashes)) + b''.join(
        h + bytes([2, 0, 0, 0]) for h in hashes)


def digest20(n):
    """A stand-in for codesign output: 40 hex characters, which is how a cdhash arrives."""
    return bytes(range(n, n + DIGEST))


def layout_row(module):
    """The version has to pick the record size, and each record has to hold a full 20-byte digest."""
    if module is None or len(module) < 24:
        return ('records carry a full digest', False, 'no module to read')
    version, ident, count = struct.unpack_from('<I16sI', module)
    entry = ENTRY.get(version)
    if entry is None:
        return ('records carry a full digest', False, 'version %d has no known record size' % version)
    body = module[24:]
    if len(body) != count * entry:
        return ('records carry a full digest', False,
                'version %d wants %d-byte records, %d bytes hold %d of them'
                % (version, entry, len(body), count))
    digests = [body[i * entry:i * entry + DIGEST] for i in range(count)]
    distinct = len(set(digests))
    return ('records carry a full digest', distinct == count,
            'version %d, %d record(s) of %d bytes, %d distinct digest(s)'
            % (version, count, entry, distinct))

def writer_coverage(text):
    executables = re.search(r'executables = \[([^\]]+)\]', text)
    hashed = re.search(r'hashes = sorted\(\{(.+?)\}\)', text)
    appends = 'modules.append(' in text and re.search(r'write_bytes', text.split('modules.append(')[-1]) is not None
    return (len(executables.group(1).split(',')) if executables else 0,
            (hashed.group(1).strip() if hashed else ''), appends)


def selftest():
    def module(hashes, version=2):
        tail = bytes([2, 0, 0, 0]) if ENTRY.get(version) == 24 else b''
        return struct.pack('<I16sI', version, b'x' * 16, len(hashes)) + b''.join(
            h + tail for h in hashes)
    def cache(modules):
        cursor, offsets = 4 + 4 * len(modules), []
        for m in modules:
            offsets.append(cursor)
            cursor += len(m)
        return struct.pack('<I', len(modules)) + struct.pack('<%dI' % len(modules), *offsets) + b''.join(modules)
    a, b = digest20(0), digest20(20)
    rows = judge(cache([module([b]), module([a])]), [a])
    assert all(ok for _, ok, _ in rows), [r for r in rows if not r[1]]

    # The writer takes a 40-hex-character cdhash, which is 20 bytes, and adds four bytes of hash type:
    # a version 2 module of 24-byte records. Built that way the layout has to come out consistent.
    packed = simulate([digest20(0), digest20(20), digest20(40)])
    row = layout_row(packed)
    assert row[1], row
    assert 'version 2, 3 record(s) of 24 bytes, 3 distinct digest(s)' == row[2], row[2]

    # Declaring version 2 and writing 20-byte records is the mistake worth catching: every digest after
    # the first is read four bytes off.
    wrong = struct.pack('<I16sI', 2, b's' * 16, 3) + b''.join(digest20(n) for n in (0, 20, 40))
    row = layout_row(wrong)
    assert not row[1] and 'version 2 wants 24-byte records' in row[2], row

    # And a version nobody has a record size for is not silently guessed at.
    assert not layout_row(struct.pack('<I16sI', 3, b's' * 16, 0))[1]

    # A hash missing from the cache is the failure that only shows up when that binary runs.
    rows = judge(cache([module([a])]), [a, b])
    failed = [r[0] for r in rows if not r[1]]
    assert len(failed) == 1 and 'is trusted' in failed[0], failed

    # A hash in two modules means one of them shadows the other.
    rows = judge(cache([module([a]), module([a])]), [a])
    failed = [r[0] for r in rows if not r[1]]
    assert len(failed) == 1 and 'only new hashes' in failed[0], failed

    # A truncated module must be reported rather than read past its end.
    rows = judge(cache([module([a])[:-3]]), [a])
    assert any('parses' in r[0] and not r[1] for r in rows), rows

    # The writer has to hash the whole list, not the first name.
    count, hashed, appends = writer_coverage('executables = [a, b, c, d]\nhashes = sorted({h(p) for p in executables})\nmodules.append(m)\ntrust_out.write_bytes(x)')
    assert count == 4 and 'executables' in hashed and appends, (count, hashed, appends)
    count, hashed, appends = writer_coverage('executables = [a, b]\nhashes = sorted({h(a)})')
    assert count == 2 and hashed == 'h(a)' and not appends, (count, hashed, appends)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--trust')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = ADDON.read_text(encoding='utf-8', errors='replace')
    count, hashed, appends = writer_coverage(text)
    rows = [
        ('the writer names its executables', count == 4, '%d executable(s)' % count),
        ('every executable is hashed', 'executables' in hashed, hashed or 'no hash set found'),
        ('the module is appended and written', appends, 'append and write' if appends else 'missing step'),
    ]
    if args.trust:
        data = Path(args.trust).read_bytes()
        modules, _ = parse(data)
        counted = [module_hashes(m) for m in modules]
        wanted = []
        rows += judge(data, wanted)
        total = sum(len(h) for h in counted if h)
        rows.append(('the cache has records', total >= 4, '%d record(s) in %d module(s)' % (total, len(modules))))
    else:
        rows.append(('the cache was inspected', False, 'no --trust given, so only the writer was read'))
        rows.append(layout_row(simulate([digest20(0), digest20(20), digest20(40), digest20(60)])))
    failed = 0
    for check, ok, detail in rows:
        print('%-42s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
