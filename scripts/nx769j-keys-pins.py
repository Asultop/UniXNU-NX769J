#!/usr/bin/env python3
"""Check the keys component's addresses and senses against the pinned UEFI driver.

The kernel's key sampler was written from the board's UEFI driver, so the driver is the
authority for what the numbers mean: which peripheral the PON status lives in, which bit
is the power key, which is volume down, and which way the PM8550 line reads when volume
up is pressed. A capture can only confirm a press - the addressing has to be right before
a press can be seen at all - so comparing the two sources is what makes ③ checkable
without a boot.

Usage: nx769j-keys-pins.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
UEFI = ROOT / 'firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jKeysDxe/ShengSpmiKeys.h'
KERNEL = ROOT / 'package/keys/Nx769jKeys.cpp'
DEFINE = re.compile(r'(SK_\w+)\s*=\s*(0x[0-9a-fA-F]+|1u << \d+)')
KCONST = re.compile(r'(k\w+)\s*=\s*(0x[0-9a-fA-F]+|1u << \d+)')
# The driver writes both if (v & X) and if (!(v & 1)), so the inner parentheses
SENSE = re.compile(r"if \((!?)\(?v\s*&\s*(1|SK_PON_\w+)\)?\)")

PAIRS = (
    ('SK_PPID_PON', 'kPpidPon', 'PON peripheral'),
    ('SK_PPID_GPIO6', 'kPpidGpio6', 'PM8550 GPIO6 peripheral'),
    ('SK_REG_RT_STS', 'kRegRtSts', 'real-time status register'),
    ('SK_PON_KPDPWR', 'kPonKpdpwr', 'power key bit'),
    ('SK_PON_RESIN', 'kPonResin', 'volume down bit'),
)


def value(text):
    text = text.strip()
    shift = re.fullmatch(r'1u << (\d+)', text)
    return 1 << int(shift.group(1)) if shift else int(text, 16)


def table(text, pattern):
    return {name: value(raw) for name, raw in pattern.findall(text)}


def senses(text):
    """{bit expression: 'set' or 'clear'} for the driver's pressed tests."""
    out = {}
    for invert, bit in SENSE.findall(text):
        out[bit] = 'clear' if invert else 'set'
    return out


def compare(uefi_text, kernel_text):
    """[(label, driver value, kernel value, ok)] for every address and bit."""
    driver = table(uefi_text, DEFINE)
    kernel = table(kernel_text, KCONST)
    rows = []
    for driver_name, kernel_name, label in PAIRS:
        if driver_name not in driver or kernel_name not in kernel:
            rows.append((label, driver.get(driver_name), kernel.get(kernel_name), False))
            continue
        rows.append((label, driver[driver_name], kernel[kernel_name],
                     driver[driver_name] == kernel[kernel_name]))
    return rows


KERNEL_SENSE = re.compile(r'edge\(kKey\w+, \((!?)(\w+) & (\w+)\) ?(==|!=) ?0')
POINTER_NAMES = {'kPonKpdpwr': 'SK_PON_KPDPWR', 'kPonResin': 'SK_PON_RESIN'}


def kernel_senses(text):
    """{bit name: 'set' or 'clear'} from the kernel's edge calls, named as the driver names them."""
    out = {}
    for invert, _register, bit, test in KERNEL_SENSE.findall(text):
        sense = 'set' if (test == '!=' and not invert) else 'clear'
        out[POINTER_NAMES.get(bit, bit)] = sense
    return out


def selftest():
    driver = 'SK_PPID_PON = 0x013, SK_REG_RT_STS = 0x10, SK_PON_KPDPWR = 1u << 7'
    kernel = 'kPpidPon = 0x0013; kRegRtSts = 0x10; kPonKpdpwr = 1u << 7;'
    rows = compare(driver, kernel)
    ok = {label: good for label, _d, _k, good in rows}
    assert ok['PON peripheral'] and ok['real-time status register'] and ok['power key bit'], rows
    assert not ok['PM8550 GPIO6 peripheral'], rows
    rows = compare('SK_PON_RESIN = 1u << 6', 'kPonResin = 1u << 7;')
    resin = next(row for row in rows if row[0] == 'volume down bit')
    assert resin[1] == 64 and resin[2] == 128 and resin[3] is False, resin
    assert senses('if (!(v & 1)) *pressed') == {'1': 'clear'}, senses('if (!(v & 1)) *pressed')
    assert senses('if (v & SK_PON_KPDPWR) *pressed') == {'SK_PON_KPDPWR': 'set'}
    assert kernel_senses('edge(kKeyPower, (pon & kPonKpdpwr) != 0, "power");') == {'SK_PON_KPDPWR': 'set'}
    assert kernel_senses('edge(kKeyVolumeUp, (gpio & 1) == 0, "volume up");') == {'1': 'clear'}
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    uefi_text = UEFI.read_text(errors='replace')
    kernel_text = KERNEL.read_text(errors='replace')
    bad = 0
    for label, driver_value, kernel_value, ok in compare(uefi_text, kernel_text):
        shown = 'driver %s, kernel %s' % (hex(driver_value) if driver_value is not None else 'missing',
                                         hex(kernel_value) if kernel_value is not None else 'missing')
        print('%-28s %-9s %s' % (label, 'agree' if ok else 'DIFFER', shown))
        bad += 0 if ok else 1
    driver_side = senses(uefi_text)
    kernel_side = kernel_senses(kernel_text)
    print('driver senses: %s' % ', '.join('%s=%s' % item for item in sorted(driver_side.items())))
    print('kernel senses: %s' % ', '.join('%s=%s' % item for item in sorted(kernel_side.items())))
    for name, sense in sorted(driver_side.items()):
        if name in kernel_side and kernel_side[name] != sense:
            print('%-28s DIFFER    driver %s, kernel %s' % (name, sense, kernel_side[name]))
            bad += 1
    print('%d difference(s)' % bad)
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
