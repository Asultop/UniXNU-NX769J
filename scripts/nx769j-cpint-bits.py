#!/usr/bin/env python3
"""Compare the capture report's CP_INT bit table with the pinned register XML.

CP_INTERRUPT_STATUS naming decides what every GPU capture is said to have stopped
on, so the table is checked against a6xx.xml rather than remembered. The pinned
bitset also assigns 8..12 to LPAC and 13..17 to BV, and BV is the ring the board
submits through, so those names have to be present too.

Usage: nx769j-cpint-bits.py   |   --selftest
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
XML = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx.xml'
BITSET = re.compile(r'<bitset name="A6XX_CP_INT".*?</bitset>', re.S)
BIT = re.compile(r'<bitfield name="([A-Z0-9_]+)" pos="(\d+)"')


def xml_bits(path):
    text = path.read_text(errors='replace')
    match = BITSET.search(text)
    if not match:
        return None
    return [(int(pos), name) for name, pos in BIT.findall(match.group(0))]


def report_bits():
    spec = importlib.util.spec_from_file_location('report', HERE / 'nx769j-capture-report.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CP_BITS


SYNONYM = {"hw": "hardware", "instr": "instruction"}


def tokens(symbol):
    """The words a bitfield symbol is made of, without the CP_ prefix or _ERROR."""
    name = symbol
    if name.startswith("CP_"):
        name = name[3:]
    parts = [part for part in name.split("_") if part.upper() != "ERROR"]
    return set(SYNONYM.get(part.lower(), part.lower()) for part in parts)


def phrase_matches(symbol, phrase):
    """Whether the report's reading of a bit says what the XML symbol says."""
    words = set(SYNONYM.get(word, word) for word in __import__("re").split(r"[^a-z]+", phrase.lower()) if word)
    return tokens(symbol) <= words


def compare(pinned, table):
    """(agreed, wrong, missing, extra) between the XML and the report's table.

    Positions are compared first, then the phrase each position carries: a swapped
    pair of positions matches on position but not on meaning, and that has to count
    as wrong.
    """
    xml = dict(pinned)
    ours = dict(table)
    agreed, wrong = [], []
    for pos in sorted(ours):
        if pos not in xml:
            continue
        if phrase_matches(xml[pos], ours[pos]):
            agreed.append(pos)
        else:
            wrong.append((pos, ours[pos], xml[pos]))
    missing = sorted((pos, name) for pos, name in xml.items() if pos not in ours)
    extra = sorted((pos, ours[pos]) for pos in ours if pos not in xml)
    return agreed, wrong, missing, extra


def selftest():
    pinned = [(0, 'CP_OPCODE_ERROR'), (4, 'CP_REGISTER_PROTECTION_ERROR'), (13, 'CP_OPCODE_ERROR_BV')]
    table = [(0, 'CP_OPCODE_ERROR'), (4, 'CP_PROTECTION_TYPO'), (13, 'CP_OPCODE_ERROR_BV')]
    agreed, wrong, missing, extra = compare(pinned, table)
    assert agreed == [0, 13], agreed
    assert wrong == [(4, 'CP_PROTECTION_TYPO', 'CP_REGISTER_PROTECTION_ERROR')], wrong
    # A swapped pair matches on position and must not pass: bit 0 read as ucode.
    agreed, wrong, _missing, _extra = compare([(0, 'CP_OPCODE_ERROR'), (1, 'CP_UCODE_ERROR')],
                                              [(0, 'ucode error'), (1, 'opcode error')])
    assert agreed == [] and len(wrong) == 2, (agreed, wrong)
    assert missing == [] and extra == [], (missing, extra)
    agreed, wrong, missing, extra = compare(pinned, [(0, 'CP_OPCODE_ERROR')])
    assert missing == [(4, 'CP_REGISTER_PROTECTION_ERROR'), (13, 'CP_OPCODE_ERROR_BV')], missing
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    pinned = xml_bits(XML)
    if pinned is None:
        print('no A6XX_CP_INT bitset in %s' % XML)
        return 1
    agreed, wrong, missing, extra = compare(pinned, report_bits())
    print('bitset: %d bit(s)' % len(pinned))
    print('agreed: %s' % ' '.join(str(pos) for pos in agreed))
    for pos, ours, theirs in wrong:
        print('  bit %d: report says %r, the XML says %r' % (pos, ours, theirs))
    for pos, name in missing:
        print('  bit %d: the XML assigns %s and the report does not name it' % (pos, name))
    for pos, ours in extra:
        print('  bit %d: the report names %r and the XML assigns nothing' % (pos, ours))
    print('differ: %d wrong, %d missing, %d extra' % (len(wrong), len(missing), len(extra)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
