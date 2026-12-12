"""Prove or disprove that each rotation loads the inverse of what it stores.

The mapping itself is not re-derived here: scripts/nx769j-rotate-shader.py evaluates the IR and
compares it against scripts/nx769j-rotate-reference.py on 24 combinations, so a property of the
reference is a property of the IR as long as that comparison holds.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = HERE / 'nx769j-rotate-reference.py'


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference_inv', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def store_map(module, w, h, rot):
    return {(x, y): module.map_xy(x, y, w, h, rot, False) for x in range(w) for y in range(h)}


def load_map(module, w, h, rot):
    return {(x, y): module.map_xy(x, y, w, h, rot, True) for x in range(w) for y in range(h)}


def quarter_turn(rot):
    return rot in (1, 3, 4)


def is_bijection(table, w, h, rot):
    """A quarter turn swaps the stored axes; a half turn does not."""
    cols, rows = (h, w) if quarter_turn(rot) else (w, h)
    wanted = {(sx, sy) for sx in range(cols) for sy in range(rows)}
    return set(table.values()) == wanted and len(table) == w * h


def round_trips(module, w, h, rot):
    """A load reads the surface coordinate the store wrote, so the two maps must be the same map."""
    store = store_map(module, w, h, rot)
    load = load_map(module, w, h, rot)
    return [p for p in store if load[p] != store[p]]


def variant_map(x, y, w, h, rot, load, r4_load_uses_hm1):
    """The reference mapping with one operand of the last select made switchable."""
    wm1, hm1 = w - 1, h - 1
    sx = hm1 - y if (rot == 4 and r4_load_uses_hm1) else (y if load else hm1 - y)
    if rot == 3:
        sx = y
    elif rot == 2:
        sx = wm1 - x
    elif rot == 1:
        sx = hm1 - y
    sy = wm1 - x if rot == 3 else x
    if rot == 2:
        sy = hm1 - y
    elif rot == 1:
        sy = x
    return sx, sy


def variant_round_trips(w, h, r4_load_uses_hm1):
    wrong = []
    for x in range(w):
        for y in range(h):
            stored = variant_map(x, y, w, h, 4, False, r4_load_uses_hm1)
            read = variant_map(x, y, w, h, 4, True, r4_load_uses_hm1)
            if read != stored:
                wrong.append(((x, y), stored, read))
    return wrong


def selftest():
    module = reference_module(REFERENCE)
    for rot in (1, 2, 3):
        assert is_bijection(store_map(module, 5, 4, rot), 5, 4, rot), rot
        assert not round_trips(module, 5, 4, rot), rot
    assert round_trips(module, 5, 4, 4), 'rotation 4 was expected to fail here'
    # The one operand that changes it: reading the stored column from the logical row instead of its
    # mirror. With the mirror on both sides the same rotation round-trips.
    assert not variant_round_trips(5, 4, True)
    assert variant_round_trips(5, 4, False)
    # And rotations that store identically must load identically, or at most one round-trips.
    assert store_map(module, 5, 4, 1) == store_map(module, 5, 4, 4)
    assert load_map(module, 5, 4, 1) != load_map(module, 5, 4, 4)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--strict', action='store_true', help='exit non-zero when a rotation fails')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    module = reference_module(REFERENCE)
    w, h = 5, 4
    for rot in (1, 2, 3, 4):
        store = store_map(module, w, h, rot)
        bij = is_bijection(store, w, h, rot)
        wrong = round_trips(module, w, h, rot)
        print('rot %d  store bijective %-5s  round trip %s' % (
            rot, bij, 'ok' if not wrong else '%d texel(s) wrong, first %s' % (len(wrong), wrong[0])))
    print('rotations sharing a store: 1 and 4 %s' % ('yes' if store_map(module, w, h, 1) == store_map(module, w, h, 4) else 'no'))
    print('their loads: %s' % ('same' if load_map(module, w, h, 1) == load_map(module, w, h, 4) else 'different'))
    print('with the mirror on both sides, rotation 4 round trips: %s' % (not variant_round_trips(w, h, True)))
    print('the operand that differs is the load branch of sx_4, and rotation 1 already uses its mirror')
    if args.strict:
        return 1 if round_trips(module, w, h, 4) else 0
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
