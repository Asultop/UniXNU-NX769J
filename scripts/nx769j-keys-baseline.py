#!/usr/bin/env python3
"""Read the boot-time key baseline out of a console capture.

Nx769jKeys prints one line on its first sample and decides no edge from it:

    NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0

The line carries the raw PON and GPIO bytes next to the decoded states, so a capture
can settle the polarity instead of inferring it. kPonKpdpwr is bit 7 and kPonResin is
bit 6; the PM8550 GPIO line the volume-up key sits on is active low, so volume up reads
pressed when bit 0 is clear.

Every field is recomputed from the raw bytes, so a printf that prints the raw bit where
it means to print the decoded state is caught rather than believed.

Usage: nx769j-keys-baseline.py CAPTURE   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

LINE = re.compile(
    r'NX769J KEYS baseline pon ([0-9a-f]{2}) gpio ([0-9a-f]{2}) -> '
    r'power (\d) volume-down (\d) volume-up (\d)')
KPDPWR = 7
RESIN = 6


def verdicts(text):
    """[(name, state, why)] for the last baseline line in the capture."""
    found = LINE.findall(text)
    if not found:
        return [('baseline', 'MISSING',
                 'no first-sample line: the capture predates it or the key sample never ran')]
    pon, gpio, power, down, up = found[-1]
    pon, gpio = int(pon, 16), int(gpio, 16)
    want_power = (pon >> KPDPWR) & 1
    want_down = (pon >> RESIN) & 1
    want_up = 0 if gpio & 1 else 1
    rows = []
    for name, said, want, raw in (('power', int(power), want_power, 'pon bit 7'),
                                  ('volume-down', int(down), want_down, 'pon bit 6'),
                                  ('volume-up', int(up), want_up, 'gpio bit 0, active low')):
        if said != want:
            rows.append((name, 'INCONSISTENT',
                         'printed %d but %s gives %d' % (said, raw, want)))
        elif said:
            rows.append((name, 'PRESSED',
                         'reads pressed with nobody touching it: %s has the wrong sense '
                         'or floats' % raw))
        else:
            rows.append((name, 'RELAXED', 'reads clear at boot'))
    return rows


def selftest():
    rows = dict((name, state) for name, state, _why in verdicts(
        'NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0'))
    assert rows == {'power': 'RELAXED', 'volume-down': 'RELAXED', 'volume-up': 'RELAXED'}, rows
    # pon 0x80 is bit 7 set, and gpio bit 0 clear means volume up pressed.
    rows = dict((name, state) for name, state, _why in verdicts(
        'NX769J KEYS baseline pon 80 gpio 00 -> power 1 volume-down 0 volume-up 1'))
    assert rows['power'] == 'PRESSED' and rows['volume-up'] == 'PRESSED', rows
    assert rows['volume-down'] == 'RELAXED', rows
    # A printf that printed the raw bit for volume up instead of the decoded state.
    rows = dict((name, state) for name, state, _why in verdicts(
        'NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 1'))
    assert rows['volume-up'] == 'INCONSISTENT', rows
    assert verdicts('nothing here')[0][1] == 'MISSING'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.capture:
        cli.error('a capture path or --selftest')
    text = Path(args.capture).read_text(errors='replace')
    rows = verdicts(text)
    width = max(len(name) for name, _state, _why in rows)
    for name, state, why in rows:
        print('%-*s  %-12s  %s' % (width, name, state, why))
    return 0 if all(state != 'INCONSISTENT' for _n, state, _w in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
