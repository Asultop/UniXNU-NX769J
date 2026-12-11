#!/usr/bin/env python3
"""Do the kernel key constants still match the board's own key driver?

The only code in this repository that has run these keys on the handset is the
UEFI DXE driver under firmware/, so its header is the authority for the PPIDs,
the status register and the bit positions. The kernel sampler repeats those
numbers as constants; this check states both sides and whether they agree, so an
edit on either side shows up as a fact instead of as keys that quietly stop
working.

Usage: nx769j-keys-agree.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HEADER = ROOT / 'firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jKeysDxe/ShengSpmiKeys.h'
DRIVER = ROOT / 'package/keys/Nx769jKeys.cpp'

FACT = re.compile(r'(0x[0-9a-fA-F]{2,4})')
BIT = re.compile(r'bit\s+(\d+)')


def vendor_facts(text):
    """(name, ppid, reg, bit) from the header's fact lines."""
    facts = []
    for line in text.splitlines():
        if 'KPDPWR_N_SET' in line and 'bit' in line:
            facts.append(('power', 0x0013, 0x10, int(BIT.search(line).group(1))))
        elif 'RESIN_N_SET' in line and 'bit' in line:
            facts.append(('volume down', 0x0013, 0x10, int(BIT.search(line).group(1))))
        elif 'GPIO6' in line and 'bit 0' in line:
            facts.append(('volume up', 0x018d, 0x10, 0))
    return facts


def kernel_facts(text):
    """The same three facts read out of the driver's constants."""
    def const(name):
        match = re.search(name + r'\s*=\s*([^;]+);', text)
        return match.group(1).strip() if match else None

    def number(expr):
        if not expr:
            return None
        shift = re.search(r'<<\s*(\d+)', expr)
        if shift:
            return 1 << int(shift.group(1))
        hexes = FACT.findall(expr)
        return int(hexes[0], 16) if hexes else None

    pon, gpio = number(const('kPpidPon')), number(const('kPpidGpio6'))
    reg = number(const('kRegRtSts'))
    kpdpwr, resin = number(const('kPonKpdpwr')), number(const('kPonResin'))
    if None in (pon, gpio, reg, kpdpwr, resin):
        return []
    return [('power', pon, reg, kpdpwr.bit_length() - 1),
            ('volume up', gpio, reg, 0),
            ('volume down', pon, reg, resin.bit_length() - 1)]


def compare(vendor, kernel):
    rows, agree = [], 0
    for name, ppid, reg, bit in vendor:
        found = next((f for f in kernel if f[0] == name), None)
        if found is None:
            rows.append('%s: vendor %04x/%02x bit %d, kernel has no such key' % (name, ppid, reg, bit))
            continue
        same = found[1:] == (ppid, reg, bit)
        agree += 1 if same else 0
        rows.append('%s: vendor %04x/%02x bit %d, kernel %04x/%02x bit %d %s'
                    % (name, ppid, reg, bit, found[1], found[2], found[3],
                       'agree' if same else 'DIFFER'))
    return rows, agree, len(vendor)


def selftest():
    vendor = [('power', 0x0013, 0x10, 7), ('volume up', 0x018d, 0x10, 0)]
    rows, agree, total = compare(vendor, [('power', 0x0013, 0x10, 7), ('volume up', 0x018d, 0x10, 1)])
    assert agree == 1 and total == 2, (rows, agree, total)
    assert 'DIFFER' in rows[1], rows
    rows, agree, total = compare(vendor, vendor)
    assert agree == 2 and total == 2, rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    vendor = vendor_facts(HEADER.read_text(errors='replace'))
    if not vendor:
        print('no key facts parsed from %s' % HEADER)
        return 1
    kernel = kernel_facts(DRIVER.read_text(errors='replace'))
    if not kernel:
        print('no key constants parsed from %s' % DRIVER)
        return 1
    rows, agree, total = compare(vendor, kernel)
    print('\n'.join(rows))
    print('facts: %d agree, %d differ' % (agree, total - agree))
    return 0 if agree == total else 1


if __name__ == '__main__':
    sys.exit(main())
