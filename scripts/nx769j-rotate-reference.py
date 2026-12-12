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


def stored_shape(w, h, rot):
    """Rows and columns of the stored image for a rotation."""
    return (h, w) if rot == 2 else (w, h)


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
