#!/usr/bin/env python3
"""Report the sequence that starts the command processor, in the port and in the driver.

Three facts decide whether the engine can run at all: the microcode base is written, the ring
is attached, and the SQE is enabled. A port that writes two of the three looks complete in a
capture - the registers read back, the base is right - and the engine never executes.

The fourth fact is where the initialisation packet goes. CP_ME_INIT travels through the ring,
so it can only be executed once the engine is enabled, and the enable therefore has to come
first in the port even though the driver writes its ring base before enabling.

Usage: nx769j-cp-start.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = ROOT / 'package/gpu/GpuCommand.cpp'
CPINIT = ROOT / 'out/cdc-shot-host/NativeAdrenoCpInit.cpp.snapshot'
DRIVER = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_gpu.c'

PORT_MARKS = (
    ('sqe base in hw init', r'wr64\(A740_CP_SQE_INSTR_BASE'),
    ('sqe enabled', r'gpuWrite\(A740_CP_SQE_CNTL, 1\)'),
    ('ring attached', r'gRing\.attach\('),
    ('init packet queued', r'gCpInit\.run\('),
)


def positions(text, marks):
    """[(name, index or None)] for each mark, by first occurrence."""
    return [(name, (match.start() if (match := re.search(pattern, text)) else None))
            for name, pattern in marks]


def judge(found):
    """(ok, [lines]) - the SQE has to be enabled after the ring exists and before the packet."""
    where = dict(found)
    lines = []
    missing = [name for name, index in found if index is None]
    for name in missing:
        lines.append('%-22s ABSENT' % name)
    if missing:
        return False, lines
    order = sorted(where, key=lambda name: where[name])
    lines.append('order: ' + ' -> '.join(order))
    ok = where['ring attached'] < where['sqe enabled'] < where['init packet queued']
    if not ok:
        lines.append('the enable must follow the ring and precede the queued packet')
    return ok, lines


def driver_order(text):
    """The driver's order for the two writes it makes directly."""
    marks = (('sqe base', r'CP_SQE_INSTR_BASE'), ('ring base', r'CP_RB_BASE'),
             ('sqe enabled', r'CP_SQE_CNTL, 1\)'))
    found = positions(text, marks)
    return ' -> '.join(name for name, index in sorted(found, key=lambda pair: pair[1] or 0))


def selftest():
    good = 'gRing.attach(&rio) ; gpuWrite(A740_CP_SQE_CNTL, 1); gCpInit.run(&rio)'
    found = positions(good, PORT_MARKS)
    ok, lines = judge(found)
    assert not ok and any('ABSENT' in line for line in lines), lines
    full = ('wr64(A740_CP_SQE_INSTR_BASE, x); gRing.attach(&rio); '
            'gpuWrite(A740_CP_SQE_CNTL, 1); gCpInit.run(&rio);')
    ok, lines = judge(positions(full, PORT_MARKS))
    assert ok, lines
    early = ('wr64(A740_CP_SQE_INSTR_BASE, x); gpuWrite(A740_CP_SQE_CNTL, 1); '
             'gRing.attach(&rio); gCpInit.run(&rio);')
    ok, lines = judge(positions(early, PORT_MARKS))
    assert not ok and 'must follow the ring' in lines[-1], lines
    assert driver_order('A CP_SQE_INSTR_BASE B CP_RB_BASE C CP_SQE_CNTL, 1)') == \
        'sqe base -> ring base -> sqe enabled'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    port = PORT.read_text(errors='replace')
    ok, lines = judge(positions(port, PORT_MARKS))
    for line in lines:
        print(line)
    init = CPINIT.read_text(errors='replace')
    writes_base = bool(re.search(r'CpSqeInstrBase', init))
    queues = bool(re.search(r'ring->submit', init))
    print('the init component rewrites the microcode base: %s' % ('yes' if writes_base else 'no'))
    print('the init component queues its packet: %s' % ('yes' if queues else 'no'))
    driver = DRIVER.read_text(errors='replace')
    print('driver order: %s' % driver_order(driver))
    print('the port starts the engine correctly' if ok else 'the port cannot start the engine')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())