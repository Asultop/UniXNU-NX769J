#!/usr/bin/env python3
"""Check that every input the build script pins is either enforced or recorded.

The header names a revision for each input and the body checks existence. Those are different promises:
an input can be present at a revision other than the one the header names, and the build then produces
its output from a tree nobody wrote down. This reads the script and says, per input, which promise is
actually kept.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = ROOT / 'scripts/build-nx769j-metal.sh'
PIN = re.compile(r'^#\s+(\S*(?:gpu-user|mesa)[^ ]*)\s+(.*?)\bat ([0-9a-f]{40})\s*$')
NEED = re.compile(r'"([$][CU]/[^"]+)"')


def split(text):
    lines = text.splitlines()
    at = next((i for i, line in enumerate(lines) if line.startswith('set -euo')), len(lines))
    return lines[:at], '\n'.join(lines[at:])


def header_pins(head):
    pins = []
    for line in head:
        match = PIN.match(line.strip())
        if match:
            pins.append(match.groups())
    return pins


def needs(body):
    if 'for need in' not in body or 'done' not in body:
        return []
    block = body[body.index('for need in'):body.index('done')]
    return NEED.findall(block)


def provenance(body):
    return 'PROVENANCE' in body, body.find('mv "$PROV"') > body.find('rm -rf "$OUT"')


def judge(text):
    head, body = split(text)
    rows = []
    pins = header_pins(head)
    rows.append(('the header pins at least one input', len(pins) > 0, '%d pin(s)' % len(pins)))
    for path, described, sha in pins:
        enforced = sha in body
        rows.append(('pin %s is enforced' % path.split('/')[-1], enforced,
                     sha[:12] + (' checked in the body' if enforced else ' named in the header only')))
    declared, placed = provenance(body)
    rows.append(('the build records what it used', declared, 'writes PROVENANCE' if declared else 'no record'))
    rows.append(('the record survives the output reset', placed,
                 'written after the reset' if placed else 'written before it is deleted'))
    checked = needs(body)
    covered = [path for path, _described, _sha in pins
               if not any(path.rstrip('/').split('/')[-1] in need for need in checked)]
    rows.append(('every pinned input is one the build reads', not covered,
                 'all %d pinned input(s) appear in the input list' % len(pins) if not covered
                 else 'pinned but never read: %s' % ', '.join(covered)))
    writes = '>> "$PROV"' in body
    rows.append(('the recording loop writes into the record', writes,
                 'redirects into the record' if writes else 'iterates but writes nothing'))
    return rows


def selftest():
    sha_a = 'a' * 40
    sha_b = 'b' * 40
    good = '\n'.join([
        '#!/bin/bash',
        '#   .cache/gpu-user/nativemetal   git archive of x at ' + sha_a,
        '#   .cache/gpu-user/metal2vulkan  y at ' + sha_b,
        'set -euo pipefail',
        'PROV=$(mktemp)',
        'for need in "$C/nativemetal" "$C/metal2vulkan/.git"; do',
        '  [ -e "$need" ] || exit 2',
        '  printf x >> "$PROV"',
        'done',
        'rm -rf "$OUT"; mkdir -p "$B/gen"',
        'mv "$PROV" "$OUT/PROVENANCE"',
        '[ "$(git -C "$C/metal2vulkan" rev-parse HEAD)" = ' + sha_b + ' ] || exit 3',
    ])
    rows = judge(good)
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['pin nativemetal is enforced'], failed

    # Recorded, but written into the directory the next line deletes.
    misplaced = good.replace('rm -rf "$OUT"; mkdir -p "$B/gen"',
                             'mv "$PROV" "$OUT/PROVENANCE"' + '\n' + 'rm -rf "$OUT"')
    rows = judge(misplaced)
    assert not dict((name, ok) for name, ok, _ in rows)['the record survives the output reset'], rows

    # A loop that walks the inputs but writes nothing into the record.
    partial = good.replace('  printf x >> "$PROV"', '  true')
    rows = judge(partial)
    assert not dict((name, ok) for name, ok, _ in rows)['the recording loop writes into the record'], rows

    # And a pin that names an input the build never reads, which documents nothing.
    orphan = good.replace('.cache/gpu-user/nativemetal', '.cache/gpu-user/somewhere')
    rows = judge(orphan)
    assert not dict((name, ok) for name, ok, _ in rows)['every pinned input is one the build reads'], rows

    # And a script with no pins at all is reported rather than passing quietly.
    assert not judge('set -euo pipefail' + '\n' + 'rm -rf "$OUT"')[0][1]
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = judge(Path(SCRIPT).read_text(encoding='utf-8', errors='replace'))
    for check, ok, detail in rows:
        print('%-46s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
    failed = sum(0 if ok else 1 for _, ok, _ in rows)
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
