"""Check what grid the rotate kernel is dispatched over, and what happens outside it.

dispatch_threads covers the logical extent exactly, so no rounding happens and the guard never fires on
a correct dispatch. That makes two things worth checking: that the extent is the logical one and not the
stored one, and that the guard still exists, because it is what makes the rounded fallback safe on a
driver without non-uniform threadgroups.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'
SHADER = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'
REFERENCE = HERE / 'nx769j-rotate-reference.py'

EXTENT = re.compile(r'dispatch_threads\(\s*\[([^\]]+)\]\s*,\s*\[([^\]]+)\]\s*,?\s*\)', re.S)
GUARD = re.compile(r'%(\w+)\s*=\s*icmp ult i32 %(\w+), %(\w+)')


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dispatch(text):
    """Return (extent words, threadgroup words) from the first dispatch_threads call."""
    match = EXTENT.search(text)
    if not match:
        return None, None
    words = lambda body: [part.strip() for part in body.split(',') if part.strip()]
    return words(match.group(1)), words(match.group(2))


def extent_source(extent):
    """Name what the extent is counted in, from the words the call passes."""
    if extent is None:
        return 'no dispatch'
    names = [word.split('.')[-1] for word in extent]
    if names[:2] == ['logical_width', 'logical_height']:
        return 'logical'
    if names[:1] == ['stored_width'] or names[:2] == ['stored_width', 'stored_height']:
        return 'stored'
    return 'other: ' + ', '.join(names[:2])


def guard_terms(text):
    """The (left, right) pairs of the unsigned-less-than compares in the shader."""
    return [(left, right) for _, left, right in GUARD.findall(text)]


def resolve(word, stored, logical):
    """A number for one extent word: a literal, or a name that the plan already holds."""
    name = word.split('.')[-1]
    srows, scols = stored
    table = {'logical_width': logical[0], 'logical_height': logical[1],
             'stored_width': scols, 'stored_height': srows}
    if name in table:
        return table[name]
    return int(name) if name.isdigit() else None


def covers(extent, group, stored, logical):
    """Does the grid the call asks for reach every logical texel, and every stored texel."""
    if not group or not extent or len(extent) < 2:
        return False, False
    gw = resolve(group[0], stored, logical)
    gh = resolve(group[1], stored, logical) if len(group) > 1 else None
    w = resolve(extent[0], stored, logical)
    h = resolve(extent[1], stored, logical)
    if not all(isinstance(v, int) and v > 0 for v in (gw, gh, w, h)):
        return False, False
    width, height = logical
    srows, scols = stored
    reached_w = -(-w // gw) * gw
    reached_h = -(-h // gh) * gh
    logical_ok = reached_w >= width and reached_h >= height
    stored_ok = reached_w >= scols and reached_h >= srows
    return logical_ok, stored_ok


def selftest():
    module = reference_module(REFERENCE)
    extent, group = dispatch('enc.dispatch_threads([plan.logical_width, plan.logical_height, 1], [16, 16, 1])')
    assert extent[:2] == ['plan.logical_width', 'plan.logical_height'], extent
    assert extent_source(extent) == 'logical', extent_source(extent)
    assert extent_source(['stored_width']) == 'stored'
    assert extent_source(None) == 'no dispatch'
    assert guard_terms('  %inx = icmp ult i32 %x, %w') == [('x', 'w')]

    stored = module.stored_shape(2688, 1216, 3)
    ok, wider = covers(extent, group, stored, (2688, 1216))
    assert ok and not wider, (ok, wider)
    # A grid built from the stored extent is too small in the logical direction, which is the bug this
    # check exists to catch: rotation 3 swaps them.
    ok, wider = covers(['stored_width', 'stored_height', '1'], group, stored, (2688, 1216))
    assert ok is False, ok
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    module = reference_module(REFERENCE)
    text = SOURCE.read_text(encoding='utf-8', errors='replace')
    extent, group = dispatch(text)
    source = extent_source(extent)
    terms = guard_terms(SHADER.read_text(encoding='utf-8', errors='replace'))
    rows = []
    rows.append(('the call names its extent', extent is not None, ' '.join(extent or ['none'])))
    rows.append(('the extent is the logical one', source == 'logical', source))
    volume = 1
    for word in group or []:
        volume *= int(word) if word.isdigit() else 0
    rows.append(('the threadgroup fits the device', 0 < volume <= 1024, '%d thread(s)' % volume))
    guard_ok = ('x', 'w') in terms and ('y', 'h') in terms
    rows.append(('the shader guards both axes', guard_ok, '%d compare(s)' % len(terms)))
    logical = (2688, 1216)
    stored = module.stored_shape(logical[0], logical[1], 3)
    ok, wider = covers(extent, group, stored, logical)
    rows.append(('the grid reaches every logical texel', ok, '%dx%d over %dx%d texels' % (logical[0], logical[1], logical[0], logical[1])))
    rows.append(('the grid does not reach every stored texel', not wider,
                 'stored %dx%d needs %dx%d' % (stored[1], stored[0], stored[1], stored[0])))
    gaps = 0
    for check, good, detail in rows:
        print('%-44s %-8s %s' % (check, 'ok' if good else 'gap', detail))
        gaps += 0 if good else 1
    print('non-uniform threadgroups: not established here, and the guard is what makes the rounded'
          ' dispatch safe if the driver lacks them')
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
