#!/usr/bin/env python3
"""Check the NX769J 16 GiB SKU memory envelope and ADT ownership."""
import argparse
import re
import sys
from pathlib import Path
import tomllib

DRAM_BASE = 0x80000000
DRAM_ENVELOPE = 0xB80000000
OWNED_SIZE = 0x380000000
RANGE_COUNT = 64
VNODES = 230400
PROFILE = 'ios-27.0.1-24A446'
HIGH_RAM = (
    ('High_RAM0', 0x880000000, 0x02F700000),
    ('High_RAM1', 0x8B0000000, 0x008F00000),
    ('High_RAM2', 0x8C0000000, 0x140000000),
    ('High_RAM3', 0xA00000000, 0x200000000),
)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', type=Path, default=Path(__file__).resolve().parents[1])
    return parser.parse_args()


def window(device):
    board = tomllib.loads((device / 'board.toml').read_text(encoding='utf-8'))
    payload, adt = board['payload'], board['payload']['adt']
    overrides = board['os_overrides'][PROFILE]['adt']['defaults']['u32']
    return dict(dram=int(payload['dram_size'], 16),
                owned=int(adt['owned_memory_size'], 16),
                excluded=int(adt['owned_memory_excluded_ranges']),
                outside=int(adt['owned_memory_outside_ranges']),
                vnodes=int(overrides['kern.maxvnodes']))


def memory_node(device):
    text = (device / 'dts/nx769j.dts').read_text(encoding='utf-8')
    node = re.search(r'memory@[0-9a-fA-F]+\s*\{(.*?)\};', text, re.S)
    if not node:
        raise SystemExit('the board device tree has no memory node')
    reg = re.search(r'reg\s*=\s*<([^>]*)>', node.group(1))
    if not reg:
        raise SystemExit('the memory node has no reg')
    cells = [int(token, 0) for token in reg.group(1).split()]
    if len(cells) != 4:
        raise SystemExit('the memory node needs two address cells and two size cells')
    for value in cells:
        if not 0 <= value <= 0xFFFFFFFF:
            raise SystemExit(f'reg cell 0x{value:x} does not fit 32 bits; write the high and low halves')
    return (cells[0] << 32) | cells[1], (cells[2] << 32) | cells[3]


def check(device):
    seen = window(device)
    base, span = memory_node(device)
    errors = []

    def want(ok, why):
        if not ok:
            errors.append(why)

    want(seen['dram'] == DRAM_ENVELOPE,
         f'payload.dram_size is 0x{seen["dram"]:x}, expected envelope 0x{DRAM_ENVELOPE:x}')
    want(seen['owned'] == OWNED_SIZE,
         f'owned_memory_size is 0x{seen["owned"]:x}, expected 0x{OWNED_SIZE:x}')
    want(seen['excluded'] == RANGE_COUNT,
         f'owned_memory_excluded_ranges is {seen["excluded"]}, expected {RANGE_COUNT}')
    want(seen['outside'] == RANGE_COUNT,
         f'owned_memory_outside_ranges is {seen["outside"]}, expected {RANGE_COUNT}')
    want((base, span) == (DRAM_BASE, DRAM_ENVELOPE),
         f'DTS memory is 0x{base:x}+0x{span:x}, expected 0x{DRAM_BASE:x}+0x{DRAM_ENVELOPE:x}')
    want(seen['vnodes'] == VNODES,
         f'kern.maxvnodes is {seen["vnodes"]}, expected {VNODES}')

    map_path = device / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c'
    if not map_path.is_file():
        errors.append(f'Missing device map: {map_path}')
        return seen, base, span, errors
    source = map_path.read_text(encoding='utf-8')
    for name, address, length in HIGH_RAM:
        pattern = (r'\{"' + re.escape(name) + r'"\s*,\s*(0x[0-9A-Fa-f]+)\s*,'
                   r'\s*(0x[0-9A-Fa-f]+)\s*,')
        matches = list(re.finditer(pattern, source))
        want(len(matches) == 1, f'MemoryMapLib.c needs exactly one {name}')
        for match in matches:
            actual = tuple(int(value, 16) for value in match.groups())
            want(actual == (address, length),
                 f'{name} is 0x{actual[0]:x}+0x{actual[1]:x}, expected 0x{address:x}+0x{length:x}')
    return seen, base, span, errors


def main():
    args = parse_args()
    seen, base, span, errors = check(args.device.resolve())
    for why in errors:
        print('FAIL', why)
    if errors:
        sys.exit(1)
    print(f'PASS memory envelope 0x{base:x}..0x{base + span:x} '
          f'({span // (1 << 30)} GiB), ADT owns 0x{seen["owned"]:x} bytes '
          f'with {seen["excluded"]}/{seen["outside"]} ranges, vnodes {seen["vnodes"]}')


if __name__ == '__main__':
    main()
