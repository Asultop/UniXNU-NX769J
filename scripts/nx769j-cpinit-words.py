#!/usr/bin/env python3
"""Compare the CP init command stream the port submits with a7xx_cp_init.

Nothing starts the CP until it consumes CP_ME_INIT, so the packet is worth comparing
word for word against the pinned source rather than by reading. Both sides are reduced
to the same symbolic payload list, which makes a difference a position and a value:

  0x17/1  BIT27                                     CP_THREAD_CONTROL
  0x48/7  MASK 3 0x20000000 2 PWRUP_LO PWRUP_HI BIT31

Usage: nx769j-cpinit-words.py   [--component PATH] [--linux PATH]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LINUX = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_gpu.c'
FUNC = re.compile(r'static int a7xx_cp_init\(.*?\n\}', re.S)
PKT7 = re.compile(r'OUT_PKT7\(ring,\s*(\w+),\s*(\d+)\)')
RING = re.compile(r'OUT_RING\(ring,\s*([^;]+)\);')
BIT = re.compile(r'BIT\((\d+)\)')
# The first bit is assigned and the rest are or-ed in; reading only the or-ed
# ones made the port look one bit ahead of the pinned source.
MASKBIT = re.compile(r'mask\s*(?:\|=|=)\s*BIT\((\d+)\)')
WORDS = re.compile(r'words\[(\d+)\]\s*=\s*([^;]+);')
CP = {
    'CP_THREAD_CONTROL': 0x17,
    'CP_ME_INIT': 0x48,
    'CpThreadControlOpcode': 0x17,
    'CpMeInitOpcode': 0x48,
}


def token(expr):
    """One payload word reduced to a comparable token."""
    expr = expr.strip()
    if 'lower_32_bits' in expr:
        return 'PWRUP_LO'
    if 'upper_32_bits' in expr or '>>32' in expr.replace(' ', ''):
        return 'PWRUP_HI'
    if expr == 'mask' or expr.endswith('pwr_masks())'):
        return 'MASK'
    if 'meInitMask()' in expr:
        return 'MASK'
    shifted = re.fullmatch(r'1u?<<(\d+)', expr)
    if shifted:
        return 'BIT' + shifted.group(1)
    bits = BIT.findall(expr)
    if bits and '|' not in expr:
        return 'BIT' + bits[0]
    if re.fullmatch(r'0x[0-9a-fA-F]+|\d+', expr):
        return str(int(expr, 0))
    return expr


def linux_stream(path):
    """[(opcode, [payload tokens])] from a7xx_cp_init."""
    match = FUNC.search(path.read_text(errors='replace'))
    if not match:
        return None
    body = match.group(0)
    mask = 0
    for bit in MASKBIT.findall(body):
        mask |= 1 << int(bit)
    stream, order = [], []
    for line in body.splitlines():
        packet = PKT7.search(line)
        delivered = RING.search(line)
        if packet:
            order.append([CP.get(packet.group(1), packet.group(1)), int(packet.group(2)), []])
        elif delivered:
            if not order:
                return None
            order[-1][2].append('MASK' if token(delivered.group(1)) == 'MASK' else token(delivered.group(1)))
    for opcode, count, payload in order:
        stream.append((opcode, count, [str(mask) if word == 'MASK' else word for word in payload]))
    return stream


def component_stream(path):
    """[(opcode, [payload tokens])] from NativeAdrenoCpInit::run."""
    text = path.read_text(errors='replace')
    constants = dict(CP)
    for name in ('CpThreadControlOpcode', 'CpMeInitOpcode'):
        found = re.search(name + r'\s*=\s*(0x[0-9a-fA-F]+)', text)
        if found:
            constants[name] = int(found.group(1), 16)
    mask = 0
    body = re.search(r'meInitMask\(\)\s*\{\s*return\s*([^;]+);', text)
    if body:
        for bit in re.findall(r'1u<<(\d+)', body.group(1)):
            mask |= 1 << int(bit)
    words = {}
    for index, expr in WORDS.findall(text):
        if 'CpConcurrentBinDisable' in expr:
            words[int(index)] = 'BIT27'
        elif 'meInitMask()' in expr:
            words[int(index)] = 'MASK'
        elif 'pwrup_reglist_iova>>32' in expr.replace(' ', ''):
            words[int(index)] = 'PWRUP_HI'
        elif 'pwrup_reglist_iova' in expr:
            words[int(index)] = 'PWRUP_LO'
        else:
            words[int(index)] = token(expr.replace('(uint32_t)', ''))
    stream = []
    for name, count, start in re.findall(r'AdrenoPM4Type7\((\w+),\s*(\d+),\s*&words\[(\d+)\]\)', text):
        payload = [words.get(int(start) + i, '?') for i in range(1, int(count) + 1)]
        stream.append((constants.get(name, name), int(count),
                       [str(mask) if word == 'MASK' else word for word in payload]))
    return stream


def diff(port, linux):
    """One line per difference, with the position that differs."""
    rows = []
    if len(port) != len(linux):
        rows.append('packet count: port %d, linux %d' % (len(port), len(linux)))
    for index, (left, right) in enumerate(zip(port, linux)):
        if left[0] != right[0]:
            rows.append('packet %d opcode: port 0x%02x, linux 0x%02x' % (index, left[0], right[0]))
        if left[1] != right[1]:
            rows.append('packet %d length: port %d, linux %d' % (index, left[1], right[1]))
        for position, (a, b) in enumerate(zip(left[2], right[2])):
            if a != b:
                rows.append('packet %d word %d: port %s, linux %s' % (index, position + 1, a, b))
        if len(left[2]) != len(right[2]):
            rows.append('packet %d payload count: port %d, linux %d'
                        % (index, len(left[2]), len(right[2])))
    return rows


def selftest():
    assert token('BIT(27)') == 'BIT27'
    assert token('0x00000003') == '3'
    assert token('lower_32_bits(x)') == 'PWRUP_LO'
    assert token('upper_32_bits(x)') == 'PWRUP_HI'
    assert token('mask') == 'MASK'
    assert token('meInitMask()') == 'MASK'
    assert token('1u<<31') == 'BIT31'
    assert token('BIT(31)') == 'BIT31'
    left = [(0x17, 1, ['BIT27']), (0x48, 7, ['75', '3', 'PWRUP_LO'])]
    assert diff(left, left) == []
    right = [(0x17, 1, ['BIT27']), (0x48, 7, ['76', '3', 'PWRUP_LO'])]
    rows = diff(left, right)
    assert rows == ['packet 1 word 1: port 75, linux 76'], rows
    rows = diff(left[:1], left)
    assert rows[0].startswith('packet count'), rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--component', type=Path)
    cli.add_argument('--linux', type=Path, default=LINUX)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.component:
        cli.error('--component PATH pointing at a NativeAdrenoCpInit.cpp snapshot')
    linux = linux_stream(args.linux)
    port = component_stream(args.component)
    if linux is None:
        print('no a7xx_cp_init in %s' % args.linux)
        return 1
    for name, stream in (('port', port), ('linux', linux)):
        for opcode, count, payload in stream:
            print('%-6s 0x%02x/%d  %s' % (name, opcode, count, ' '.join(payload)))
    rows = diff(port, linux)
    if rows:
        for row in rows:
            print('  ' + row)
        return 1
    print('the two streams match word for word')
    return 0


if __name__ == '__main__':
    sys.exit(main())
