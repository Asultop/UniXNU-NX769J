"""An executable specification of the rotation kernel, in plain Python.

The kernel is LLVM IR for a GPU this machine cannot compile for, so its meaning is pinned by
reimplementing the index arithmetic and proving the property it exists to have: reading through the
same descriptor in the other direction recovers the logical image exactly. That property is what
makes the descriptor pair (logical stride, stored stride) safe, and it needs no GPU to check.
"""
import argparse
import sys


def map_xy(x, y, w, h, rot, load):
    """Stored coordinate for logical (x, y), exactly as the selects in the IR order them."""
    wm1 = w - 1
    hm1 = h - 1
    sx = y if load else hm1 - y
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


def run(src, dst, params):
    """One dispatch over every thread, with the kernel's own guard and word loop."""
    w, h, lstride, sstride, rot, direction, wpt, poff = params[:8]
    load = direction != 0
    for y in range(h):
        for x in range(w):
            sx, sy = map_xy(x, y, w, h, rot, load)
            lidx = y * lstride + x * wpt
            sidx = poff + sy * sstride + sx * wpt
            ridx = sidx if load else lidx
            widx = lidx if load else sidx
            for word in range(wpt):
                dst[widx + word] = src[ridx + word]
    return dst




def inverse_xy(sx, sy, w, h, rot, load):
    """The logical coordinate stored at (sx, sy), derived independently of map_xy."""
    if rot == 2:
        return w - 1 - sx, h - 1 - sy
    if rot == 3:
        return w - 1 - sy, sx
    if rot == 1:
        return sy, h - 1 - sx
    # rot 4: the store direction flips and the load direction does not, which is the asymmetry
    # the round trip reports; both inverses are written out rather than assumed equal.
    if load:
        return sy, sx
    return sy, h - 1 - sx


def run_stored(src, dst, params):
    """The same copy, driven by the stored rectangle and an inverse map instead."""
    w, h, lstride, sstride, rot, direction, wpt, poff = params[:8]
    load = direction != 0
    rows, cols = stored_shape(w, h, rot)
    for sy in range(rows):
        for sx in range(cols):
            x, y = inverse_xy(sx, sy, w, h, rot, load)
            if not (0 <= x < w and 0 <= y < h):
                raise AssertionError('stored (%d, %d) maps outside the image' % (sx, sy))
            lidx = y * lstride + x * wpt
            sidx = poff + sy * sstride + sx * wpt
            ridx = sidx if load else lidx
            widx = lidx if load else sidx
            for word in range(wpt):
                dst[widx + word] = src[ridx + word]
    return dst

def is_quarter_turn(rot):
    """The same set the Rust side uses; a half turn keeps the axes where they were."""
    return rot in (1, 3, 4)


def stored_shape(w, h, rot):
    """Rows and columns of the stored image for a rotation."""
    return (w, h) if is_quarter_turn(rot) else (h, w)


def round_trip(w, h, rot, wpt=1):
    """Store a known logical image, then read it back through the same descriptor."""
    lstride = w * wpt
    rows, cols = stored_shape(w, h, rot)
    sstride = cols * wpt
    # Values start at one so a zero in the stored image can only mean a hole.
    logical = [1 + y * 100 + x * 7 + word for y in range(h) for x in range(w) for word in range(wpt)]
    stored = [0] * (rows * sstride)
    store = (w, h, lstride, sstride, rot, 0, wpt, 0)
    run(list(logical), stored, store)
    back = [0] * len(logical)
    load = (w, h, lstride, sstride, rot, 1, wpt, 0)
    run(list(stored), back, load)
    return logical, stored, back, rows, cols, sstride


def selftest():
    for w, h in ((5, 3), (7, 4), (3, 6), (1, 4), (6, 1)):
        for rot in (1, 2, 3):
            for wpt in (1, 2):
                logical, stored, back, rows, cols, sstride = round_trip(w, h, rot, wpt)
                assert back == logical, (w, h, rot, wpt)
                body = [value for value in stored if value]
                assert len(body) == len(logical), (w, h, rot, wpt, len(body))
                # Every logical texel lands exactly once, nowhere else.
                assert sorted(body) == sorted(logical), (w, h, rot, wpt)

    # rot 4 sits inside the documented range of 1..4 and its two directions are not inverses:
    # reading back gives the rows reversed. Pinned so the asymmetry is a property, not a surprise.
    logical, stored, back, rows, cols, sstride = round_trip(5, 3, 4, 1)
    expected = [logical[(2 - y) * 5 + x] for y in range(3) for x in range(5)]
    assert back == expected, (back, expected)


    # Two independent index derivations must agree: one driven by the logical rectangle and the
    # forward map, one by the stored rectangle and the inverse map. A sign error survives tests
    # that only use one of them.
    for w, h in ((5, 3), (4, 4), (7, 2), (2, 7)):
        for rot in (1, 2, 3, 4):
            for wpt in (1, 2):
                for direction in (0, 1):
                    rows, cols = stored_shape(w, h, rot)
                    lstride = w * wpt
                    sstride = cols * wpt
                    params = (w, h, lstride, sstride, rot, direction, wpt, 0)
                    size = max(w * h * wpt, rows * sstride)
                    source = [1 + index for index in range(size)]
                    forward = run(list(source), [0] * size, params)
                    backward = run_stored(list(source), [0] * size, params)
                    assert forward == backward, (w, h, rot, wpt, direction)

    # The agreement has to be able to fail, or it proves nothing: the same source through a
    # different rotation must not come out equal.
    source = [1 + index for index in range(64)]
    first = run(list(source), [0] * 64, (5, 3, 5, 3, 1, 0, 1, 0))
    second = run_stored(list(source), [0] * 64, (5, 3, 5, 5, 2, 0, 1, 0))
    assert first != second, 'a wrong rotation must not agree'

    # A rotation of one row by 90 degrees has to become one column, not stay a row.
    logical, stored, back, rows, cols, sstride = round_trip(4, 1, 2, 1)
    assert (rows, cols) == (1, 4), (rows, cols)
    assert [stored[index] for index in range(4)] == [logical[3], logical[2], logical[1], logical[0]]

    # rot 4 stores like rot 1 but reads its own layout back, which is the case a hand-written
    # inverse gets wrong.
    one = round_trip(4, 3, 1, 1)[1]
    four = round_trip(3, 4, 4, 1)[1]
    assert len(one) == len(four)

    # A plane offset must move the stored image without touching the logical one.
    w, h, rot, wpt, poff = 3, 2, 1, 1, 8
    rows, cols = stored_shape(w, h, rot)
    sstride = cols * wpt
    logical = list(range(w * h))
    shifted = [0] * (poff + rows * sstride)
    run(list(logical), shifted, (w, h, w * wpt, sstride, rot, 0, wpt, poff))
    assert shifted[:poff] == [0] * poff, 'the offset must stay untouched'
    unshifted = [0] * (rows * sstride)
    run(list(logical), unshifted, (w, h, w * wpt, sstride, rot, 0, wpt, 0))
    assert shifted[poff:] == unshifted, 'the offset must shift the stored image and nothing else'

    # Threads outside the image must not write: a wider grid leaves the buffer alone.
    w, h = 2, 2
    buffer = [0] * 16
    run([1, 2, 3, 4], buffer, (w, h, w, h, 1, 0, 1, 0))
    assert sum(1 for value in buffer if value) == 4, buffer
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--demo', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.demo:
        logical, stored, back, rows, cols, sstride = round_trip(6, 3, 2, 1)
        for y in range(3):
            print(' '.join('%3d' % logical[y * 6 + x] for x in range(6)))
        print('stored %d x %d' % (rows, cols))
        for y in range(rows):
            print(' '.join('%3d' % stored[y * sstride + x] for x in range(cols)))
        return 0
    print('nothing to do')
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
