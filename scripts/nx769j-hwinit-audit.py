#!/usr/bin/env python3
"""Which a7xx hardware-init writes the port is missing.

The pinned a6xx_gpu.c is the authority for what an Adreno 7xx GPU needs before it
executes a client stream. This compares its a7xx-gated register writes with the
board's own sources by register name, so a gap is a name and not an impression.

Two defects were found this way by hand before the check existed: the CP power-up
list was one register short, and GBIF_QSB_SIDE0..3 were never started.

Usage: nx769j-hwinit-audit.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GPU = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_gpu.c'
SOURCES = ROOT / 'package/gpu'
WRITE = re.compile(r'gpu_(?:write|write64)\(gpu,\s*REG_([A-Z0-9_]+)')
A7XX = re.compile(r'adreno_is_(?:a7xx|a740_family|a730|a750)\(')



# Reviewed dispositions for writes that hw_init performs for other generations, or
# that the port performs under another name, or that a7xx deliberately skips. A new
# kernel pin that writes a register absent from this table shows up as unexplained.
DISPOSITION = {
    'CP_RB_BASE': 'NativeAdrenoRing::program writes it (0x0800, rare by design)',
    'CP_RB_CNTL': 'NativeAdrenoRing::program writes BUFSZ from ring_bytes/8 and BLKSZ from RingBlockBytes/8',
    'CP_RB_RPTR_ADDR': 'NativeAdrenoRing::program writes it and starts from the value read back',
    'RBBM_SECVID_TRUST_CNTL': 'zap fallback; the port takes the APRIV path instead',
    'CP_ROQ_THRESHOLDS_1': 'a7xx skips it (the branch tests the negation)',
    'CP_ROQ_THRESHOLDS_2': 'a7xx skips it (the branch tests the negation)',
    'CP_MEM_POOL_SIZE': 'a7xx skips it (the branch tests the negation)',
    'CP_MEM_POOL_DBG_ADDR': 'a7xx skips it (the branch tests the negation)',
    'CP_LPAC_PROG_FIFO_SIZE': 'a660 family only',
    'CP_CHICKEN_DBG': 'a660 and a702 only',
    'TPL1_BICUBIC_WEIGHTS_TABLE_0': 'a650 family and x185 only',
    'TPL1_BICUBIC_WEIGHTS_TABLE_1': 'a650 family and x185 only',
    'TPL1_BICUBIC_WEIGHTS_TABLE_2': 'a650 family and x185 only',
    'TPL1_BICUBIC_WEIGHTS_TABLE_3': 'a650 family and x185 only',
    'TPL1_BICUBIC_WEIGHTS_TABLE_4': 'a650 family and x185 only',
    'UCHE_WRITE_RANGE_MAX': 'a7xx skips it (the branch tests the negation)',
    'UCHE_FILTER_CNTL': 'a7xx skips it (the branch tests the negation)',
    'UCHE_FILTER_CNTL_1': 'a7xx skips it (the branch tests the negation)',
    'RBBM_GPR0_CNTL': 'GBIF halt path, only for a690 and later bring-up resets',
    'RBBM_VBIF_CLIENT_QOS_CNTL': 'a7xx uses the GBIF client value instead',
    'VBIF_GATE_OFF_WRREQ_EN': 'a630 only',
    'RBBM_SW_RESET_CMD': 'reset path, not bring-up',
    'VBIF_XIN_HALT_CTRL0': 'reset path, not bring-up',
    'PC_DBG_ECO_CNTL': 'guarded by prim_fifo_threshold, which the a740 data leaves unset',
    'CP_PERFCTR_CP_SEL': 'performance counter select; the port programs no perfcntr counters',
}
PATTERNS = (
    ('_ADDR_MODE_CNTL', '64-bit addressing is the a7xx default; the branch is the negation'),
)


def disposition(name):
    stem = re.sub(r'^A[67]XX_', '', name)
    if stem in DISPOSITION:
        return DISPOSITION[stem]
    for suffix, reason in PATTERNS:
        if stem.endswith(suffix):
            return reason
    return None

def a7xx_writes(text):
    """(name, a7xx_gated) for every register written inside a6xx_hw_init."""
    names, stack, inside = [], [], False
    for line in text.splitlines():
        stripped = line.strip()
        if not inside:
            if stripped.startswith('static int hw_init(') or stripped.startswith('static int a6xx_hw_init('):
                inside = True
            continue
        # Kernel style closes a top-level function with a brace in column 0, so
        # that line ends the extent without needing brace counting.
        if line.rstrip() == '}':
            break
        if stripped.startswith('if ') or stripped.startswith('} else if'):
            # A negated test selects the generations that are not a7xx, so the
            # writes inside it are the opposite of a7xx-gated.
            gated = any(stack) or (bool(A7XX.search(stripped)) and '!adreno_is' not in stripped)
            stack.append(gated)
        elif stripped.startswith('}') and stack:
            stack.pop()
            continue
        match = WRITE.search(line)
        if match:
            names.append((match.group(1), any(stack)))
    return names


def port_text(extra=()):
    paths = [path for path in sorted(SOURCES.glob('*')) if path.is_file()]
    for folder in extra:
        paths.extend(sorted(path for path in Path(folder).glob('*')
                            if path.is_file() and path.suffix in ('.cpp', '.h', '.mm')))
    return '\n'.join(path.read_text(errors='replace') for path in paths)


def split_sources(extra):
    """(implementation, headers) text for each extra directory."""
    code, heads = [port_text()], []
    for folder in extra:
        for path in sorted(Path(folder).glob('*')):
            if not path.is_file():
                continue
            if path.suffix in ('.cpp', '.mm'):
                code.append(path.read_text(errors='replace'))
            elif path.suffix == '.h':
                heads.append(path.read_text(errors='replace'))
    return '\n'.join(code), '\n'.join(heads)


def audit(text, sources):
    rows, missing = [], []
    for name, gated in a7xx_writes(text):
        stem = re.sub(r'^A[67]XX_', '', name)
        if stem in sources:
            continue
        rows.append((name, gated))
        if gated:
            missing.append(name)
    return rows, missing


def selftest():
    text = '\n'.join([
        'static int hw_init(struct msm_gpu *gpu)',
        '{',
        '\tgpu_write(gpu, REG_A6XX_ALWAYS_ONE, 1);',
        '\tif (adreno_is_a7xx(gpu)) {',
        '\t\tgpu_write(gpu, REG_A6XX_SEVEN_ONLY, 7);',
        '\t}',
        '\tgpu_write(gpu, REG_A6XX_PRESENT_HERE, 2);',
        '}',
        'static int other(void)',
        '{',
        '\tgpu_write(gpu, REG_A6XX_OUTSIDE, 3);',
        '}',
    ])
    rows, missing = audit(text, 'PRESENT_HERE')
    assert [n for n, _ in rows] == ['A6XX_ALWAYS_ONE', 'A6XX_SEVEN_ONLY'], rows
    assert missing == ['A6XX_SEVEN_ONLY'], missing
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    cli.add_argument('--also', action='append', default=[], metavar='DIR',
                     help='also scan these directories, such as the pinned component sources')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    names = a7xx_writes(GPU.read_text(errors='replace'))
    if not names:
        print('no register writes parsed from %s' % GPU)
        return 1
    rows, missing = audit(GPU.read_text(errors='replace'), port_text())
    unexplained = []
    for name, gated in rows:
        reason = disposition(name)
        if reason is None:
            unexplained.append(name)
            print('  %-36s %s  unexplained' % (name, 'a7xx-gated' if gated else 'not a7xx-gated'))
        else:
            print('  %-36s %s  %s' % (name, 'a7xx-gated' if gated else 'not a7xx-gated', reason))
    print('hw_init writes parsed: %d' % len(names))
    print('absent from package/gpu: %d, reviewed: %d, unexplained: %d'
          % (len(rows), len(rows) - len(unexplained), len(unexplained)))
    if args.also:
        text = GPU.read_text(errors='replace')
        wide, _ = audit(text, port_text(args.also))
        # A header defines the constant, it does not write the register, so the
        # two are counted apart: only implementation files write.
        sources, headers = split_sources(args.also)
        code, _ = audit(text, sources)
        print('absent with %s: %d' % (', '.join(args.also), len(wide)))
        print('written by their implementation: %d, only named in their headers: %d'
              % (len(rows) - len(code), len(code) - len(wide)))
    return 0 if not unexplained else 1


if __name__ == '__main__':
    sys.exit(main())
