"""Tie every hash width in a judge to the constant it stands for.

The previous round read a 40-hex-character cdhash as a 16-byte digest and reported a layout bug that
did not exist. The number was wrong in a place nothing checked. Two things can be checked: a hex width
that is not a whole number of bytes cannot be a digest, and a record size has to be the digest plus
whatever the version says follows it.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRUST = HERE / 'nx769j-metal-trust-cache.py'
PACKAGER = HERE / 'make-nx769j-gpu-addon.py'
HEX = re.compile(r'\[a-f0-9\]\{(\d+)\}')


def hex_widths(text):
    """Every bounded hex class in the text, as (characters, bytes, odd)."""
    rows = []
    for match in HEX.finditer(text):
        characters = int(match.group(1))
        rows.append((characters, characters // 2, characters % 2 != 0))
    return rows


def trust_facts(text):
    digest = re.search(r'^DIGEST\s*=\s*(\d+)', text, re.M)
    entry = re.search(r'^ENTRY\s*=\s*\{([^}]*)\}', text, re.M)
    table = {int(k): int(v) for k, v in re.findall(r'(\d+)\s*:\s*(\d+)', entry.group(1))} if entry else {}
    return (int(digest.group(1)) if digest else None), table


def judge(paths):
    rows = []
    for path in paths:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
        for characters, width, odd in hex_widths(text):
            rows.append((path.name, 'hex width %d characters' % characters, not odd,
                         '%d byte(s)%s' % (width, ', not a whole number' if odd else '')))
    text = TRUST.read_text(encoding='utf-8', errors='replace')
    digest, entry = trust_facts(text)
    packed = hex_widths(PACKAGER.read_text(encoding='utf-8', errors='replace'))
    rows.append(('trust-cache', 'DIGEST is stated', digest is not None, str(digest)))
    rows.append(('cross', 'the packager reads a digest the writer can store',
                 digest is not None and any(w == digest for _, w, _ in packed),
                 'writer DIGEST %s, packager widths %s' % (digest, sorted({w for _, w, _ in packed}))))
    for version, size in sorted(entry.items()):
        tail = (size - digest) if digest is not None else None
        rows.append(('trust-cache', 'version %d record is DIGEST plus its tail' % version,
                     tail == (0 if version == 1 else 4),
                     'record %d, digest %s, tail %s' % (size, digest, tail)))
    return rows


def selftest():
    assert hex_widths('CDHash=([a-f0-9]{40})') == [(40, 20, False)]
    assert hex_widths('[a-f0-9]{41}') == [(41, 20, True)]
    text = 'DIGEST = 20' + chr(10) + 'ENTRY = {1: 20, 2: 24}' + chr(10)
    assert trust_facts(text) == (20, {1: 20, 2: 24}), trust_facts(text)
    assert trust_facts('ENTRY = {}') == (None, {})

    # The reading that failed: a 40-character cdhash is 20 bytes, and a 16-byte digest contradicts it.
    digest, entry = trust_facts(TRUST.read_text(encoding='utf-8'))
    assert digest == 20, digest
    assert 16 != digest
    # Every record has to be at least one digest wide. The exact sizes are derived from the header by
    # scripts/nx769j-trust-cache-layout.py; pinning them here made this judge fail the day the table was
    # corrected, which is the opposite of what a judge is for.
    assert entry and all(size >= digest for size in entry.values()), entry

    # And the packager has to read the same width the writer stores, or the records are silently short.
    packed = sorted({w for _, w, _ in hex_widths(PACKAGER.read_text(encoding='utf-8'))})
    assert digest in packed, packed

    # A packager that read 32 hex characters would store 16-byte digests, and the writer would still be
    # writing 20: the disagreement has to be visible without running either side.
    narrower = sorted({w for _, w, _ in hex_widths("re.search(r'^CDHash=([a-f0-9]{32})$', t)")})
    assert narrower == [16] and digest not in narrower, (narrower, digest)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    me = Path(__file__).resolve()
    rows = judge([TRUST] + sorted(p for p in HERE.glob('nx769j-*.py') if p != me))
    gaps = 0
    for name, check, ok, detail in rows:
        if not ok:
            print('%-18s %-44s gap    %s' % (name, check, detail))
            gaps += 1
    hexes = sum(1 for _, check, _, _ in rows if check.startswith('hex width'))
    cross = [detail for _, check, _, detail in rows if check.startswith('the packager reads')]
    print('packager->writer: %s' % (cross[0] if cross else 'not read'))
    print('%d hex width(s) read, %d check(s), %d gap(s)' % (hexes, len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
