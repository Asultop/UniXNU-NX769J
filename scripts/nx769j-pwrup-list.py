#!/usr/bin/env python3
"""Compare the pinned power-up register list with the one the port ships.

The port hands the CP a power-up list page before CP_ME_INIT; on an a7xx CP that
page is a lock header followed by name/value pairs. The list itself comes from
adreno740 component generation, while the authority is
a7xx_pwrup_reglist_regs[] in the pinned a6xx_catalog.c. This check states both
sides so a difference is a number and a name, not a suspicion.

Usage: nx769j-pwrup-list.py [--component PATH]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CATALOG = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_catalog.c'
LIST = re.compile(r'a7xx_pwrup_reglist_regs\[\s*\]\s*=\s*\{(.*?)\};', re.S)
NAME = re.compile(r'(REG_[A-Z0-9_]+)')
SHIPPED = re.compile(r'(0x[0-9a-fA-F]{8})')


def catalog_list(path):
    text = path.read_text(errors='replace')
    match = LIST.search(text)
    if not match:
        return None
    body = match.group(1).split('/*')[0]
    return NAME.findall(body)


def shipped_list(path):
    text = path.read_text(errors='replace')
    body = text.split('NativeAdrenoA740PwrupRegs[]={', 1)
    if len(body) != 2:
        return None
    return SHIPPED.findall(body[1].split('};', 1)[0])


def compare(expected, shipped):
    out = ['catalog: %d entr%s' % (len(expected), 'y' if len(expected) == 1 else 'ies')]
    if shipped is None:
        out.append('shipped: component header not present; pass --component to compare')
    else:
        out.append('shipped: %d entr%s' % (len(shipped), 'y' if len(shipped) == 1 else 'ies'))
        if len(shipped) == len(expected):
            out.append('count matches')
        else:
            out.append('count differs by %d' % (len(expected) - len(shipped)))
    a7xx_only = [name for name in expected if name.startswith('REG_A7XX_')]
    out.append('a7xx-only entries the catalog pins: ' + (', '.join(a7xx_only) or 'none'))
    return out


def selftest():
    expected = ['REG_A6XX_A', 'REG_A6XX_B', 'REG_A7XX_C']
    rows = compare(expected, ['0x00000000', '0x00000001'])
    assert 'catalog: 3 entries' in rows[0], rows
    assert 'count differs by 1' in '\n'.join(rows), rows
    assert 'REG_A7XX_C' in '\n'.join(rows), rows
    rows = compare(expected, ['0x0', '0x1', '0x2'])
    assert 'count matches' in '\n'.join(rows), rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--component', type=Path)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    expected = catalog_list(CATALOG)
    if expected is None:
        print('no a7xx_pwrup_reglist_regs[] in %s' % CATALOG)
        return 1
    shipped = shipped_list(args.component) if args.component else None
    print('\n'.join(compare(expected, shipped)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
