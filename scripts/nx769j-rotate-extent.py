"""Compare the Rust stored extent with the kernel's own shapes, and check the bound is tight.

Two sources describe the same rectangle: stored_extent in the module and the index arithmetic the
shader performs. When they disagree the buffer check passes for a smaller rectangle than the kernel
writes, which is an out-of-bounds write that no compiler and no test of either source alone finds.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'
REFERENCE = HERE / 'nx769j-rotate-reference.py'

QUARTER = re.compile(r'fn is_quarter_turn\(rotation: u8\) -> bool \{\s*matches!\(rotation, ([0-9 |]+)\)')


def quarter_turns(text):
    match = QUARTER.search(text)
    if not match:
        return []
    return [int(part) for part in re.findall(r'\d', match.group(1))]


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def judge(text, module):
    """Return (rows, mismatches) for rotations one to four."""
    turns = quarter_turns(text)
    rows = []
    mismatches = []
    for rotation in (1, 2, 3, 4):
        rows_ref, cols_ref = module.stored_shape(7, 3, rotation)
        swapped = rotation in turns
        stored_width, stored_height = (3, 7) if swapped else (7, 3)
        ok = (stored_height, stored_width) == (rows_ref, cols_ref)
        rows.append((rotation, swapped, (stored_width, stored_height), (cols_ref, rows_ref), ok))
        if not ok:
            mismatches.append(rotation)
    return rows, mismatches


def tightness(module):
    """The span the plan checks must equal the last byte the kernel writes, plus one."""
    results = []
    for width, height in ((7, 3), (5, 5), (3, 7), (1, 9)):
        for rotation in (1, 2, 3, 4):
            bpp = 4
            rows, cols = module.stored_shape(width, height, rotation)
            bytes_per_row = cols * bpp
            offset = 32
            plan_end = offset + (rows - 1) * bytes_per_row + cols * bpp
            highest = 0
            for y in range(height):
                for x in range(width):
                    sx, sy = module.map_xy(x, y, width, height, rotation, False)
                    highest = max(highest, offset + sy * bytes_per_row + (sx + 1) * bpp)
            results.append((width, height, rotation, plan_end, highest, plan_end == highest))
    return results


def selftest():
    module = reference_module(REFERENCE)
    text = 'fn is_quarter_turn(rotation: u8) -> bool { matches!(rotation, 1 | 3 | 4) }'
    rows, mismatches = judge(text, module)
    assert not mismatches, rows
    tight = tightness(module)
    assert all(ok for *_, ok in tight), [row for row in tight if not row[-1]]

    # Dropping four from the quarter turns is the real-world mistake: the extent then describes a
    # rectangle the kernel writes past.
    dropped = 'fn is_quarter_turn(rotation: u8) -> bool { matches!(rotation, 1 | 3) }'
    rows, mismatches = judge(dropped, module)
    assert mismatches == [4], mismatches
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = Path(SOURCE).read_text(encoding='utf-8', errors='replace')
    module = reference_module(REFERENCE)
    rows, mismatches = judge(text, module)
    for rotation, swapped, rust, kernel, ok in rows:
        print('rotation %d  swapped %-5s rust width x height %d x %d  kernel rows x cols %d x %d  %s'
              % (rotation, swapped, rust[0], rust[1], kernel[0], kernel[1], 'ok' if ok else 'mismatch'))
    tight = tightness(module)
    worst = [row for row in tight if not row[-1]]
    print('quarter turns %s' % quarter_turns(text))
    print('%d shape(s), %d mismatch(es); %d bound(s), %d loose'
          % (len(rows), len(mismatches), len(tight), len(worst)))
    for width, height, rotation, plan_end, highest, _ in tight:
        if plan_end != highest:
            print('  %dx%d rotation %d plan end %d kernel end %d' % (width, height, rotation, plan_end, highest))
    return 0 if not mismatches and not worst else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
