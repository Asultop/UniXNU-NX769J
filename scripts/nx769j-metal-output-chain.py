#!/usr/bin/env python3
"""Check that the build's output digest covers every product it writes.

The build writes products into .cache/gpu-user/out and one SHA256SUMS describing them. A product that is
missing from that file can be edited afterwards without anything noticing, and the provenance record is
the one file where that matters most: it is the claim about which inputs produced the rest.

Run with no arguments to read the script alone; pass --out DIR to also verify the sums against the files.
"""
import argparse
import hashlib
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = ROOT / 'scripts/build-nx769j-metal.sh'
MENTION = re.compile(r'\$OUT/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)')
SUMS = re.compile(r'shasum -a 256 ([^>]*?)>\s*SHA256SUMS')


def script_facts(text):
    body = text[text.index('set -euo'):]
    mentions = []
    for name in MENTION.findall(body):
        if name not in mentions:
            mentions.append(name)
    match = SUMS.search(body.replace('\\\n', ' '))
    segment = match.group(1) if match else ''
    # A product inside a run-time substitute joins the list only when it exists, and is still covered.
    optional = re.findall(r'echo ([A-Za-z0-9_.-]+)', segment)
    listed = re.sub(r'\$\([^)]*\)', ' ', segment).split()
    listed = [token for token in listed if token != '&&' and not token.startswith('-')]
    return mentions, listed + optional, bool(match)


def static_rows(text):
    mentions, listed, found = script_facts(text)
    directories = {'build', 'NativeAdrenoMetal.bundle'}
    products = [name for name in mentions if name not in directories]
    rows = [('the build writes one digest file', found, 'SHA256SUMS' if found else 'no shasum line')]
    uncovered = [name for name in products if name not in listed and not any(entry.endswith(name) for entry in listed)]
    rows.append(('every product is covered by the digest', not uncovered,
                 'all %d product(s) covered, %d entr%s in the digest' % (len(products), len(listed), 'y' if len(listed) == 1 else 'ies') if not uncovered
                 else 'not covered: %s' % ', '.join(uncovered)))
    rows.append(('both probes have a digest', {'vktest', 'mtltest'} <= set(listed),
                 'both modes install the Metal client as mtltest'))
    return rows, listed


def dynamic_rows(out, listed):
    rows = []
    out = Path(out)
    sums = out / 'SHA256SUMS'
    rows.append(('the digest file is present', sums.is_file(), str(sums)))
    if not sums.is_file():
        return rows
    recorded = {}
    for line in sums.read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) == 2:
            name = parts[1].lstrip('*')
            if name not in listed or name in recorded:
                rows.append(('unique expected product', False, name))
                continue
            recorded[name] = parts[0]
        else:
            rows.append(('valid SHA256SUMS line', False, 'malformed entry'))
    missing = set(listed) - recorded.keys()
    rows.append(('all build products are in SHA256SUMS', not missing, ', '.join(sorted(missing)) or 'complete'))
    for entry, digest in sorted(recorded.items()):
        path = out / entry
        if not path.is_file():
            rows.append(('%s exists' % entry, False, 'recorded but absent'))
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append(('%s matches its digest' % entry, actual == digest,
                     'matches' if actual == digest else 'digest differs'))
    provenance = out / 'PROVENANCE'
    rows.append(('the record is present', provenance.is_file(), str(provenance)))
    if provenance.is_file():
        lines = [line for line in provenance.read_text(encoding='utf-8').splitlines() if line.strip()]
        rows.append(('the record covers the inputs', len(lines) == 7, '%d line(s)' % len(lines)))
        rows.append(('the record is covered by the digest', 'PROVENANCE' in recorded,
                     'listed' if 'PROVENANCE' in recorded else 'not listed'))
    return rows


def selftest():
    import tempfile
    good = '\n'.join([
        'set -euo pipefail',
        'OUT=$C/out',
        'cp x "$OUT/vktest"',
        'mv "$PROV" "$OUT/PROVENANCE"',
        'BUNDLE=$OUT/NativeAdrenoMetal.bundle',
        "(cd \"$OUT\" && shasum -a 256 NativeAdrenoMetal.bundle/NativeAdrenoMetal vktest PROVENANCE \\",
        '  $( [ -e mtltest ] && echo mtltest ) > SHA256SUMS && cat SHA256SUMS)',
    ])
    rows, listed = static_rows(good)
    assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]
    assert 'PROVENANCE' in listed, listed

    # The record left out of the digest is the case this exists for.
    bad = good.replace(' vktest PROVENANCE', ' vktest')
    rows, listed = static_rows(bad)
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['every product is covered by the digest'], failed

    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        (room / 'vktest').write_bytes(b'product')
        digest = hashlib.sha256(b'product').hexdigest()
        (room / 'SHA256SUMS').write_text('%s  vktest\n' % digest, encoding='utf-8')
        (room / 'PROVENANCE').write_text('input a\n', encoding='utf-8')
        rows = dynamic_rows(room, listed)
        marks = dict((name, ok) for name, ok, _ in rows)
        assert marks['vktest matches its digest'], rows
        assert not marks['all build products are in SHA256SUMS'], rows
        assert not marks['the record is covered by the digest'], rows
        assert not marks['the record covers the inputs'], rows

        # A product edited after the build is caught by the digest and by nothing else.
        (room / 'vktest').write_bytes(b'tampered')
        rows = dynamic_rows(room, listed)
        assert not dict((name, ok) for name, ok, _ in rows)['vktest matches its digest'], rows
        (room / 'SHA256SUMS').unlink()
        rows = dynamic_rows(room, listed)
        assert not dict((name, ok) for name, ok, _ in rows)['the digest file is present'], rows
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--out', default=None)
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = Path(SCRIPT).read_text(encoding='utf-8', errors='replace')
    rows, listed = static_rows(text)
    if args.out:
        rows += dynamic_rows(args.out, listed)
    else:
        rows.append(('the output directory was inspected', False,
                     'no --out given, so only the script was read'))
    for check, ok, detail in rows:
        print('%-46s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
    failed = sum(0 if ok else 1 for _, ok, _ in rows)
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
