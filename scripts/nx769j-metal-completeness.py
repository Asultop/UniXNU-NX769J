"""Score a rebuilt file on whether it is a file, rather than how few lines conflicted.

Conflict counts track how many times a patch series touched a file, not how much survived. A four-line
header that was rewritten twenty-one times scores badly on both counts and is a fragment either way.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'

OPENS = {'{': '}', '(': ')', '[': ']'}
STARTS = re.compile(r'^(#ifndef|#include|#pragma|#define|//|/\*|use |pub |mod |extern |#\[|namespace |@|template|typedef|struct |class |define |;|target |source_filename)')


def strip_line_comments(text):
    return '\n'.join(re.sub(r'//.*$', '', line) for line in text.splitlines())


def balance(text):
    """(net, went negative at some prefix) for the bracket characters."""
    depth = 0
    went_negative = False
    for character in strip_line_comments(text):
        if character in OPENS:
            depth += 1
        elif character in '})]':
            depth -= 1
            if depth < 0:
                went_negative = True
    return depth, went_negative


def duplicate_run(lines):
    """Longest run of identical consecutive non-empty lines."""
    longest = 0
    run = 1
    previous = None
    for line in lines:
        stripped = line.strip()
        if stripped and stripped == previous:
            run += 1
        else:
            run = 1
        previous = stripped if stripped else None
        longest = max(longest, run)
    return longest


PROTOTYPE = re.compile(r'^\s*(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b([A-Za-z_]\w*)\s*\([^;{]*\)\s*;', re.M)
FUNCTION = re.compile(r'^\s*(?:pub\s+)?(?:const\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)', re.M)
IMPL = re.compile(r'^\s*impl(?:<[^>]*>)?\s+([A-Za-z_]\w*)', re.M)


def duplicates(text):
    """Names declared more than once, which a file rebuilt from several revisions produces.

    Only declarations count. A call is not a declaration, and a name that appears in the module and in
    its tests is one declaration used twice.
    """
    seen = {}
    for pattern in (PROTOTYPE, FUNCTION, IMPL):
        for name in pattern.findall(text):
            seen[name] = seen.get(name, 0) + 1
    return {name: count for name, count in seen.items() if count > 1}


def score(text):
    lines = text.splitlines()
    body = [line for line in lines if line.strip()]
    if not body:
        return {'starts': False, 'closes': False, 'balanced': False, 'repeats': False}
    net, went_negative = balance(text)
    return {
        'starts': bool(STARTS.match(body[0])),
        'closes': bool(re.search(r'([;}\)\]]|\*/|#endif)$', body[-1].rstrip())) and net == 0,
        'balanced': net == 0 and not went_negative,
        'repeats': duplicate_run(lines) < 3,
        'distinct': not duplicates(text),
    }


def is_code(name):
    return Path(name).suffix in {'.rs', '.h', '.mm', '.cpp', '.c', '.ll'}


def verdict(parts, name):
    if not is_code(name):
        return 'not code'
    return 'importable' if all(parts.values()) else 'fragment'


def selftest():
    complete = '#ifndef A_H\n#define A_H\nvoid f(void);\n#endif\n'
    assert verdict(score(complete), 'A.h') == 'importable', score(complete)
    assert verdict(score('diff --git a/x b/x\n+line\n'), 'p.patch') == 'not code'
    rust = '//! module\nuse core::fmt;\npub fn f() {}\n'
    assert verdict(score(rust), 'a.rs') == 'importable', score(rust)
    assert verdict(score('; ModuleID = x\ndefine void @f() {\n  ret void\n}\n'), 'a.ll') == 'importable'
    fragment = '        let last = chunks.len() - 1;\n    }\n'
    parts = score(fragment)
    assert verdict(parts, 'b.rs') == 'fragment' and not parts['balanced'], parts
    # The four identical lines the real tree produced: balanced and closing, but not a file.
    copies = ('    if (access(path, R_OK) != 0) snprintf(path, size, "%s", p);\n' * 4)
    parts = score(copies)
    assert not parts['repeats'] and not parts['starts'], parts
    assert verdict(score(''), 'c.rs') == 'fragment'
    assert duplicate_run(['a', 'a', 'a', 'b']) == 3
    # Two revisions of a header in one file: each call is legal C on its own, together they are not a file.
    twice = '#ifndef A_H\n#define A_H\nvoid f(void);\nvoid f(void *extra);\n#endif\n'
    assert duplicates(twice) == {'f': 2}, duplicates(twice)
    assert verdict(score(twice), 'A.h') == 'fragment', score(twice)
    assert duplicates(complete) == {}
    # A call is not a declaration: this is one function used twice and must not be flagged.
    used = 'fn f() {}\nfn g() { f(); f(); }\n'
    assert duplicates(used) == {}, duplicates(used)
    assert duplicates('Err(e)\nErr(e)\nnew()\nnew()\n') == {}
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    spec = importlib.util.spec_from_file_location('metal_import', HERE / 'nx769j-metal-import.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = module.build(PATCHES)
    rows = []
    for name, value in files.items():
        text, created, amended, conflicts, recoverable = value
        parts = score(text)
        rows.append((verdict(parts, name), conflicts, name, sum(parts.values()), parts))
    rows.sort(key=lambda row: (row[0] != 'importable', row[1]))
    for state, conflicts, name, points, parts in rows:
        missing = ','.join(key for key, ok in parts.items() if not ok) or '-'
        print('%-11s %4d conflict %4d/4 %-34s missing %s' % (state, conflicts, points, name, missing))
    good = sum(1 for row in rows if row[0] == 'importable')
    fragment = sum(1 for row in rows if row[0] == 'fragment')
    other = len(rows) - good - fragment
    print('%d file(s), %d importable, %d fragment(s), %d not judged' % (len(rows), good, fragment, other))
    print('structure only: an importable score says the text opens, closes and is balanced, not that')
    print('the conflicted hunks inside it were resolved correctly')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
