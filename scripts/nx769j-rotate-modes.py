"""Check every rotation value that someone actually names against the extent it writes into."""
import argparse
import glob
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/*.patch'
REFERENCE = HERE / 'nx769j-rotate-reference.py'
RUST = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'
INVERSE = HERE / 'nx769j-rotate-inverse.py'
NAMED = re.compile(r'rotation\s*[=:]\s*(\d+)')


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference_modes', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def quarter_members(text):
    """The modes the Rust side calls a quarter turn."""
    match = re.search(r'pub fn is_quarter_turn\(rotation: u8\) -> bool \{([^}]*)\}', text, re.S)
    if not match:
        return set()
    return {int(value) for value in re.findall(r'\d+', match.group(1))}


def module_named(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def named_modes(pattern):
    """Every rotation value a patch or a test spells out, with how often it appears."""
    seen = {}
    for path in sorted(glob.glob(str(pattern))):
        text = Path(path).read_text(encoding='utf-8', errors='replace')
        for match in NAMED.finditer(text):
            seen[int(match.group(1))] = seen.get(int(match.group(1)), 0) + 1
    return seen


def rust_extent(module, width, height, rotation):
    """Rows and columns the Rust side would allocate for this mode."""
    return module.stored_shape(width, height, rotation)


def touched(module, width, height, rotation, load):
    """The furthest row and column the mapping actually writes or reads."""
    top_row = top_col = 0
    for x in range(0, width, max(width // 64, 1)):
        for y in range(0, height, max(height // 64, 1)):
            sx, sy = module.map_xy(x, y, width, height, rotation, load)
            top_row = max(top_row, sy)
            top_col = max(top_col, sx)
    for x in (0, width - 1):
        for y in (0, height - 1):
            sx, sy = module.map_xy(x, y, width, height, rotation, load)
            top_row = max(top_row, sy)
            top_col = max(top_col, sx)
    return top_row + 1, top_col + 1


def guard_present(pattern):
    """The caller only builds a plan when the descriptor is rotated, so mode 0 never reaches the kernel."""
    hits = []
    for path in sorted(glob.glob(str(pattern))):
        text = Path(path).read_text(encoding='utf-8', errors='replace')
        if re.search(r'if descriptor\.rotation != 0', text):
            hits.append(Path(path).name)
    return hits


def judge(module, width, height, modes):
    rows = []
    for rotation in sorted(modes):
        extent_rows, extent_cols = rust_extent(module, width, height, rotation)
        for direction, load in (('store', False), ('load', True)):
            rows_used, cols_used = touched(module, width, height, rotation, load)
            fits = rows_used <= extent_rows and cols_used <= extent_cols
            rows.append((rotation, direction, extent_rows, extent_cols, rows_used, cols_used, fits))
    return rows


def selftest():
    module = reference_module(REFERENCE)
    rows = judge(module, 2688, 1216, {2, 3})
    assert all(fits for *_, fits in rows), [row for row in rows if not row[6]]
    # A mode the mapping rotates but the extent does not must be visible as an overflow.
    rows = judge(module, 2688, 1216, {0})
    assert any(not fits for *_, fits in rows), rows
    # The extent and the mapping agree for every quarter turn.
    for rotation in (1, 3, 4):
        extent_rows, extent_cols = rust_extent(module, 2688, 1216, rotation)
        rows_used, cols_used = touched(module, 2688, 1216, rotation, False)
        assert rows_used == extent_rows and cols_used <= extent_cols, (rotation, extent_rows, extent_cols, rows_used, cols_used)
    assert named_modes(PATCHES), 'the patches name no mode at all'
    assert quarter_members('pub fn is_quarter_turn(rotation: u8) -> bool {\n    matches!(rotation, 1 | 3)\n}') == {1, 3}
    assert quarter_members('no function here') == set()
    # The alarm has to have something to fire on: if rotation 4 ever starts round tripping this fixture
    # goes green and the requested-mode check would stop meaning anything.
    inverse = module_named(INVERSE, 'rotate_inverse_selftest')
    assert inverse.round_trips(module, 5, 4, 4), 'rotation 4 round trips now, so the alarm is dead'
    assert not inverse.round_trips(module, 5, 4, 3)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--strict', action='store_true', help='exit non-zero if a requested mode fails')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    module = reference_module(REFERENCE)
    modes = named_modes(PATCHES)
    guard = guard_present(PATCHES)
    print('modes named in the sibling patches: %s' % ', '.join('%d (%d times)' % (k, v) for k, v in sorted(modes.items())))
    for rotation, direction, extent_rows, extent_cols, rows_used, cols_used, fits in judge(module, 2688, 1216, modes):
        print('rot %d %-5s extent %4dx%-4d mapping %4dx%-4d %s' % (
            rotation, direction, extent_cols, extent_rows, cols_used, rows_used,
            'fits' if fits else 'WRITES PAST THE ALLOCATION'))
    bad = [row for row in judge(module, 2688, 1216, modes) if not row[6]]
    print('%d named mode(s), %d direction(s) outside the allocation' % (len(modes), len(bad)))
    print('mode 0 is named %d time(s), and a plan is built only when the descriptor rotation is not 0: %s'
          % (modes.get(0, 0), guard[0] if guard else 'NO GUARD FOUND'))
    print('so 0 never reaches the kernel, and the mapping that rotates it is a trap for whoever removes it')
    inverse = module_named(INVERSE, 'rotate_inverse_for_modes')
    members = quarter_members(RUST.read_text(encoding='utf-8'))
    requested = {k for k in modes if k != 0}
    print('quarter turns in the Rust: %s' % sorted(members))
    print('requested by a caller: %s' % (sorted(requested) or 'none'))
    unused = sorted((members | {2}) - requested)
    print('implemented but never requested: %s' % (unused or 'none'))
    broken = [rot for rot in sorted(requested) if inverse.round_trips(module, 2688, 1216, rot)]
    print('requested modes that do not round trip: %s' % (broken or 'none'))
    if broken:
        print('a caller has started using a mode the shader cannot round trip; that is the alarm this judge is for')
    if args.strict and broken:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
