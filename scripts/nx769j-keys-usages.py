"""The side key mapping, checked across the three files that each hold a copy of it.

The driver names keys by index, the HID service turns an index into a usage, and the header turns that
usage into a number. A key can be wired and still do nothing in iOS if the three disagree, and nothing in
a boot log would say so: the edge is delivered, the usage is wrong, and the window server ignores it.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HID = ROOT / 'package/hid/SweetHID.cpp'
TABLE = ROOT / 'package/hid/IOHIDUsageTables.h'
KEYS = ROOT / 'package/keys/Nx769jKeys.cpp'
README = ROOT / 'package/keys/README.md'

USAGES = re.compile(r'kHIDUsage_Csmr_[A-Za-z]+')
VALUE = re.compile(r'(kHIDUsage_Csmr_\w+)\s*=\s*(0x[0-9A-Fa-f]+)')
DOCUMENTED = re.compile(r'\|\s*(\d)\s+([a-z ]+?)\s*\|\s*kHIDUsage_Csmr_(\w+)\s*\|\s*(0x[0-9A-Fa-f]+)\s*\|')


def order(text):
    """The usage names in the order the service indexes them."""
    block = re.search(r'static const UInt32 usages\[\]\s*=\s*\{([^}]*)\}', text, re.S)
    return USAGES.findall(block.group(1)) if block else []


def values(path):
    """Each usage constant and the number the header gives it."""
    return dict(VALUE.findall(Path(path).read_text(encoding='utf-8', errors='replace')))


def documented(path):
    """The table the README promises, as index to (name, usage, value)."""
    rows = {}
    for index, name, usage, value in DOCUMENTED.findall(Path(path).read_text(encoding='utf-8', errors='replace')):
        rows[int(index)] = (name.strip(), 'kHIDUsage_Csmr_' + usage, value.lower())
    return rows


DRIVER = re.compile(r'constexpr int kKey([A-Za-z]+)\s*=\s*(\d+);')
WANTED = {'Power': 'Power', 'VolumeUp': 'VolumeIncrement', 'VolumeDown': 'VolumeDecrement',
          'Home': 'Menu'}


def driver(path):
    """The index the driver uses for each key, as the key name and its number."""
    pairs = DRIVER.findall(Path(path).read_text(encoding='utf-8', errors='replace'))
    return {name: int(number) for name, number in pairs}


def judge(table, header, readme, keys=None):
    """Every index agreed on by the service, the header, the README and the driver."""
    rows = []
    for index, usage in enumerate(table):
        number = header.get(usage)
        said = readme.get(index)
        agree = number is not None and said is not None and said[1] == usage and said[2] == (number or '').lower()
        state = 'agree' if agree else 'disagree'
        if keys is not None:
            # The driver names the key it sends, so the usage at that index has to be that key's usage.
            reached = [name for name in WANTED if keys.get(name) == index]
            matching = [name for name in reached if usage.endswith(WANTED[name])]
            if not reached:
                state = 'unreached' if agree else 'disagree'
            elif not matching:
                state = 'disagree'
        rows.append((index, usage, number, 'absent' if said is None else said[1], state))
    return rows


def selftest():
    header = {'kHIDUsage_Csmr_Power': '0x30', 'kHIDUsage_Csmr_VolumeIncrement': '0xE9'}
    readme = {0: ('power', 'kHIDUsage_Csmr_Power', '0x30'), 1: ('volume up', 'kHIDUsage_Csmr_VolumeIncrement', '0xe9')}
    rows = judge(['kHIDUsage_Csmr_Power', 'kHIDUsage_Csmr_VolumeIncrement'], header, readme)
    assert all(state == 'agree' for *_, state in rows), rows
    # Swapped in the service: index 0 now asks for volume and the table says power.
    rows = judge(['kHIDUsage_Csmr_VolumeIncrement', 'kHIDUsage_Csmr_Power'], header, readme)
    assert [state for *_, state in rows] == ['disagree', 'disagree'], rows
    # Documented with the wrong number: the mapping is right and the promise is wrong.
    wrong = dict(readme)
    wrong[0] = ('power', 'kHIDUsage_Csmr_Power', '0x31')
    rows = judge(['kHIDUsage_Csmr_Power'], header, wrong)
    assert rows[0][4] == 'disagree', rows
    assert order('static const UInt32 usages[] = { kHIDUsage_Csmr_Menu };') == ['kHIDUsage_Csmr_Menu']
    assert order('nothing') == []
    # The driver naming volume up at index 2 has to disagree with a table whose index 2 is volume down.
    rows = judge(['kHIDUsage_Csmr_Power', 'kHIDUsage_Csmr_VolumeIncrement', 'kHIDUsage_Csmr_VolumeDecrement'],
                 {'kHIDUsage_Csmr_Power': '0x30', 'kHIDUsage_Csmr_VolumeIncrement': '0xE9',
                  'kHIDUsage_Csmr_VolumeDecrement': '0xEA'},
                 {0: ('power', 'kHIDUsage_Csmr_Power', '0x30'),
                  1: ('volume up', 'kHIDUsage_Csmr_VolumeIncrement', '0xe9'),
                  2: ('volume down', 'kHIDUsage_Csmr_VolumeDecrement', '0xea')},
                 {'Power': 0, 'VolumeUp': 2, 'VolumeDown': 1})
    assert [state for *_, state in rows] == ['agree', 'disagree', 'disagree'], rows
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    table = order(HID.read_text(encoding='utf-8', errors='replace'))
    header = values(TABLE)
    readme = documented(README)
    rows = judge(table, header, readme, driver(KEYS))
    gaps = 0
    for index, usage, number, said, state in rows:
        print('%-2d %-32s %-6s readme %-32s %s'
              % (index, usage, number or 'missing', said, state))
        gaps += 1 if state == 'disagree' else 0
    unreached = sum(1 for *_, state in rows if state == 'unreached')
    print('%d key(s) mapped, %d disagreement(s), %d never sent by the driver'
          % (len(rows), gaps, unreached))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
