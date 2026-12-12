#!/usr/bin/env python3
"""Compare the shipped CP protect table with a730_protect in the pinned catalog.

Linux a6xx_set_cp_protect writes the final span at count_max - 1 after
the loop. The generated component table is sparse: omit slots 45 and 46
but retain the last span at 47. Check every value as well as its index.

Usage: nx769j-cp-protect.py --header PATH/NativeAdrenoA740HwInit.h | --selftest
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


def expected(pinned):
    if not pinned or len(pinned) != SPAN or [i for i, v in pinned if v is None] != [45, 46]:
        raise ValueError('Unexpected a730_protect_regs layout')
    result = []
    for index, span in pinned:
        if span is None:
            continue
        kind, start, length = span
        if kind not in ('NORDWR', 'RDONLY') or start > 0x3ffff or length > 0x3fff:
            raise ValueError(f'Invalid catalog span {index}')
        # Linux a6xx_gpu.h: A6XX_PROTECT_NORDWR / A6XX_PROTECT_RDONLY.
        result.append((index, ((kind == 'NORDWR') << 31) | (length << 18) | start))
    return result


def check_header(text, wanted):
    table = re.search(r'NativeAdrenoA740Protect\[\]\[2\]\s*=\s*\{(.*?)\};', text, re.S)
    count = re.search(r'#define\s+NATIVE_ADRENO_A740_PROTECT_COUNT\s+(\d+)', text)
    if not table or not count or int(count[1]) != len(wanted):
        raise ValueError('Missing sparse table or incorrect component count')
    rows = [s.strip() for s in table[1].splitlines() if s.strip()]
    if len(rows) != len(wanted):
        raise ValueError('Unexpected number of CP protect rows')
    for row, (index, value) in zip(rows, wanted):
        entry = re.fullmatch(r'\{\s*(\d+)\s*,\s*(0x[0-9a-fA-F]+)\s*\},?', row)
        if not entry or (int(entry[1]), int(entry[2], 16)) != (index, value):
            raise ValueError(f'Expected CP protect slot {index} = {value:#010x}, got {row}')


def selftest():
    pinned = [(i, ('RDONLY', i, 1)) for i in range(45)]
    pinned.extend([(45, None), (46, None), (47, ('NORDWR', 0x1f8c0, 0))])
    wanted = expected(pinned)
    assert wanted[0] == (0, 0x40000) and wanted[-1] == (47, 0x8001f8c0)
    header = 'NativeAdrenoA740Protect[][2]={\n' + ''.join(
        '{%d,%#x},\n' % row for row in wanted) + '};\n#define NATIVE_ADRENO_A740_PROTECT_COUNT 46'
    check_header(header, wanted)
    for error in ('', '{45,0x8001f8c0},', '{44,0x8001f8c0},', '{47,0x1f8c0},'):
        try:
            check_header(header.replace('{47,0x8001f8c0},', error), wanted)
        except ValueError:
            continue
        raise AssertionError(f'Accepted invalid tail: {error}')
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    cli.add_argument('--header', type=Path, help='generated Adreno740 component header')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    try:
        wanted = expected(catalog_entries(CATALOG))
        if args.header:
            check_header(args.header.read_text(), wanted)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f'catalog: {len(wanted)} spans, skip 45 and 46, final slot 47 = {wanted[-1][1]:#010x}')
    print('component header matches' if args.header else 'catalog only; use --header to check the component')
    return 0


if __name__ == '__main__':
    sys.exit(main())
