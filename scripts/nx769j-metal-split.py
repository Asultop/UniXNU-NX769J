"""Separate what the sibling patches still contain from what they no longer do.

The import can only rebuild a file when every hunk finds its context. For the files where that
fails, the useful question is not pass or fail but how much of the file is still recoverable: the
patch that first creates a file carries its whole body, and only the amendments that expect a base
tree lose lines. This reports both, per file, so the hand work has a number instead of a feeling.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'

from importlib.machinery import SourceFileLoader
IMPORT = SourceFileLoader('metal_import', str(HERE / 'nx769j-metal-import.py')).load_module()


def creation_only(patch_dir):
    """path -> text as of the patch that first creates it."""
    text = {}
    for patch in sorted(Path(patch_dir).glob('*adrenometal*.patch')):
        for path, is_new, hunks in IMPORT.split_patch(patch.read_text(encoding='utf-8', errors='replace')):
            path = path[2:] if path[:2] in ('a/', 'b/') else path
            if 'dev/null' in path or path in text:
                continue
            lines, _conflicts, _appended = IMPORT.apply_hunks([], hunks)
            text[path] = ''.join(line + chr(10) for line in lines)
    return text


def rows(patch_dir):
    first = creation_only(patch_dir)
    full = IMPORT.build(patch_dir)
    out = []
    for path in sorted(full):
        final_text, created, amended, conflicts, appended = full[path]
        body = first.get(path, '')
        out.append({'path': path,
                    'creation': body.count(chr(10)),
                    'final': final_text.count(chr(10)),
                    'amended': amended,
                    'conflicts': conflicts})
    return out


def selftest():
    import tempfile
    series = [
        '--- /dev/null' + chr(10) + '+++ b/two.txt' + chr(10) + '@@ -0,0 +1,2 @@' + chr(10) + '+alpha' + chr(10) + '+beta' + chr(10),
        '--- a/two.txt' + chr(10) + '+++ b/two.txt' + chr(10) + '@@ -1,2 +1,3 @@' + chr(10) + ' alpha' + chr(10) + '+middle' + chr(10) + ' beta' + chr(10),
        '--- a/two.txt' + chr(10) + '+++ b/two.txt' + chr(10) + '@@ -9,1 +9,1 @@' + chr(10) + '-gone' + chr(10) + '+other' + chr(10),
    ]
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        for index, body in enumerate(series):
            (room / ('%02d-adrenometal.patch' % index)).write_text(body, encoding='utf-8')
        table = rows(room)
    assert len(table) == 1, table
    row = table[0]
    assert row['path'] == 'two.txt', row
    assert row['creation'] == 2, row
    assert row['final'] == 4, row
    assert row['amended'] == 2, row
    assert row['conflicts'] == 1, row
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    table = rows(PATCHES)
    table.sort(key=lambda row: row['conflicts'], reverse=True)
    print('%-44s %8s %8s %8s' % ('file', 'creation', 'final', 'conflicts'))
    for row in table:
        print('%-44s %8d %8d %8d' % (row['path'], row['creation'], row['final'], row['conflicts']))
    total_creation = sum(row['creation'] for row in table)
    total_final = sum(row['final'] for row in table)
    total_conflicts = sum(row['conflicts'] for row in table)
    clean = [row for row in table if row['conflicts'] == 0]
    print('%d file(s): %d line(s) recoverable from the creating patches, %d line(s) after amendments'
          % (len(table), total_creation, total_final))
    print('%d file(s) need no hand work, %d conflict(s) remain' % (len(clean), total_conflicts))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
