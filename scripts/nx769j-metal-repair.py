"""Drop module-header blocks that the import spliced in more than once.

A patch series that creates the same path three times gives the file the same header three times,
and an inner doc comment after an item is a compile error, not a style problem. Keeping the first
block and removing later identical ones is a mechanical repair, so it is a tool with a selftest
rather than an edit somebody has to believe.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def header_block(lines):
    """The inner-doc block at the top of the file, or empty when there is none."""
    start = None
    for index, line in enumerate(lines):
        if line.startswith('//!'):
            start = index
            break
    if start is None:
        return []
    end = start
    while end < len(lines) and lines[end].startswith('//!'):
        end += 1
    return lines[start:end]


def repair(text):
    """Return (new text, blocks removed)."""
    lines = text.splitlines()
    block = header_block(lines)
    if not block:
        return text, 0
    kept = list(lines)
    removed = 0
    index = 0
    first = True
    while index < len(kept):
        if kept[index:index + len(block)] == block:
            if first:
                first = False
                index += len(block)
            else:
                del kept[index:index + len(block)]
                removed += 1
        else:
            index += 1
    return chr(10).join(kept) + chr(10), removed


def selftest():
    block = ['//! one', '//! two']
    body = ['', 'pub fn a() {}']
    text = chr(10).join(block + body + block + body + block + body) + chr(10)
    fixed, removed = repair(text)
    assert removed == 2, removed
    assert fixed.count('//! one') == 1, fixed
    assert fixed.count('pub fn a() {}') == 3, fixed
    clean = chr(10).join(['pub fn a() {}']) + chr(10)
    assert repair(clean) == (clean, 0)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--file')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if not args.file:
        print('need --file')
        return 2
    path = Path(args.file)
    text = path.read_text(encoding='utf-8')
    fixed, removed = repair(text)
    if removed:
        path.write_text(fixed, encoding='utf-8')
    print('%s: %d duplicate header block(s) removed' % (path.name, removed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))


def segments(lines, marker):
    """Split at each marker, moving the comment block above it into that segment."""
    starts = [i for i, line in enumerate(lines) if line.startswith(marker)]
    bounds = []
    for start in starts:
        head = start
        while head > 0 and (lines[head - 1].startswith('//!')
                            or lines[head - 1].startswith('//')
                            or lines[head - 1].strip() == ''):
            head -= 1
        bounds.append(head)
    bounds.append(len(lines))
    return [lines[bounds[i]:bounds[i + 1]] for i in range(len(starts))]


def keep_longest(path, marker):
    """Replace a file with its longest copy of the same module."""
    lines = Path(path).read_text(encoding='utf-8').splitlines()
    parts = segments(lines, marker)
    if len(parts) < 2:
        return len(parts), 0
    best = max(range(len(parts)), key=lambda index: len(parts[index]))
    kept = parts[best]
    Path(path).write_text(chr(10).join(kept) + chr(10), encoding='utf-8')
    return len(parts), len(kept)
