#!/usr/bin/env python3
"""Compare the capture report's interrupt bit tables with the pinned register XML.

What a capture is said to have stopped on comes from two registers: CP_INTERRUPT_STATUS
names the failure class and RBBM_STATUS says what the blocks were doing. Both tables
are checked against a6xx.xml rather than remembered, by position and by wording, so a
swapped pair of bits fails instead of passing as a name.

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
BITSET = re.compile(r'<bitset name="%s".*?</bitset>', re.S)
BIT = re.compile(r'<bitfield (?:pos="(\d+)"|name="([A-Z0-9_]+)" pos="(\d+)")')

TABLES = (('A6XX_CP_INT', 'CP_BITS'), ('RBBM_STATUS', 'RBBM_BITS'))

# The report's phrases are written for a person, the XML's names for a compiler, so
# the comparison normalises abbreviations rather than demanding identical words.
FILLER = {'error'}
SYNONYM = {'hw': 'hardware', 'instr': 'instruction', 'ign': 'ignoring', 'tess': 'tessellator'}


def xml_bits(path, name='A6XX_CP_INT'):
    """(pos, symbol) for every bitfield of one bitset, or None when absent."""
    text = path.read_text(errors='replace')
    match = re.search(BITSET.pattern % re.escape(name), text, re.S)
    if not match:
        # RBBM_STATUS carries its bitfields inline in the reg32 rather than in a
        # reusable bitset, so the same comparison reads the register block.
        match = re.search(r'<reg32[^>]*name="%s">.*?</reg32>' % re.escape(name), text, re.S)
    if not match:
        return None
    body = match.group(0)
    out = []
    for tag in re.findall(r'<bitfield[^>]*>', body):
        pos = re.search(r'pos="(\d+)"', tag)
        named = re.search(r'name="([A-Z0-9_]+)"', tag)
        if pos and named:
            out.append((int(pos.group(1)), named.group(1)))
    return out


def tokens(symbol):
    """The words a bitfield symbol is made of, without the CP_ prefix or _ERROR."""
    name = symbol
    if name.startswith('CP_'):
        name = name[3:]
    parts = [part for part in name.split('_') if part.upper() != 'ERROR']
    return set(SYNONYM.get(part.lower(), part.lower()) for part in parts)


def phrase_matches(symbol, phrase):
    """Whether the report's reading of a bit says what the XML symbol says."""
    words = set(SYNONYM.get(word, word) for word in re.split(r'[^a-z0-9]+', phrase.lower()) if word)
    # 'cp' appears as a prefix, as a master name and in the phrase, so it carries no
    # meaning for the comparison and is dropped from both sides.
    words.discard('cp')
    symbol_tokens = tokens(symbol)
    symbol_tokens.discard('cp')
    # Equality, not containment: a phrase for the wrong bit usually shares one
    # word with the right one, and containment would accept it.
    return symbol_tokens == words - FILLER


def compare(pinned, table):
    """(agreed, wrong, missing, extra) between the XML and the report's table."""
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


def report_bits(name='CP_BITS'):
    spec = importlib.util.spec_from_file_location('report', HERE / 'nx769j-capture-report.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, name)


def check(xml_name, attr):
    pinned = xml_bits(XML, xml_name)
    if pinned is None:
        print('%s: no such bitset in %s' % (xml_name, XML))
        return 1
    agreed, wrong, missing, extra = compare(pinned, report_bits(attr))
    print('%s: %d bit(s), agreed %d' % (xml_name, len(pinned), len(agreed)))
    for pos, ours, theirs in wrong:
        print('  bit %d: report says %r, the XML says %r' % (pos, ours, theirs))
    for pos, name in missing:
        print('  bit %d: the XML assigns %s and the report does not name it' % (pos, name))
    for pos, ours in extra:
        print('  bit %d: the report names %r and the XML assigns nothing' % (pos, ours))
    print('  differ: %d wrong, %d missing, %d extra' % (len(wrong), len(missing), len(extra)))
    return 1 if (wrong or missing) else 0


def selftest():
    pinned = [(0, 'CP_OPCODE_ERROR'), (4, 'CP_REGISTER_PROTECTION_ERROR'),
              (13, 'CP_OPCODE_ERROR_BV'), (2, 'CP_BUSY')]
    agreed, wrong, missing, extra = compare(pinned, [(0, 'opcode error'), (4, 'protection typo'),
                                                     (13, 'BV opcode error'), (2, 'CP busy')])
    assert agreed == [0, 2, 13], agreed
    assert wrong == [(4, 'protection typo', 'CP_REGISTER_PROTECTION_ERROR')], wrong
    assert missing == [] and extra == [], (missing, extra)
    # A swapped pair matches on position and must not pass.
    agreed, wrong, _m, _e = compare([(0, 'CP_OPCODE_ERROR'), (1, 'CP_UCODE_ERROR')],
                                    [(0, 'ucode error'), (1, 'opcode error')])
    assert agreed == [] and len(wrong) == 2, (agreed, wrong)
    # RBBM_STATUS spells its abbreviations out in the report, and that has to match.
    assert phrase_matches('GPU_BUSY_IGN_AHB_CP', 'GPU busy ignoring CP AHB')
    assert phrase_matches('TESS_BUSY', 'tessellator busy')
    assert phrase_matches('CP_AHB_BUSY_CX_MASTER', 'CX AHB master busy')
    assert phrase_matches('CP_HW_FAULT_ERROR_BV', 'BV hardware fault')
    assert not phrase_matches('CP_BUSY', 'CX AHB master busy')
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    status = 0
    for xml_name, attr in TABLES:
        status |= check(xml_name, attr)
    return status


if __name__ == '__main__':
    sys.exit(main())
