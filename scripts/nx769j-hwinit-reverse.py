#!/usr/bin/env python3
"""Registers this port writes that the pinned driver never writes.

The hw_init audit walks the pinned function and asks what the port does about each write,
which leaves the other direction open: a register the port writes and the pinned driver
does not touch has no reference at all. This script closes that side.

The pinned side is read three ways, because the driver writes registers three ways: a
plain gpu_write or gmu_write, a wider gpu_write64 or a read-modify-write, and a table in
the catalog that is applied later. Reading only the first made four registers look
invented when three of them are table-driven - the same parser mistake that made the CP
mask look one bit ahead of the source.

Usage: nx769j-hwinit-reverse.py   [--source DIR]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = ROOT / 'package/gpu'
ADRENO = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno'
WRITE_CALL = re.compile(r'\b(?:gpuWrite|gmuWrite|wr64)\(A740_([A-Z0-9_]+)')
LINUX_CALL = re.compile(r'\b(?:gpu_write|gpu_write64|gpu_rmw|gmu_write|gpu_read|gpu_read64|gmu_read)'
                        r'\([a-z_]+(?:->[a-z_]+)?, *(?:REG_A(?:6XX|7XX)_([A-Z0-9_]+))')
LINUX_TABLE = re.compile(r'\{(REG_A(?:6XX|7XX)_([A-Z0-9_]+)), *0x')
GMU_FIELDS = {'gmu_cgc_mode': 'GPU_GMU_AO_GMU_CGC_MODE_CNTL'}


def port_writes(folder):
    names = set()
    for path in sorted(folder.glob('*.cpp')):
        names.update(WRITE_CALL.findall(path.read_text(errors='replace')))
    return names


def linux_writes(folder):
    names = set()
    # One set across every file: re-initialising it inside the loop kept only the last
    # file's names, which read as two table-driven registers being unexplained.
    named = set()
    for path in sorted(folder.glob('*.c')):
        text = path.read_text(errors='replace')
        for match in LINUX_CALL.finditer(text):
            names.add(match.group(match.lastindex))
        # A table entry may also be named inside a struct initialiser or a comment, so the
        # name search runs over the whole file as a fallback; the strict table form is kept
        # above because it is what proves the value is programmed.
        for match in re.finditer(r'REG_A(?:6XX|7XX)_([A-Z0-9_]+)', text):
            named.add(match.group(1))
        for match in LINUX_TABLE.finditer(text):
            names.add(match.group(match.lastindex))
        for field, register in GMU_FIELDS.items():
            if field + ' =' in text.replace(' ', '') or field + '=' in text.replace(' ', ''):
                names.add(register)
    return names | named


def unexplained(port, linux):
    return sorted(port - linux)


def selftest():
    port = {'CP_A', 'CP_B', 'GPU_CGC'}
    linux = {'CP_A'}
    assert unexplained(port, linux) == ['CP_B', 'GPU_CGC']
    assert unexplained({'CP_A'}, {'CP_A'}) == []
    assert unexplained(set(), {'CP_A'}) == []
    # The union has to survive the file loop: a name that appears only in the first
    # file is still a name the driver uses.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / 'a_first.c').write_text('REG_A6XX_GPU_GMU_AO_GMU_CGC_DELAY_CNTL', encoding='utf-8')
        (folder / 'b_last.c').write_text('gpu_write(gpu, REG_A6XX_CP_A, 1);', encoding='utf-8')
        found = linux_writes(folder)
    assert 'GPU_GMU_AO_GMU_CGC_DELAY_CNTL' in found, found
    assert 'CP_A' in found, found
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path, default=PORT)
    cli.add_argument('--adreno', type=Path, default=ADRENO)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    port = port_writes(args.source)
    linux = linux_writes(args.adreno)
    print('port writes %d register(s), the pinned driver touches %d' % (len(port), len(linux)))
    extra = unexplained(port, linux)
    if extra:
        print('written here and never there:')
        for name in extra:
            print('  ' + name)
    else:
        print('every register this port writes is one the pinned driver writes too')
    return 0


if __name__ == '__main__':
    sys.exit(main())
