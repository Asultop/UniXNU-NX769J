#!/usr/bin/env python3
"""Does this board publish every battery property the reference publishes?

Nx769jBattery is ported from the sibling RedwoodBattery implementation, and iOS
reads a fixed set of IOPMPowerSource properties. A property the port never sets
shows up as an unknown field, so the key sets have to agree. This compares the port
with the reference it was ported from, by literal, and lists any name the reference
emits and the port does not.

Names that are published through a setter rather than a literal are listed as
exempt with the setter that publishes them.

Usage: nx769j-battery-keys.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = ROOT / 'package/battery/Nx769jBattery.cpp'
REFERENCE = ROOT / '3rds/nx789j-hakios-ios26/patches/xnu-12377/added/iokit/Kernel/RedwoodBattery.cpp'
KEY = re.compile(r'(?:number64|number|flag|object|setProperty)\s*\(\s*"([A-Za-z][A-Za-z0-9]+)"')
LITERAL = re.compile(r'"([A-Za-z][A-Za-z0-9_ ]{2,40})"')
# Published by an IOPMPowerSource setter, and the reference's own class name.
EXEMPT = {
    'Charging': 'published by setIsCharging()',
    'RedwoodBattery': 'the reference class name',
}


def compare(reference_text, port_text):
    ref_keys = sorted(set(KEY.findall(reference_text)))
    port_keys = set(KEY.findall(port_text))
    missing = [key for key in ref_keys if key not in port_keys and key not in EXEMPT]
    ref_names = set(LITERAL.findall(reference_text))
    port_names = set(LITERAL.findall(port_text))
    unemitted = sorted(name for name in ref_names
                       if name not in port_names and name[0].isupper()
                       and name not in EXEMPT and name not in missing)
    return ref_keys, missing, unemitted


def selftest():
    ref = 'number("Alpha", 1); flag("Beta", 0); object("Charging", 0); "RedwoodBattery"'
    port = 'number("Alpha", 1); flag("Delta", 0); setIsCharging(1);'
    keys, missing, unemitted = compare(ref, port)
    assert keys == ['Alpha', 'Beta', 'Charging'], keys
    assert missing == ['Beta'], missing
    assert unemitted == [], unemitted          # Charging and RedwoodBattery are exempt
    ref2 = 'number("Alpha", 1); object("Epsilon", 0);'
    _, missing2, unemitted2 = compare(ref2, port)
    assert missing2 == ['Epsilon'], missing2
    assert unemitted2 == [], unemitted2
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    for path in (PORT, REFERENCE):
        if not path.exists():
            print('missing source: %s' % path)
            return 1
    keys, missing, unemitted = compare(REFERENCE.read_text(errors='replace'),
                                       PORT.read_text(errors='replace'))
    print('reference keys: %d' % len(keys))
    print('missing: %d%s' % (len(missing), (' ' + ' '.join(missing)) if missing else ''))
    print('names the reference emits and the port does not: %d%s'
          % (len(unemitted), (' ' + ' '.join(unemitted)) if unemitted else ''))
    return 0 if not missing and not unemitted else 2


if __name__ == '__main__':
    sys.exit(main())
