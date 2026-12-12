"""Check the record sizes against the trust cache header rather than against memory.

The header names the three entry structs and their fields; the writer and the judge both carry a copy
of the resulting sizes as constants. A constant that no test reads can be wrong for years.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HEADER = ROOT / '3rds/nx789j-hakios-ios26/patches/xnu-12377/added/EXTERNAL_HEADERS/TrustCache/RawTypes.h'
WRITER = ROOT / 'scripts/make-nx769j-gpu-addon.py'
JUDGE = ROOT / 'scripts/nx769j-metal-trust-cache.py'

FIELD = re.compile(r'^[ \t]*(uint8_t|uint32_t|uint64_t)\s+(\w+)(\[[^\]]*\])?;', re.M)
STRUCT = re.compile(r'typedef struct _(\w+) \{(.*?)\} __attribute__', re.S)


def constants(text):
    table = {}
    for name, value in re.findall(r'^#define\s+(\w+)\s+(\w+)', text, re.M):
        table[name] = value
    return table


def field_size(kind, array, names):
    if array:
        inner = array.strip('[]')
        if inner == '0':
            return None
        # A size macro can point at another size macro: resolve by following the names.
        seen = set()
        while inner in names and inner not in seen:
            seen.add(inner)
            inner = names[inner]
        try:
            return int(inner)
        except ValueError:
            return None
    return {'uint8_t': 1, 'uint32_t': 4, 'uint64_t': 8}[kind]


def structs(text, hash_size=20):
    names = constants(text)
    # The hash size macro lives in corecrypto, which is not in this tree; 20 is the cdhash width that
    # codesign prints and that the writer stores, so it is supplied rather than guessed.
    unresolved = sorted(name for name, value in names.items() if name.startswith('CCSHA') and not value.isdigit())
    names.setdefault('CCSHA1_OUTPUT_SIZE', str(hash_size))
    for name in unresolved:
        names[name] = str(hash_size)
    found = {}
    for name, body in STRUCT.findall(text):
        total = 0
        fields = []
        for kind, field, array in FIELD.findall(body):
            size = field_size(kind, array, names)
            if size is None:
                continue
            fields.append((field, size))
            total += size
        found[name] = (total, fields)
    return found


ARRAY_ENTRY = re.compile(r'typedef\s+uint8_t\s+TrustCacheEntry(\d+)_t\[(\w+)\];')


def header_sizes(text, hash_size=20):
    found = structs(text, hash_size)
    # Version 0 is a bare array typedef rather than a struct, and it still has a size.
    names = constants(text)
    names.setdefault('CCSHA1_OUTPUT_SIZE', str(hash_size))
    arrays = {
        int(version): int(names.get(name, name)) if names.get(name, name).isdigit() else hash_size
        for version, name in ARRAY_ENTRY.findall(text)
    }
    sizes = {}
    for name, (total, fields) in found.items():
        match = re.match(r'TrustCacheEntry(\d+)$', name)
        if match:
            sizes[int(match.group(1))] = total
    sizes.update(arrays)
    modules = {name: total for name, (total, _) in found.items() if name.startswith('TrustCacheModule')}
    # The base struct is only the version word; the numbered ones are the real headers.
    numbered = {int(m.group(1)): total for name, total in modules.items()
                for m in [re.match(r'TrustCacheModule(\d+)$', name)] if m}
    return sizes, numbered


def judge_table(text):
    match = re.search(r'ENTRY\s*=\s*\{([^}]+)\}', text)
    if not match:
        return {}
    return {int(k): int(v) for k, v in re.findall(r'(\d+)\s*:\s*(\d+)', match.group(1))}


def writer_record(text):
    """The version the writer stamps and the tail it appends to each digest."""
    version = re.search(r"struct\.pack\('<I16sI',\s*(\d+),", text)
    tail = re.search(r'bytes\(\[([^\]]+)\]\)\s+for h in hashes', text)
    if not version or not tail:
        return None, None
    return int(version.group(1)), len([p for p in tail.group(1).split(',') if p.strip()])


def judge(header_text, writer_text, judge_text, digest):
    sizes, module = header_sizes(header_text)
    rows = []
    rows.append(('the header defines entry sizes', bool(sizes) and all(v is not None for v in sizes.values()), sizes))
    rows.append(('every judged version is in the header',
                 all(v in sizes for v in judge_table(judge_text)),
                 'header: %s' % sorted(sizes)))
    writer_version = writer_record(writer_text)[0]
    rows.append(('the header module header is 4 + uuid + 4',
                 module.get(writer_version) == 24,
                 'v%s: %s' % (writer_version, module.get(writer_version))))
    table = judge_table(judge_text)
    rows.append(('the judge table is read', bool(table), table))
    wrong = [v for v in table if sizes.get(v) is not None and sizes[v] != table[v]]
    rows.append(('the judge table matches the header', not wrong,
                 'wrong: %s' % ', '.join('v%d judge %d header %s' % (v, table[v], sizes.get(v)) for v in wrong) if wrong else 'all versions agree'))
    version, tail = writer_record(writer_text)
    rows.append(('the writer stamps a version', version in sizes, version))
    rows.append(('the writer tail completes the header record',
                 version is not None and tail is not None and digest + tail == sizes.get(version),
                 'digest %s + tail %s vs header v%s %s' % (digest, tail, version, sizes.get(version))))
    return rows


SIBLING = ROOT / '3rds/nx789j-hakios-ios26/scripts/userland/mk_commcenter_bb.py'
HASH_CONSTANT = re.compile(r'^CS_HASHTYPE_SHA256\s*=\s*(\d+)$', re.M)
CDHASH_CONSTANT = re.compile(r'^CS_CDHASH_LEN\s*=\s*(\d+)$', re.M)
WRITER_HASH = re.compile(r'bytes\(\[(\d+),')


def writer_hash_type(text):
    match = WRITER_HASH.search(text)
    return int(match.group(1)) if match else None


def sibling_facts(text):
    """The hash type and cdhash width a sibling port writes into a version 1 module."""
    hash_type = HASH_CONSTANT.search(text)
    width = CDHASH_CONSTANT.search(text)
    return (int(hash_type.group(1)) if hash_type else None,
            int(width.group(1)) if width else None)


def external_rows(writer_text, sibling_text, digest, header_entry):
    """The hash type is a number nothing here defines, so it is checked against a port that boots."""
    rows = []
    sibling_hash, sibling_width = sibling_facts(sibling_text)
    stamped = writer_hash_type(writer_text)
    rows.append(('a sibling port names the hash type', sibling_hash is not None,
                 'CS_HASHTYPE_SHA256 = %s, CS_CDHASH_LEN = %s' % (sibling_hash, sibling_width)))
    rows.append(('the writer stamps that hash type', stamped == sibling_hash,
                 'writer %s vs sibling %s' % (stamped, sibling_hash)))
    rows.append(('the digest width agrees across ports', sibling_width == digest,
                 'sibling %s vs writer %s' % (sibling_width, digest)))
    if sibling_width is not None and 1 in header_entry:
        rows.append(('the sibling v1 record matches the header',
                     header_entry[1] == sibling_width + 2,
                     'header v1 %s vs sibling %s + 2' % (header_entry[1], sibling_width)))
    return rows

SAMPLE = '#define kTCEntryHashSize CCSHA1_OUTPUT_SIZE\n#define CCSHA1_OUTPUT_SIZE 20\n#define kUUIDSize 16\n' + (
    'typedef struct _TrustCacheEntry2 {\n    uint8_t CDHash[kTCEntryHashSize];\n    uint8_t hashType;\n'
    '    uint8_t flags;\n    uint8_t constraintCategory;\n    uint8_t reserved0;\n} __attribute__((packed)) X;\n'
    'typedef struct _TrustCacheModule2 {\n    uint32_t version;\n    uint8_t uuid[kUUIDSize];\n'
    '    uint32_t numEntries;\n    uint8_t entries[0];\n} __attribute__((packed)) Y;\n')


def selftest():
    sizes, module = header_sizes(SAMPLE)
    assert sizes == {2: 24}, sizes
    assert module == {2: 24}, module
    rows = judge(SAMPLE, 'hashes = 1\nstruct.pack(\'<I16sI\', 2, ident, n) + bytes([2, 0, 0, 0]) for h in hashes',
                 'ENTRY = {2: 24}', 20)
    assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]
    # A table that names a version the header never defined cannot be checked and says so.
    rows = judge(SAMPLE, 'struct.pack(\'<I16sI\', 2, ident, n) + bytes([2, 0, 0, 0]) for h in hashes',
                 'ENTRY = {2: 24, 5: 30}', 20)
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['every judged version is in the header'], failed
    # A writer that appends three bytes does not complete a version 2 record.
    rows = judge(SAMPLE, 'struct.pack(\'<I16sI\', 2, ident, n) + bytes([2, 0, 0]) for h in hashes',
                 'ENTRY = {2: 24}', 20)
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['the writer tail completes the header record'], failed
    # And a table entry that disagrees with the header is named, with both numbers.
    rows = judge(SAMPLE, 'struct.pack(\'<I16sI\', 2, ident, n) + bytes([2, 0, 0, 0]) for h in hashes',
                 'ENTRY = {2: 26}', 20)
    detail = [row[2] for row in rows if row[0].startswith('the judge table matches')][0]
    assert '26' in detail and 'v2' in detail, detail
    # The hash type is not defined in this tree, so it is checked against a port that boots.
    sibling = 'CS_HASHTYPE_SHA256 = 2\nCS_CDHASH_LEN = 20\n'
    writer = "bytes([2, 0, 0, 0]) for h in hashes"
    rows = external_rows(writer, sibling, 20, {1: 22})
    assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]
    rows = external_rows("bytes([3, 0, 0, 0]) for h in hashes", sibling, 20, {1: 22})
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['the writer stamps that hash type'], failed
    rows = external_rows(writer, 'CS_HASHTYPE_SHA256 = 2\nCS_CDHASH_LEN = 32\n', 20, {1: 22})
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['the digest width agrees across ports', 'the sibling v1 record matches the header'], failed
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    header_text = Path(HEADER).read_text(encoding='utf-8', errors='replace')
    # A size macro can be defined in another header of the same tree, so bring the whole tree in.
    for other in sorted(Path(HEADER).parent.parent.rglob('*.h')):
        if other != Path(HEADER):
            header_text += chr(10) + other.read_text(encoding='utf-8', errors='replace')
    sizes, module = header_sizes(header_text)
    print('header entry sizes: %s, module header: %s' % (sizes, module))
    rows = judge(header_text,
                 Path(WRITER).read_text(encoding='utf-8', errors='replace'),
                 Path(JUDGE).read_text(encoding='utf-8', errors='replace'), 20)
    rows += external_rows(Path(WRITER).read_text(encoding='utf-8', errors='replace'),
                          Path(SIBLING).read_text(encoding='utf-8', errors='replace') if Path(SIBLING).exists() else '',
                          20, sizes)
    gaps = 0
    for check, ok, detail in rows:
        print('%-42s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
        gaps += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
