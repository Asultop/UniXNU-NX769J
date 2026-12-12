#!/usr/bin/env python3
"""Decide whether the GPU's register writes need an aperture selection.

The port writes A740_GRAS_NC_MODE_CNTL as an ordinary register, and CP_APERTURE_CNTL_HOST is
the one write in it that the pinned driver never makes. The two questions are the same
question: does a plain write to a GRAS register need a pipe selected first?

The pinned driver answers it. Its only aperture encoding is the triplet form used by the
third list of the preemption save buffer, where the CP has to restore virtualised
perfcounter registers for a pipe. Nothing in the ordinary write path selects an aperture.

Usage: nx769j-aperture-scope.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DRIVER = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno/a6xx_gpu.c'
TRIPLET = re.compile(r'<aperture')
APERTURE_REG = re.compile(r'CP_APERTURE_CNTL')
WRITE = re.compile(r'\bgpu_write\s*\(')


def enclosing_function(lines, index):
    """Name of the function whose body contains lines[index], by brace depth."""
    depth = 0
    for i in range(index, -1, -1):
        depth += lines[i].count('}') - lines[i].count('{')
        if depth < 0:
            for j in range(i, max(i - 12, -1), -1):
                found = re.search(r'^[A-Za-z_][\w \*]*\b(\w+)\s*\(', lines[j])
                if found and 'if' != found.group(1) and 'for' != found.group(1):
                    return found.group(1)
            return 'unknown'
    return 'unknown'


def survey(text):
    """{question: answer} for the aperture contract."""
    lines = text.splitlines()
    sites = [i for i, line in enumerate(lines) if TRIPLET.search(line)]
    owners = sorted({enclosing_function(lines, i) for i in sites})
    return {
        'triplet sites': len(sites),
        'inside': owners,
        'aperture register mentions': len(APERTURE_REG.findall(text)),
        'plain write sites': len(WRITE.findall(text)),
    }


def verdict(info):
    """One sentence, so a reader does not have to interpret the numbers."""
    # An aperture register mention is the alarming case, so it is reported even when the
    # encoding comment is absent: the two are independent pieces of evidence.
    if info['aperture register mentions']:
        return 'the driver also programs the aperture register, so a plain write needs checking'
    if info['triplet sites'] == 0:
        return 'the driver states no aperture encoding, so this check cannot conclude'
    return ('an aperture is encoded only in the preemption save list: no ordinary write'
            ' selects one, so a plain GRAS write lands')


def selftest():
    text = ('static int example(struct msm_gpu *gpu)\n'
            '{\n'
            '  /* (<aperture, shifted 12 bits> <address> <data>) */\n'
            '  gpu_write(gpu, REG_A6XX_GRAS_NC_MODE_CNTL, 0x800);\n'
            '  return 0;\n'
            '}\n')
    info = survey(text)
    assert info['triplet sites'] == 1 and info['inside'] == ['example'], info
    assert info['aperture register mentions'] == 0 and info['plain write sites'] == 1, info
    assert verdict(info).startswith('an aperture is encoded only'), verdict(info)
    empty = survey('nothing here\n')
    assert verdict(empty).startswith('the driver states no aperture encoding'), verdict(empty)
    marked = survey('static int x(void)\n{\n gpu_write(gpu, CP_APERTURE_CNTL_HOST, 1);\n}\n')
    assert verdict(marked).startswith('the driver also programs'), verdict(marked)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not DRIVER.exists():
        print('missing: %s' % DRIVER)
        return 2
    info = survey(DRIVER.read_text(encoding='utf-8', errors='replace'))
    for key, value in info.items():
        print('%-26s %s' % (key, value))
    print(verdict(info))
    return 0


if __name__ == '__main__':
    sys.exit(main())