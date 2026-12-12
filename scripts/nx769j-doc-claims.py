#!/usr/bin/env python3
"""Check the register numbers the documentation cites against the pinned XML.

A prose claim like "GMU_AHB_FENCE_STATUS (0x23b13)" is either true or false, and the
same XML the driver is pinned to settles it. This exists because a round asserted a
code fact from memory and wrote it into the documentation; a number in prose should be
checked like a number in code.

Names the port defines itself (A740_*) are skipped here: they belong to the component
headers, and scripts/nx769j-pwrup-list.py compares the ones that matter by offset.

Usage: nx769j-doc-claims.py   [--docs DIR]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DOCS = ROOT / 'docs'
REGISTERS = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno'
XML = REGISTERS / 'a6xx.xml'
REG = re.compile(r'<reg(?:32|64) offset="(0x[0-9a-fA-F]+)" name="([A-Z0-9_]+)"')
# GMU registers are cited by their GPU-numbered offset in this port - gmuRead takes
# 'a GMU register numbered from the GPU base' - which is the XML word offset plus
# SHENG_GMU_CORE_GPU_DELTA (0x6a000) divided by four.
GMU_CORE_DELTA = 0x6a000 // 4
CLAIM = re.compile(r'\b((?:A6XX|A7XX|GMU|CP|RBBM|UCHE|GRAS|TPL1|SP|RB)_[A-Z0-9_]{3,})\s*'
                   r'(?:word |dword |offset )?\(?(0x[0-9a-fA-F]{2,6})\)?')


def xml_offsets(path=XML):
    """{name: offset} from every register file beside the driver, not just a6xx.xml.

    GMU_AHB_FENCE_STATUS lives in a6xx_gmu.xml, so reading one file reported it as a name
    the XML does not carry."""
    table = {}
    for source in sorted(path.parent.glob('*.xml')):
        for offset, name in REG.findall(source.read_text(errors='replace')):
            table.setdefault(name, int(offset, 16))
    return table


def claims(text):
    """[(name, offset, line)] for every name-and-number pair in the text."""
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        pairs = CLAIM.findall(line)
        # A line holding several pairs is a table of values, not a list of addresses,
        # and a line with a shift or an or in it states a value. Reading either as an
        # address invents a wrong number out of a right one.
        if len(pairs) > 1 or '<<' in line or '|' in line:
            continue
        for name, offset in pairs:
            out.append((name, int(offset, 16), number))
    return out


def compare(found, table):
    """(agreed, mismatched, unknown) split of the claims against the table."""
    agreed, mismatched, unknown = [], [], []
    for name, offset, line in found:
        bare = re.sub(r'^(?:A6XX|A7XX)_', '', name)
        if bare not in table:
            unknown.append((name, offset, line))
        elif table[bare] == offset or table[bare] + GMU_CORE_DELTA == offset:
            agreed.append((name, offset, line))
        else:
            mismatched.append((name, offset, line, table[bare]))
    return agreed, mismatched, unknown


def selftest():
    table = {'GMU_AHB_FENCE_STATUS': 0x23b13, 'CP_RB_WPTR': 0x0804}
    found = claims('see GMU_AHB_FENCE_STATUS (0x23b13)' + chr(10) +
                   'and CP_RB_WPTR (0x0805)' + chr(10) +
                   'and CP_NOT_A_REG (0x0001)')
    agreed, mismatched, unknown = compare(found, table)
    assert ('GMU_AHB_FENCE_STATUS', 0x23b13, 1) in agreed, agreed
    assert mismatched == [('CP_RB_WPTR', 0x0805, 2, 0x0804)], mismatched
    assert [name for name, _o, _l in unknown] == ['CP_NOT_A_REG'], unknown
    # The prefix the driver uses is not the prefix the XML uses.
    found = claims('A6XX_CP_RB_WPTR (0x0804)')
    agreed, mismatched, unknown = compare(found, table)
    assert agreed and not mismatched and not unknown, (agreed, mismatched, unknown)
    assert claims('nothing here') == []
    # The GPU-numbered form of a GMU register is the XML offset plus the core delta.
    agreed, mismatched, unknown = compare(claims('GMU_AHB_FENCE_STATUS (0x23b13)'),
                                      {'GMU_AHB_FENCE_STATUS': 0x9313})
    assert agreed and not mismatched, (agreed, mismatched)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--docs', type=Path, default=DOCS)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    table = xml_offsets(XML)
    total = [0, 0, 0]
    for path in sorted(args.docs.glob('*.md')):
        agreed, mismatched, unknown = compare(claims(path.read_text(errors='replace')), table)
        total = [total[0] + len(agreed), total[1] + len(mismatched), total[2] + len(unknown)]
        for name, offset, line, actual in mismatched:
            print('%s:%d %s at 0x%04x, the XML has 0x%04x' % (path.name, line, name, offset, actual))
        for name, offset, line in unknown:
            print('%s:%d %s at 0x%04x is not a name the XML carries' % (path.name, line, name, offset))
    print('claims: %d agreed, %d wrong, %d unknown' % tuple(total))
    return 0 if total[1] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
