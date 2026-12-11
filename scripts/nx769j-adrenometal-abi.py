#!/usr/bin/env python3
"""What the AdrenoMetal provider instrument requires from the running kernel.

The frontend does not open an IOGPU user client by name. NativeIOGPUProviderProbe
subclasses the kernel's own IOGPU class and re-declares its vtable, so its
compatibility question is not a list of class names but three numbers: the
superclass extent, the provider's private state, and which tail slots are
required. This check keeps the recorded numbers honest and, given the component
sources, re-derives them from the headers instead of trusting the record.

Usage: nx769j-adrenometal-abi.py [--component DIR]   |   --selftest
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data/nx769j-iogpu-abi.json'
SIZE = re.compile(r'static_assert\(sizeof\((\w+)\)==(\d+)')
# The return type can be one token or a token plus a pointer, as in
# "virtual IOMemoryDescriptor *abiSlot170(UInt32 *) = 0".
SLOT = re.compile(r'virtual\s+[A-Za-z_][\w\s]*?\*?\s*abiSlot(\d+)\s*\(')
STATE = re.compile(r'originalPrivateState\[(\d+)\]')
PURE = re.compile(r'virtual\s+[A-Za-z_][\w\s]*?\*?\s*abiSlot(\d+)\s*\([^)]*\)\s*=\s*0')


def derive(directory):
    """Numbers the component headers state about the provider it subclasses."""
    provider = (directory / 'OriginalGPUProviderABI.h').read_text(errors='replace')
    base = (directory / 'OriginalAcceleratorABI.h').read_text(errors='replace')
    sizes = {name: int(value) for name, value in SIZE.findall(provider + base)}
    slots = sorted(int(n) for n in SLOT.findall(provider))
    pure = sorted(int(n) for n in PURE.findall(provider))
    state = STATE.search(provider)
    return {
        'io_gpu_size': sizes.get('IOGPU'),
        'io_service_size': sizes.get('IOService'),
        'private_state': int(state.group(1)) if state else None,
        'first_slot': slots[0] if slots else None,
        'last_slot': slots[-1] if slots else None,
        'slot_count': len(slots),
        'required_slots': pure,
    }


def problems(record):
    rows = []
    if record['io_gpu_size'] != record['io_service_size'] + record['private_state']:
        rows.append('IOGPU extent does not equal base plus private state')
    if record['slot_count'] != record['last_slot'] - record['first_slot'] + 1:
        rows.append('slot range and slot count disagree')
    missing = [n for n in record['required_slots']
               if not record['first_slot'] <= n <= record['last_slot']]
    if missing:
        rows.append('required slot outside the declared range: %s' % missing)
    return rows


def kernel_names(data):
    """Names the provider path needs the running kernel to carry."""
    return [name for name in ('IOGPU', 'IOGPUFamily', 'IOGPUDevice',
                              'IOGPUDeviceUserClient', 'IOGPUDeviceUserClientPrivate')
            if name in data['classes']]


def selftest():
    record = json.loads(DATA.read_text(encoding='utf-8'))['provider']
    assert problems(record) == [], problems(record)
    assert record['io_gpu_size'] == 736, record['io_gpu_size']
    assert record['required_slots'] == [170, 174, 189, 192, 195, 196, 197, 200, 202, 205]
    broken = dict(record, private_state=record['private_state'] + 8)
    assert 'does not equal' in problems(broken)[0], problems(broken)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--component', type=Path)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    data = json.loads(DATA.read_text(encoding='utf-8'))
    record = data['provider']
    rows = problems(record)
    print('IOGPU extent %d = base %d + private state %d'
          % (record['io_gpu_size'], record['io_service_size'], record['private_state']))
    print('slots %d..%d (%d declared), required: %s'
          % (record['first_slot'], record['last_slot'], record['slot_count'],
             ', '.join(str(n) for n in record['required_slots'])))
    print('kernel names the path needs, present in the 16.5 cache: %s'
          % ', '.join(kernel_names(data)))
    if args.component:
        found = derive(args.component)
        diff = [key for key in record if key in found and record[key] != found[key]]
        print('component: %d number(s) differ' % len(diff))
        for key in diff:
            print('  %-14s record %s, component %s' % (key, record[key], found[key]))
        rows = rows + diff
    for row in rows:
        print('problem: ' + row)
    return 1 if rows else 0


if __name__ == '__main__':
    sys.exit(main())
