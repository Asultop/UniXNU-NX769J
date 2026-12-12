"""Name every frontend symbol the patches mention and say which are declared here.

The frontend header cannot be recovered whole, because its base lives outside this repository.
What is recoverable is the list of symbols the bundle needs: every native_bridge_metal_ name in
the sibling patches, and for each one whether a declaration exists in the headers this repository
has. A guessed signature is worse than a missing one, so this reports and never writes.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
HEADERS = ROOT / 'package/gpu/metal'

SYMBOL = re.compile(r'\bnative_bridge_metal_[a-z_0-9]+\b')


def mentioned(patch_dir):
    """symbol -> number of patch lines that use it."""
    counts = {}
    for patch in sorted(Path(patch_dir).glob('*adrenometal*.patch')):
        for line in patch.read_text(encoding='utf-8', errors='replace').splitlines():
            if line[:1] == '-':
                continue
            for name in SYMBOL.findall(line):
                counts[name] = counts.get(name, 0) + 1
    return counts


def declared(header_dir):
    """symbol -> file that declares it, as name followed by an open parenthesis."""
    found = {}
    for path in sorted(Path(header_dir).rglob('*.h')):
        text = path.read_text(encoding='utf-8', errors='replace')
        for name in set(SYMBOL.findall(text)):
            if re.search(r'\b' + re.escape(name) + r'\s*\([^;{]*\)\s*;', text, re.S):
                found.setdefault(name, []).append(path.name)
    return found


def report(patch_dir, header_dir):
    counts = mentioned(patch_dir)
    have = declared(header_dir)
    rows = []
    for name in sorted(counts, key=lambda key: (-counts[key], key)):
        rows.append((name, counts[name], have.get(name, [])))
    return rows


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        patches = room / 'patches'
        headers = room / 'headers'
        patches.mkdir()
        headers.mkdir()
        (patches / 'a-adrenometal.patch').write_text(
            '+void native_bridge_metal_alpha(int);' + chr(10) +
            '+void native_bridge_metal_beta(int);' + chr(10) +
            ' context native_bridge_metal_alpha(2);' + chr(10) +
            '-old native_bridge_metal_gone(3);' + chr(10),
            encoding='utf-8')
        (headers / 'x.h').write_text('void native_bridge_metal_alpha(int a);' + chr(10), encoding='utf-8')
        rows = report(patches, headers)
        names = [row[0] for row in rows]
        assert names == ['native_bridge_metal_alpha', 'native_bridge_metal_beta'], names
        assert rows[0][1] == 2, rows
        assert rows[0][2] == ['x.h'], rows
        assert rows[1][2] == [], rows
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = report(PATCHES, HEADERS)
    missing = 0
    for name, count, files in rows:
        where = ', '.join(files) if files else 'undeclared'
        missing += 0 if files else 1
        print('%-40s %3d use(s)  %s' % (name, count, where))
    print('%d symbol(s), %d undeclared' % (len(rows), missing))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
