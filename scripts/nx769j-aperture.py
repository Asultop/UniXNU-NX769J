#!/usr/bin/env python3
"""Read the aperture sequence against the pinned bitset and pipe enum.

CP_APERTURE_CNTL_HOST is the one register the port writes and the pinned driver never
touches, so the question is whether the sequence around it is right. Two things can be
answered from the pinned sources and one cannot be:

  the field    where PIPE sits and which values name which pipe
  the coverage which pipes the port selects, against every pipe the enum names
  the effect   nothing in the XML marks a register as apertured, so whether the
               following GRAS write lands per pipe is a hardware question

Usage: nx769j-aperture.py   [--port PATH] [--xml PATH]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = ROOT / 'package/gpu/GpuCommand.cpp'
XML = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx.xml'
BITSET = re.compile(r'<bitset name="a7xx_aperture_cntl".*?</bitset>', re.S)
FIELD = re.compile(r'<bitfield name="(\w+)" low="(\d+)" high="(\d+)"(?:\s+type="(\w+)")?')
PIPE_ENUM = re.compile(r'<enum name="a7xx_pipe">(.*?)</enum>', re.S)
VALUE = re.compile(r'<value value="(\d+)" name="(\w+)"')
APERTURED = re.compile(r'<reg(?:32|64)[^>]*aperture=')
SELECT = re.compile(r'CP_APERTURE_CNTL_HOST,\s*([^)]+)\)')
# The sequence selects a pipe through a loop variable, so its range comes from the
# loop header rather than from the write.
LOOP = re.compile(r'for \(\w+ (\w+) = (\d+); \w+ <= (\d+);')


def pipe_field(xml):
    """(name, low, high) of the field the sequence writes, from the bitset."""
    bitset = BITSET.search(xml.read_text(errors='replace'))
    if not bitset:
        return None
    for name, low, high, kind in FIELD.findall(bitset.group(0)):
        if kind == 'a7xx_pipe' or name == 'PIPE':
            return (name, int(low), int(high))
    return None


def pipes(xml):
    """{value: name} for every pipe the enum names."""
    found = PIPE_ENUM.search(xml.read_text(errors='replace'))
    if not found:
        return {}
    return {int(value): name for value, name in VALUE.findall(found.group(1))}


def selections(port, field):
    """[(raw expression, pipe value or None)] for each aperture write."""
    if field is None:
        return []
    _name, low, _high = field
    out = []
    bounds = {name: (int(low), int(high))
              for name, low, high in LOOP.findall(port.read_text(errors='replace'))}
    for expr in SELECT.findall(port.read_text(errors='replace')):
        expr = expr.strip()
        literal = re.fullmatch(r'(\d+)\s*<<\s*%d' % low, expr)
        plain = re.fullmatch(r'0|0x0|0u', expr)
        variable = re.fullmatch(r'(\w+)\s*<<\s*%d' % low, expr)
        if variable and variable.group(1) in bounds:
            low_pipe, high_pipe = bounds[variable.group(1)]
            out.extend((expr, value) for value in range(low_pipe, high_pipe + 1))
            continue
        out.append((expr, int(literal.group(1)) if literal else (0 if plain else None)))
    return out


def report(field, enum, writes, apertured):
    rows = []
    if field is None:
        return ['the pinned XML has no a7xx_aperture_cntl bitset']
    name, low, high = field
    rows.append('field: %s at bits %d..%d' % (name, low, high))
    written = sorted({value for _expr, value in writes if value is not None})
    rows.append('selected: ' + (', '.join('%s(%d)' % (enum.get(value, '?'), value) for value in written)
                                or 'nothing') )
    missing = [value for value in sorted(enum) if value not in written]
    rows.append('not selected: ' + (', '.join('%s(%d)' % (enum[value], value) for value in missing)
                                    or 'none'))
    unknown = [expr for expr, value in writes if value is None]
    if unknown:
        rows.append('expressions this check cannot decode: ' + ', '.join(unknown))
    rows.append('registers the XML marks as apertured: %d' % apertured)
    if not apertured:
        rows.append('  so the XML cannot say whether the write after the selection lands per pipe')
    return rows


def selftest():
    field = ('PIPE', 12, 13)
    enum = {0: 'A7XX_PIPE_NONE', 1: 'A7XX_PIPE_BR', 2: 'A7XX_PIPE_BV', 3: 'A7XX_PIPE_LPAC'}
    writes = [('pipe << 12', 1), ('0', 0)]
    rows = report(field, enum, writes, 0)
    assert 'PIPE at bits 12..13' in rows[0], rows
    assert 'A7XX_PIPE_BR(1)' in rows[1], rows
    assert 'A7XX_PIPE_LPAC(3)' in rows[2], rows
    assert 'apertured: 0' in '\n'.join(rows), rows
    rows = report(None, enum, writes, 0)
    assert 'no a7xx_aperture_cntl' in rows[0], rows
    assert re.fullmatch(r'(\d+)\s*<<\s*12', '2 << 12')
    assert SELECT.findall('gpuWrite(A740_CP_APERTURE_CNTL_HOST, pipe << 12);') == ['pipe << 12']
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', type=Path, default=PORT)
    cli.add_argument('--xml', type=Path, default=XML)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    field = pipe_field(args.xml)
    enum = pipes(args.xml)
    writes = selections(args.port, field)
    apertured = len(APERTURED.findall(args.xml.read_text(errors='replace')))
    for row in report(field, enum, writes, apertured):
        print(row)
    return 0


if __name__ == '__main__':
    sys.exit(main())
