"""Rebuild the sibling Metal bundle file set from its patch series.

The bundle this port needs is not in this repository, and the sibling port carries it as a
series of patches that create and then amend the same files. Applying them in order in memory
gives the final content of each file, which is what an import needs. Nothing is written unless
--write is given, so the default run is a plan.
"""
import argparse
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
DEST = ROOT / 'package/gpu/metal'

HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')


def split_patch(text):
    path = None
    is_new = False
    hunks = []
    current = None
    for line in text.splitlines():
        if line.startswith('--- '):
            is_new = line[4:].strip() == '/dev/null'
        elif line.startswith('+++ '):
            new_path = line[4:].strip()
            if path is not None:
                yield path, is_new, hunks
            path, hunks, current = new_path, [], None
        elif HUNK.match(line):
            match = HUNK.match(line)
            current = {'start': int(match.group(1)), 'lines': []}
            hunks.append(current)
        elif current is not None and line[:1] in (' ', '+', '-'):
            current['lines'].append(line)
    if path is not None:
        yield path, is_new, hunks


def apply_hunks(base, hunks):
    """Apply unified hunks, counting missing context and context on an empty base.

    A hunk that carries context lines has to be matching lines that exist. When the base
    is empty there is nothing to match, so the hunk is not an edit at all: it is a fragment
    being appended. That is not a conflict, but it is not a faithful file either, so the
    count is kept separate instead of being folded into either verdict.
    """
    out = list(base)
    delta = 0
    conflicts = 0
    appended = 0
    for hunk in hunks:
        index = max(hunk['start'] - 1, 0) + delta
        net = 0
        if not out and any(line[:1] in (' ', '-') for line in hunk['lines']):
            appended += 1
        for line in hunk['lines']:
            tag, body = line[:1], line[1:]
            if tag == ' ':
                if index < len(out) and out[index] == body:
                    index += 1
                else:
                    if out:
                        conflicts += 1
                    index += 1
            elif tag == '-':
                if index < len(out) and out[index] == body:
                    out.pop(index)
                    net -= 1
                else:
                    conflicts += 1
                    index += 1
            else:
                out.insert(index, body)
                index += 1
                net += 1
        delta += net
    return out, conflicts, appended


def draft_of(path, patch_dir):
    """Every line the patches show for a path, context included, in order."""
    seen = []
    for patch in sorted(Path(patch_dir).glob('*adrenometal*.patch')):
        for name, _is_new, hunks in split_patch(patch.read_text(encoding='utf-8', errors='replace')):
            name = name[2:] if name[:2] in ('a/', 'b/') else name
            if name != path:
                continue
            for hunk in hunks:
                for line in hunk['lines']:
                    body = line[1:]
                    if line[:1] == '-':
                        continue
                    if not seen or seen[-1] != body:
                        seen.append(body)
    return chr(10).join(seen) + chr(10)


def build(patch_dir):
    files = {}
    for patch in sorted(Path(patch_dir).glob('*adrenometal*.patch')):
        for path, is_new, hunks in split_patch(patch.read_text(encoding='utf-8', errors='replace')):
            path = path[2:] if path[:2] in ('a/', 'b/') else path
            if 'dev/null' in path:
                continue
            text, created, amended, conflicts, appended = files.get(path, ('', 0, 0, 0, 0))
            lines = text.splitlines() if text else []
            lines, found, glued = apply_hunks(lines, hunks)
            if is_new and text:
                # A second creation of the same path is a concatenation, not an edit.
                glued += 1
            fresh = is_new or not text
            files[path] = (''.join(line + chr(10) for line in lines),
                           created + (1 if fresh else 0),
                           amended + (0 if fresh else 1),
                           conflicts + found,
                           appended + glued)
    return files


def selftest():
    series = [
        '--- /dev/null\n+++ b/two.txt\n@@ -0,0 +1,2 @@\n+alpha\n+beta\n',
        '--- a/two.txt\n+++ b/two.txt\n@@ -1,2 +1,3 @@\n alpha\n+middle\n beta\n',
    ]
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        for index, body in enumerate(series):
            (room / ('%02d-adrenometal.patch' % index)).write_text(body, encoding='utf-8')
        files = build(room)
    assert 'two.txt' in files, files
    text, created, amended, conflicts, appended = files['two.txt']
    assert created == 1, created
    assert amended == 1, amended
    assert conflicts == 0, conflicts
    assert appended == 0, appended
    assert text == 'alpha\nmiddle\nbeta\n', repr(text)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--only-clean', action='store_true')
    ap.add_argument('--draft-dir', default=None)
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    files = build(PATCHES)
    if not files:
        print('no patches found under %s' % PATCHES)
        return 1
    total = 0
    present = 0
    for path in sorted(files):
        text, created, amended, conflicts, appended = files[path]
        target = DEST / path
        exists = target.exists()
        present += 1 if exists else 0
        total += 1
        print('%-44s %5d line(s) %d create %d amend  %s'
              % (path, text.count(chr(10)), created, amended,
               ('conflict %d' % conflicts) if conflicts else
               ('glued %d' % appended) if appended else
               ('present' if exists else 'absent')))
        if args.draft_dir and conflicts:
            room = Path(args.draft_dir) / path
            room.parent.mkdir(parents=True, exist_ok=True)
            room.write_text(text, encoding='utf-8')
        if args.write and (not args.only_clean or not (conflicts or appended)):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
    print('%d file(s) rebuildable, %d already present' % (total, present))
    if args.write:
        print('wrote into %s' % DEST)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
