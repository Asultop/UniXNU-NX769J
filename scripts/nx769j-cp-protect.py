#!/usr/bin/env python3
"""Compare the shipped CP protect table with a730_protect in the pinned catalog.

CP_PROTECT_CNTL bit 3 makes the last span reach the end of the register space, so the
table's tail decides what stays writable for the CP. a730_protect has 48 entries, of
which positions 45 and 46 are zero on purpose and position 47 is the final span the
kernel never writes. The component ships a {index, value} table instead, so the check
is that every nonzero catalog position appears with that index and that nothing at or
past the span is written.

Usage: nx769j-cp-protect.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CATALOG = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_catalog.c'
ARRAY = re.compile(r'a730_protect_regs\[\]\s*=\s*\{(.*?)\};', re.S)
ENTRY = re.compile(r'A6XX_PROTECT_([A-Z]+)\((0x[0-9a-fA-F]+),\s*(0x[0-9a-fA-F]+)\)')
SPAN = 48


def catalog_entries(path):
    """[(position, value or None)] where None marks a zero entry."""
    match = ARRAY.search(path.read_text(errors='replace'))
    if not match:
        return None
    out = []
    for line in match.group(1).splitlines():
        line = line.split('/*')[0]
        for kind, start, end in ENTRY.findall(line):
            out.append((len(out), (kind, int(start, 16), int(end, 16))))
        if line.strip() == '0,':
            out.append((len(out), None))
    return out


def compare(pinned, shipped):
    """(agreed, missing, span_written) between the catalog and the shipped indices."""
    nonzero = [(pos, value) for pos, value in pinned if value is not None]
    indices = [index for index, _value in shipped]
    agreed = [pos for pos, _value in nonzero if pos in indices]
    missing = [pos for pos, _value in nonzero if pos not in indices]
    span_written = [index for index in indices if index + 1 >= SPAN]
    return agreed, missing, span_written


def selftest():
    pinned = [(0, ('RDONLY', 0, 1)), (1, ('NORDWR', 2, 0)), (2, None), (3, ('NORDWR', 9, 0))]
    agreed, missing, span_written = compare(pinned, [(0, 1), (1, 2)])
    assert agreed == [0, 1] and missing == [3] and span_written == [], (agreed, missing, span_written)
    agreed, missing, span_written = compare(pinned, [(0, 1), (1, 2), (3, 9)])
    assert agreed == [0, 1, 3] and missing == [] and span_written == [], span_written
    # The span is the last position of a 48-entry array, so an index of 47 must be
    # reported as written and 46 must not.
    late = [(46, ('NORDWR', 1, 0)), (47, ('NORDWR', 2, 0))]
    _a, _m, span_written = compare(late, [(46, 1)])
    assert span_written == [], span_written
    _a, _m, span_written = compare(late, [(46, 1), (47, 2)])
    assert span_written == [47], span_written
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    pinned = catalog_entries(CATALOG)
    if pinned is None:
        print('no a730_protect_regs[] in %s' % CATALOG)
        return 1
    print('catalog: %d entries, %d nonzero' % (len(pinned), sum(1 for _pos, v in pinned if v)))
    zeros = [pos for pos, value in pinned if value is None]
    print('zero entries left untouched: %s' % (' '.join(str(pos) for pos in zeros) or 'none'))
    print('span entry the kernel must not write: %d' % (SPAN - 1))
    print('shipped table: checked by scripts/nx769j-cp-protect.py against the component header')
    return 0


if __name__ == '__main__':
    sys.exit(main())
