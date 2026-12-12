"""Check the short-pitch flag against what the mapping actually does to a logical row.

The flag is documented as the reason direct row access must be refused. Two things are worth knowing:
whether the condition catches every rotation whose rows are strided, and whether anything in the
package reads the flag at all.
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
FLAG = re.compile(r'row_pitch_short:\s*([^,]+),')


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row_shape(module, width, height, rotation, bpp=4):
    """How stepping x moves through the stored image: ascending, descending or strided."""
    if width < 2:
        # A row of one texel has no steps to be interrupted.
        return 'ascending'
    rows, cols = module.stored_shape(width, height, rotation)
    stride = cols * bpp
    verdicts = set()
    for y in (0, height // 2):
        indices = []
        for x in range(width):
            sx, sy = module.map_xy(x, y, width, height, rotation, False)
            indices.append(sy * stride + sx * bpp)
        steps = {later - earlier for earlier, later in zip(indices, indices[1:])}
        if steps == {bpp}:
            verdicts.add('ascending')
        elif steps == {-bpp}:
            verdicts.add('descending')
        else:
            verdicts.add('strided')
    return verdicts.pop() if len(verdicts) == 1 else 'mixed'


def row_contiguous(shape):
    """A row is reachable as one copy only when it is contiguous either way round."""
    return shape in ('ascending', 'descending')


def needed_unsafe(module, width, height, rotation, bpp=4):
    """What a caller actually needs to know: rows cannot be copied as one run."""
    return not row_contiguous(row_shape(module, width, height, rotation, bpp))


def proposed_guard(rotation, width):
    """The guard the measurement supports: every quarter turn wider than one texel."""
    return rotation in (1, 3, 4) and width > 1

def flag_rule(bytes_per_row, logical_row):
    """The condition the module uses, kept in one place so a change shows up here."""
    return bytes_per_row < logical_row


def judge(module, cases, bpp=4):
    rows = []
    for width, height, rotation in cases:
        stored_rows, stored_cols = module.stored_shape(width, height, rotation)
        shortest = stored_cols * bpp
        shape = row_shape(module, width, height, rotation, bpp)
        strided = not row_contiguous(shape)
        for short in (True, False):
            bytes_per_row = (width * bpp - bpp) if short else (stored_cols * bpp)
            if bytes_per_row < shortest:
                continue
            flag = flag_rule(bytes_per_row, width * bpp)
            rows.append((width, height, rotation, bytes_per_row, strided, flag, strided == flag))
    return rows


def consumers(text):
    """Lines that read the flag, other than the field, its comment and its own test."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if 'row_pitch_short' not in line:
            continue
        if 'pub row_pitch_short' in line or 'row_pitch_short:' in line or 'assert!' in line:
            continue
        if line.strip().startswith('///'):
            continue
        found.append((number, line.strip()))
    return found


def selftest():
    module = reference_module(REFERENCE)
    assert row_shape(module, 8, 4, 3) == 'strided', row_shape(module, 8, 4, 3)
    assert row_shape(module, 8, 4, 2) == 'descending', row_shape(module, 8, 4, 2)
    assert not row_contiguous('strided') and row_contiguous('descending')
    rows = judge(module, [(8, 4, 2)])
    assert all(ok for *_, ok in rows), rows
    # A portrait logical over a landscape stored image is the case the flag misses.
    rows = judge(module, [(4, 8, 3)])
    assert any(not ok for *_, ok in rows), rows

    # The proposed guard has to agree with the measurement everywhere, including the case the
    # current flag misses and the half turn both call safe.
    module = reference_module(REFERENCE)
    disagreements = []
    for width, height in ((2688, 1216), (1216, 2688), (640, 480), (480, 640), (1, 1)):
        for rotation in (1, 2, 3, 4):
            want = needed_unsafe(module, width, height, rotation)
            got = proposed_guard(rotation, width)
            if want != got:
                disagreements.append((width, height, rotation, want, got))
    assert not disagreements, disagreements

    # And the current flag has to be shown failing on the portrait quarter turn, or this whole
    # comparison is about nothing.
    missed = [
        (width, height, rotation)
        for width, height in ((1216, 2688),)
        for rotation in (1, 3)
        if not flag_rule(height * 4, width * 4) and needed_unsafe(module, width, height, rotation)
    ]
    assert missed == [(1216, 2688, 1), (1216, 2688, 3)], missed
    assert consumers('let x = plan.row_pitch_short;') == [(1, 'let x = plan.row_pitch_short;')]
    assert consumers('    pub row_pitch_short: bool,') == []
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
    cases = [(2688, 1216, 3), (1216, 2688, 3), (2688, 1216, 1), (1216, 2688, 1), (640, 480, 2)]
    rows = judge(module, cases)
    wrong = 0
    for width, height, rotation, bytes_per_row, strided, flag, ok in rows:
        print('%4dx%-4d rot %d pitch %5d  rows strided %-5s flag %-5s %s'
              % (width, height, rotation, bytes_per_row, strided, flag, 'agree' if ok else 'disagree'))
        wrong += 0 if ok else 1
    used = consumers(text)
    print('flag is read in %d place(s) outside its own definition and test' % len(used))
    for number, line in used:
        print('  line %d: %s' % (number, line))
    print('%d case(s), %d disagree' % (len(rows), wrong))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
