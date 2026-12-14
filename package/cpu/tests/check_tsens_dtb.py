#!/usr/bin/env python3
"""Compare compiled EPSS domains and TSENS banks with NX769J FDTs."""
import argparse
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts'))
from fdt import walk


def check(board, source):
    banks = {}
    zones = {}
    device = dict(walk(source.read_bytes()))
    for tree, node, fmt in ((board, '/soc/cpufreq@17d91000', '>8Q'),
                            (device, '/soc/qcom,cpufreq-hw', '>8I')):
        controller = tree[node]
        expected = tuple(v for i in range(4) for v in (0x17d91000 + 4096 * i, 4096))
        if (b'qcom,cpufreq-epss' not in controller['compatible'].split(b'\0') or
                controller.get('status', b'okay\0') != b'okay\0' or
                controller['reg-names'].split(b'\0') != [b'freq-domain%d' % i for i in range(4)] + [b''] or
                struct.unpack(fmt, controller['reg']) != expected):
            raise ValueError(f'{node}: unexpected EPSS hardware')
        for i, domain in enumerate((0, 0, 3, 3, 3, 1, 1, 2)):
            cpu = tree[f'/cpus/cpu@{i << 8:x}']
            if (int.from_bytes(cpu['reg'], 'big') != i << 8 or
                    cpu['qcom,freq-domain'] != controller['phandle'] + struct.pack('>I', domain)):
                raise ValueError(f'{node}: unexpected CPU {i} affinity or frequency domain')
    print(f'PASS {source.name} four EPSS domains, eight physical affinities')
    for bank, channels in enumerate((15, 16, 13)):
        base = 0xc228000 + 0x1000 * bank
        node = board[f'/soc/thermal-sensor@{base:x}']
        stock = device[f'/soc/tsens{bank}@{base:x}']
        for entry in (node, stock):
            if b'qcom,tsens-v2' not in entry['compatible'].split(b'\0') or entry.get('status', b'okay\0') != b'okay\0':
                raise ValueError(f'{source}: bank {bank} is unavailable')
        regs = struct.unpack('>4I', stock['reg'])
        if (regs[0], regs[2]) != (base, base - 0x6000) or regs[1] < 0xa0 + 4 * channels:
            raise ValueError(f'{source}: register mismatch on bank {bank}')
        if struct.unpack('>4Q', node['reg']) != (regs[0], 4096, regs[2], 4096):
            raise ValueError(f'board range differs on bank {bank}')
        if int.from_bytes(node['#qcom,sensors'], 'big') != channels:
            raise ValueError(f'wrong channel count on bank {bank}')
        banks[stock['phandle']] = bank
    for path, entry in device.items():
        sensor = entry.get('thermal-sensors', b'')
        if sensor[:4] in banks and len(sensor) == 8:
            channel = banks[sensor[:4]], int.from_bytes(sensor[4:], 'big')
            zones[channel] = path.rsplit('/', 1)[-1]
    groups = [(1, 4, ['cpu-0-0-0', 'cpu-0-1-0']),
              (0, 11, [f'cpu-1-{c}-{s}' for c in range(2) for s in range(2)]),
              (1, 1, [f'cpu-1-2-{s}' for s in range(3)]),
              (0, 5, [f'cpu-2-{c}-{s}' for c in range(3) for s in range(2)]),
              (2, 1, [f'gpuss-{s}' for s in range(8)])]
    for bank, first, names in groups:
        for channel, name in enumerate(names, first):
            if zones.get((bank, channel)) != name:
                raise ValueError(f'{source}: bank {bank} channel {channel} expected {name}')
    print(f'PASS {source.name} three TSENS banks, 15 CPU and 8 GPU channels')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('board', type=Path)
    cli.add_argument('sources', type=Path, nargs='+')
    args = cli.parse_args()
    board = dict(walk(args.board.read_bytes()))
    for source in args.sources:
        check(board, source)
