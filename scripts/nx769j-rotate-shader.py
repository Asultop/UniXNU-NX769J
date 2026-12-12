"""Evaluate the index arithmetic in the shader IR and compare it with the reference kernel.

The reference implementation was written from this IR, which makes a comparison between them
circular unless the IR is read as a file. This reads the select chain out of the .ll text and runs
it, so a shader edited without touching the reference shows up as a disagreement.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHADER = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'
REFERENCE = HERE / 'nx769j-rotate-reference.py'

PARAM = re.compile(r'%([a-z_0-9]+) = getelementptr inbounds i32, ptr addrspace\(2\) %p, i64 (\d+)')
LOAD = re.compile(r'%([a-z_0-9]+) = load i32, ptr addrspace\(2\) %([a-z_0-9]+), align 4')
EXTRACT = re.compile(r'%([a-z_0-9]+) = extractelement <2 x i32> %gid, i64 (\d)')
ICMP = re.compile(r'%([a-z_0-9]+) = icmp (ult|eq|ne) i32 (%?[a-z_0-9]+), (?:i32 )?(%?[a-z_0-9-]+)')
SELECT = re.compile(r'%([a-z_0-9]+) = select i1 (%?[a-z_0-9]+), i(?:32|64) (%?[a-z_0-9]+), i(?:32|64) (%?[a-z_0-9]+)')
ARITH = re.compile(r'%([a-z_0-9]+) = (add|sub|mul) i32 (%?[a-z_0-9]+), (%?[a-z_0-9-]+)')
ZEXT = re.compile(r'%([a-z_0-9]+) = zext i32 %([a-z_0-9]+) to i64')
WIDE = re.compile(r'%([a-z_0-9]+) = (add|sub|mul) i64 (%?[a-z_0-9]+), (%?[a-z_0-9]+)')


def evaluate(text, params, gid):
    """Run the arithmetic and selects in the order the file states them."""
    slots = {}
    for name, index in PARAM.findall(text):
        slots[name] = ('slot', int(index))
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if (match := EXTRACT.match(line)):
            name, which = match.groups()
            values[name] = gid[int(which)]
            continue
        if (match := LOAD.match(line)):
            name, source = match.groups()
            # A load straight off %p is slot 0; the others come through a getelementptr.
            values[name] = params[slots[source][1] if source in slots else 0]
            continue
        if (match := ICMP.match(line)):
            name, kind, left, right = match.groups()
            a = operand(left, values)
            b = operand(right, values)
            values[name] = {'ult': a < b, 'eq': a == b, 'ne': a != b}[kind]
            continue
        if (match := SELECT.match(line)):
            name, cond, when_true, when_false = match.groups()
            values[name] = operand(when_true, values) if operand(cond, values) else operand(when_false, values)
            continue
        if (match := ARITH.match(line) or WIDE.match(line)):
            name, op, left, right = match.groups()
            a = operand(left, values)
            b = operand(right, values)
            values[name] = {'add': a + b, 'sub': a - b, 'mul': a * b}[op]
            continue
        if (match := ZEXT.match(line)):
            name, source = match.groups()
            values[name] = operand(source, values)
            continue
    return values


def operand(token, values):
    token = token.strip()
    if token.startswith('%'):
        return values[token[1:]]
    if token.lstrip('-').isdigit():
        return int(token)
    # A name the pattern captured without its sigil.
    return values[token]


def shader_map(text, x, y, w, h, rot, direction, wpt=2, sstride=13, poff=5):
    """The stored coordinate and whether both word indices follow the products in the file."""
    params = [w, h, w * wpt, sstride, rot, direction, wpt, poff]
    values = evaluate(text, params, (x, y))
    want_lidx = y * w * wpt + x * wpt
    want_sidx = poff + values['sy'] * sstride + values['sx'] * wpt
    return values['sx'], values['sy'], values['lidx'] == want_lidx, values['sidx'] == want_sidx


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(text, module, shapes, bpp=4):
    rows = []
    for w, h in shapes:
        for rot in (1, 2, 3, 4):
            for direction in (0, 1):
                disagreements = 0
                first = None
                for y in range(0, h, max(1, h // 7)):
                    for x in range(0, w, max(1, w // 7)):
                        sx, sy, lidx_ok, sidx_ok = shader_map(text, x, y, w, h, rot, direction)
                        want = module.map_xy(x, y, w, h, rot, direction != 0)
                        if (sx, sy) != want:
                            disagreements += 1
                            first = first or ((x, y), (sx, sy), want)
                        if not (lidx_ok and sidx_ok):
                            disagreements += 1
                rows.append((w, h, rot, 'load' if direction else 'store', disagreements, first))
    return rows


def selftest():
    text = SHADER.read_text(encoding='utf-8')
    values = evaluate(text, [4, 3, 0, 0, 1, 0, 1, 0], (2, 1))
    assert values['w'] == 4 and values['h'] == 3, values
    assert values['x'] == 2 and values['y'] == 1, values
    assert values['is_r1'] is True and values['is_r2'] is False, values
    module = reference_module(REFERENCE)
    clean = compare(text, module, [(8, 4)])
    assert sum(row[4] for row in clean) == 0, [row for row in clean if row[4]]
    # A select with its operands swapped has to disagree somewhere, or the comparison is decoration.
    # The rotation-1 select is not on the list: for a store its two operands are the same value.
    tampers = [
        ('select i1 %is_r3, i32 %y, i32 %sx_4', 'select i1 %is_r3, i32 %sx_4, i32 %y', 3),
        ('select i1 %is_r2, i32 %wm1_x, i32 %sx_3', 'select i1 %is_r2, i32 %sx_3, i32 %wm1_x', 2),
    ]
    for old, new, rotation in tampers:
        assert old in text, old
        broken = compare(text.replace(old, new), module, [(8, 4)])
        assert [row for row in broken if row[4] and row[2] == rotation], (rotation, old)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = SHADER.read_text(encoding='utf-8')
    module = reference_module(REFERENCE)
    rows = compare(text, module, [(8, 4), (4, 8), (9, 2)])
    bad = 0
    for w, h, rot, kind, disagreements, first in rows:
        print('%-3dx%-3d rot %d %-5s %s %s' % (w, h, rot, kind,
              'agree' if not disagreements else '%d disagree' % disagreements,
              '' if not first else 'first %r shader %r reference %r' % first))
        bad += 1 if disagreements else 0
    print('%d combination(s), %d disagree' % (len(rows), bad))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
