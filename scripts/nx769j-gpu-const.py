#!/usr/bin/env python3
"""Compare the numeric constants hw_init writes with the pinned Linux sources.

The port writes these values into the GPU and a wrong one is silent: the GPU
accepts it and misbehaves later. Each has an authority in the pinned tree, so the
comparison is mechanical:

  UCHE_TRAP_BASE         a6xx_gpu.c adreno_gpu->uche_trap_base = 0x1fffffffff000ull
  UCHE_GMEM_RANGE_MIN    a6xx_gpu.c gmem_range_min = a740 family ? SZ_16M : SZ_1M
  UCHE_GMEM_RANGE_MAX    that min plus the catalog entry's gmem minus one, for the
                         entry whose chip id the board reports
  GBIF_QSB_SIDE0..3      a6xx_gpu.c 0x00071620
  RBBM_GBIF_CLIENT_QOS   0x2120212 for a7xx
  UCHE_GBIF_GX_CONFIG    0x10240e0 for a7xx
  UCHE_CACHE_WAYS        BIT(23) for a7xx

Usage: nx769j-gpu-const.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LINUX = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/adreno'
BOARD = ROOT / 'package/gpu/GpuCommand.cpp'
CHIP_ID = 0x43051401


def linux_values():
    """The literals the pinned source assigns, as integers."""
    hw = (LINUX / 'a6xx_gpu.c').read_text(errors='replace')
    cat = (LINUX / 'a6xx_catalog.c').read_text(errors='replace')
    out = {}
    match = re.search(r'uche_trap_base\s*=\s*(0x[0-9a-fA-F]+)ull', hw)
    if match:
        out['trap'] = int(match.group(1), 16)
    match = re.search(r'gmem_range_min\s*=\s*adreno_is_a740_family\(adreno_gpu\)\s*\?\s*SZ_16M\s*:\s*SZ_1M', hw)
    if match:
        out['range_min'] = 16 * 1024 * 1024
    for name, pattern in (('gbif_side', r'GBIF_QSB_SIDE0,\s*(0x[0-9a-fA-F]+)'),
                          ('gbif_gx', r'UCHE_GBIF_GX_CONFIG,\s*(0x[0-9a-fA-F]+)'),
                          ('gbif_qos', r'RBBM_GBIF_CLIENT_QOS_CNTL,\s*\n?\s*adreno_is_a7xx\(adreno_gpu\)\s*\?\s*(0x[0-9a-fA-F]+)')):
        found = re.search(pattern, hw)
        if found:
            out[name] = int(found.group(1), 16)
    if re.search(r'UCHE_CACHE_WAYS,\s*BIT\(23\)', hw):
        out['cache_ways'] = 1 << 23
    out['gmem'] = catalog_gmem(cat, CHIP_ID)
    return out


def catalog_gmem(text, chip_id):
    """The .gmem of the catalog entry that lists chip_id, as a byte count."""
    blocks = text.split('{\n\t\t.chip_ids')
    for block in blocks[1:]:
        if '0x%08x' % chip_id not in block.split('},')[0]:
            continue
        match = re.search(r'\.gmem\s*=\s*([0-9\s*+SZ_KM]+),', block)
        if not match:
            continue
        scale = {'SZ_1M': 1 << 20, 'SZ_2M': 2 << 20, 'SZ_4M': 4 << 20, 'SZ_8M': 8 << 20,
                 'SZ_16M': 16 << 20, 'SZ_256K': 1 << 18, 'SZ_512K': 1 << 19, 'SZ_128K': 1 << 17}
        total = 0
        for part in match.group(1).split('+'):
            product = 1
            for factor in re.findall(r'SZ_[0-9]+[KM]|[0-9]+', part):
                product *= scale[factor] if factor in scale else int(factor)
            total += product
        return total
    return None


def board_values():
    """The integers the board writes, keyed the way the authorities are."""
    text = BOARD.read_text(errors='replace')
    out = {}
    match = re.search(r'wr64\(A740_UCHE_TRAP_BASE,\s*(0x[0-9a-fA-F]+)ull\)', text)
    if match:
        out['trap'] = int(match.group(1), 16)
    match = re.search(r'wr64\(A740_UCHE_GMEM_RANGE_MIN,\s*(0x[0-9a-fA-F]+)\)', text)
    if match:
        out['range_min'] = int(match.group(1), 16)
    match = re.search(r'wr64\(A740_UCHE_GMEM_RANGE_MAX,\s*0x[0-9a-fA-F]+\s*\+\s*(\d+)\s*\*\s*(0x[0-9a-fA-F]+)\s*-\s*1\)', text)
    if match:
        out['range_max'] = out.get('range_min', 0) + int(match.group(1)) * int(match.group(2), 16) - 1
    match = re.search(r'kGbifQsbSideValue\s*=\s*(0x[0-9a-fA-F]+)', text)
    if match:
        out['gbif_side'] = int(match.group(1), 16)
    match = re.search(r'gpuWrite\(A740_RBBM_GBIF_CLIENT_QOS_CNTL,\s*(0x[0-9a-fA-F]+)\)', text)
    if match:
        out['gbif_qos'] = int(match.group(1), 16)
    match = re.search(r'gpuWrite\(A740_UCHE_GBIF_GX_CONFIG,\s*(0x[0-9a-fA-F]+)\)', text)
    if match:
        out['gbif_gx'] = int(match.group(1), 16)
    match = re.search(r'gpuWrite\(A740_UCHE_CACHE_WAYS,\s*1u\s*<<\s*(\d+)\)', text)
    if match:
        out['cache_ways'] = 1 << int(match.group(1))
    return out


def compare(authority, board):
    """(name, expected, actual, ok) for every key both sides carry."""
    rows = []
    for name in sorted(set(authority) & set(board)):
        value = authority[name]
        if name == 'gmem':
            continue
        expected = value
        rows.append((name, expected, board[name], expected == board[name]))
    if authority.get('gmem') and 'range_max' in board:
        expected = authority['range_min'] + authority['gmem'] - 1
        rows.append(('range_max', expected, board['range_max'], expected == board['range_max']))
    return rows


def selftest():
    text = '{\n\t\t.chip_ids = ADRENO_CHIP_IDS(0x43051401), /* "C520v2" */\n\t\t.gmem = 3 * SZ_1M,\n\t},'
    assert catalog_gmem(text, 0x43051401) == 3 << 20, catalog_gmem(text, 0x43051401)
    assert catalog_gmem(text, 0x11111111) is None
    rows = compare({'trap': 1, 'gmem': 3 << 20, 'range_min': 16 << 20}, {'trap': 1, 'range_min': 16 << 20, 'range_max': (16 << 20) + (3 << 20) - 1})
    assert all(ok for _n, _e, _a, ok in rows), rows
    rows = compare({'trap': 1}, {'trap': 2})
    assert rows and rows[0][3] is False, rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    authority = linux_values()
    board = board_values()
    rows = compare(authority, board)
    if not rows:
        print('no comparable constants found')
        return 1
    failed = 0
    for name, expected, actual, ok in rows:
        print('  %-11s %#012x %#012x %s' % (name, expected, actual, 'agree' if ok else 'DIFFER'))
        failed += 0 if ok else 1
    print('constants compared: %d, differ: %d' % (len(rows), failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
