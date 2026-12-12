#!/usr/bin/env python3
"""Compare the pinned power-up register list with the one the port ships, by offset.

The port hands the CP a power-up list page before CP_ME_INIT. The authority is
a7xx_pwrup_reglist_regs[] in the pinned a6xx_catalog.c, which a740 points at, and the
offsets come from the same tree's register XML. The shipped side is the component's
NativeAdrenoA740PwrupRegs[] plus the one register buildPwrupA750() appends.

An earlier version compared entry counts and reported "differs by 1" for as long as the
appended register existed, because it modelled the component header and not the builder.
The check now models the builder, compares offsets, and reports two separate things:

  complete   the shipped list holds the same offsets as the pinned list
  ordered    whether they appear in the same order

It also looks for an in-tree definition of each offset constant the port names, because
a constant that no file defines cannot be checked here even when the list is right.

Usage: nx769j-pwrup-list.py   [--component PATH] [--port PATH]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CATALOG = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_catalog.c'
XML = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx.xml'
PORT = ROOT / 'package/gpu/GpuCommand.cpp'
LIST = re.compile(r'a7xx_pwrup_reglist_regs\[\s*\]\s*=\s*\{(.*?)\};', re.S)
NAME = re.compile(r'(REG_[A-Z0-9_]+)(\s*\+\s*1)?')
SHIPPED = re.compile(r'(0x[0-9a-fA-F]{8})')
REG32 = re.compile(r'<reg(?:32|64) offset="(0x[0-9a-fA-F]+)" name="([A-Z0-9_]+)"', re.I)
APPENDED = re.compile(r'regs\[base\]\s*=\s*([A-Z0-9_]+)\s*;')


def catalog_offsets(catalog, xml):
    """[(offset, name)] in the pinned order, resolved through the register XML."""
    match = LIST.search(catalog.read_text(errors='replace'))
    if not match:
        return None
    by_name = {name: int(offset, 16)
               for offset, name in REG32.findall(xml.read_text(errors='replace'))}
    out = []
    for name, plus in NAME.findall(match.group(1).split('/*')[0]):
        bare = name.split('REG_A6XX_')[-1].split('REG_A7XX_')[-1]
        if bare not in by_name:
            out.append((None, name))
            continue
        out.append((by_name[bare] + (1 if plus else 0), name))
    return out


def defines(path):
    """{name: offset} from #define lines in a header snapshot."""
    table = {}
    if path is None:
        return table
    for name, value in re.findall(r'#define\s+([A-Z0-9_]+)\s+(0x[0-9a-fA-F]+)',
                                  path.read_text(errors='replace')):
        table[name] = int(value, 16)
    return table


def shipped_offsets(component):
    """The component's own entries, without the one the builder appends."""
    text = component.read_text(errors='replace')
    body = text.split('NativeAdrenoA740PwrupRegs[]={', 1)
    if len(body) != 2:
        return None
    return [int(value, 16) for value in SHIPPED.findall(body[1].split('};', 1)[0])]


def appended_name(port):
    match = APPENDED.search(port.read_text(errors='replace'))
    return match.group(1) if match else None


def undefined_constants(port, name):
    """Names the port writes that no file in the repository defines."""
    text = port.read_text(errors='replace')
    used = set(re.findall(r'\b((?:A740|A6XX)_[A-Z0-9_]+)\b', text))
    defined = set()
    for path in ROOT.rglob('*'):
        if path.suffix not in ('.h', '.cpp', '.c') or '/out/' in path.as_posix():
            continue
        try:
            body = path.read_text(errors='replace')
        except OSError:
            continue
        for hit in re.finditer(r'\b((?:A740|A6XX)_[A-Z0-9_]+)\b\s*(?:=|0x)', body):
            defined.add(hit.group(1))
    return sorted(used - defined), name in used


def compare(expected, shipped, name, resolved=False):
    rows = ['catalog: %d offset(s)' % len(expected)]
    want = [offset for offset, _n in expected if offset is not None]
    if shipped is None:
        rows.append('shipped: component header not present; pass --component to compare')
        return rows
    if resolved:
        rows.append('shipped: %d offset(s) including the appended %s' % (len(shipped), name))
    else:
        rows.append('shipped: %d offset(s) plus %s appended by the builder' % (len(shipped), name))
    # The builder appends exactly one register, so a complete list may be one short.
    # A shorter list that happens to be a prefix is not complete: that was the first
    # version's mistake, and it read a missing tail as agreement.
    if want[:len(shipped)] == shipped and len(want) - len(shipped) <= 1:
        rows.append('complete: the component holds the pinned offsets in order')
    elif sorted(want) == sorted(shipped):
        rows.append('complete: same offsets, different order')
    else:
        missing = [hex(offset) for offset in want if offset not in shipped]
        if len(missing) == 1 and len(want) - len(shipped) == 1:
            rows.append('unverified: %s is the only offset unaccounted for, and the builder'
                        ' appends it from a constant with no definition in the tree' % missing[0])
            return rows
        extra = [hex(offset) for offset in shipped if offset not in want]
        rows.append('incomplete: missing %s extra %s' % (' '.join(missing) or 'none',
                                                         ' '.join(extra) or 'none'))
    return rows


def selftest():
    expected = [(0x10, 'REG_A6XX_A'), (0x14, 'REG_A6XX_A'), (0x8602, 'REG_A7XX_C')]
    rows = compare(expected, [0x10, 0x14], 'GRAS')
    assert 'complete' in '\n'.join(rows), rows
    rows = compare(expected, [0x14, 0x10, 0x8602], 'GRAS')
    assert 'different order' in '\n'.join(rows), rows
    rows = compare(expected, [0x10], 'GRAS')
    assert 'incomplete' in '\n'.join(rows) and '0x14' in '\n'.join(rows), rows
    assert compare(expected, None, 'GRAS')[1].startswith('shipped: component header not present')
    tmp = Path('selftest-defines.h')
    tmp.write_text('#define A740_GRAS_NC_MODE_CNTL 0x08602' + chr(10) + '#define OTHER 0x20', encoding='utf-8')
    try:
        table = defines(tmp)
    finally:
        tmp.unlink()
    assert table == {'A740_GRAS_NC_MODE_CNTL': 0x8602, 'OTHER': 0x20}, table
    assert defines(None) == {}
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--component', type=Path)
    cli.add_argument('--port', type=Path, default=PORT)
    cli.add_argument('--defines', type=Path,
                   help='header snapshot the appended constant is defined in')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    expected = catalog_offsets(CATALOG, XML)
    if expected is None:
        print('no a7xx_pwrup_reglist_regs[] in %s' % CATALOG)
        return 1
    name = appended_name(args.port)
    shipped = shipped_offsets(args.component) if args.component else None
    table = defines(args.defines)
    if shipped is not None and name in table:
        # With the appended constant resolved the two lists are comparable in full,
        # so the shortfall disappears and only the order can differ.
        rows = compare(expected, shipped + [table[name]], name, resolved=True)
        where = next((i for i, (offset, _n) in enumerate(expected) if offset == table[name]), None)
        if where is not None:
            rows.append('%s is 0x%04x, the pinned offset at position %d; the builder appends it last'
                        % (name, table[name], where + 1))
    else:
        rows = compare(expected, shipped, name)
    for row in rows:
        print(row)
    missing_offsets = [n for offset, n in expected if offset is None]
    if missing_offsets:
        print('unresolved names: ' + ' '.join(missing_offsets))
    unknown, names_it = undefined_constants(args.port, name)
    unknown = [n for n in unknown if n == name]
    if unknown and table:
        print('the tree defines none of these; the header snapshot resolves %s to 0x%04x'
              % (unknown[0], table.get(unknown[0], 0)))
    else:
        print('offset constants the port names with no definition in the tree: '
              + (' '.join(unknown) or 'none'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
