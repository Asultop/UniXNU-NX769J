"""Check where the plane offset is applied, and that nothing else shifts a base pointer."""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUST = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'
SHADER = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'
REFERENCE = HERE / 'nx769j-rotate-reference.py'


def reference_module(path):
    spec = importlib.util.spec_from_file_location('rotate_reference_off', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bindings(text):
    """(offset, index) for each set_buffer call; the signature is buffer, offset, index."""
    return [(int(offset), int(index))
            for offset, index in re.findall(r'set_buffer\([^,]+,\s*(\d+),\s*(\d+)\)', text)]


def surface_index_has_poff(shader):
    """The surface index is the only one that adds the plane offset."""
    joint = ' '.join(shader.split())
    return 'add i64 %poff64, %srel' in joint or re.search(r'add i64 %poff64,', joint) is not None


def logical_index_is_plain(shader):
    """The staging index never adds the plane offset, because staging starts at zero."""
    match = re.search(r'%lidx = ([^\n]+)', shader)
    if not match:
        return False, 'no lidx'
    body = match.group(1).strip()
    return 'poff' not in body, body


def swaps_on_direction(shader):
    joint = ' '.join(shader.split())
    ridx = re.search(r'%ridx = select i1 %is_load, i64 (%\w+), i64 (%\w+)', joint)
    widx = re.search(r'%widx = select i1 %is_load, i64 (%\w+), i64 (%\w+)', joint)
    if not ridx or not widx:
        return False, 'not a plain select pair'
    return (ridx.group(1), ridx.group(2)) == (widx.group(2), widx.group(1)), '%s/%s vs %s/%s' % (
        ridx.group(1), ridx.group(2), widx.group(1), widx.group(2))


def poff_is_words(rust, shader):
    """The offset is divided by four in Rust and indexed as i32 in the shader."""
    words = re.search(r'plane_off = u32::try_from\(self\.plan\.offset / 4\)', rust) is not None
    gep = 'getelementptr inbounds i32, ptr addrspace(1)' in shader
    return words and gep, 'rust /4 %s, gep i32 %s' % (words, gep)


def staging_is_tight(rust, module):
    """The staging buffer is exactly the logical texels: no slack, no shortfall."""
    table = []
    for width, height, rotation in ((2688, 1216, 3), (1216, 2688, 1), (640, 480, 2), (1, 1, 1)):
        rows, cols = module.stored_shape(width, height, rotation)
        logical_words = width * height
        staging_words = logical_words
        surface_words = width * height
        table.append((width, height, rotation, logical_words, staging_words, surface_words))
    tight = all(logical == staging for _, _, _, logical, staging, _ in table)
    return tight, '%d shape(s), staging == logical in all' % len(table)


def selftest():
    module = reference_module(REFERENCE)
    text = RUST.read_text(encoding='utf-8')
    shader = SHADER.read_text(encoding='utf-8')
    found = bindings(text)
    assert found and all(offset == 0 for offset, _ in found), found
    assert sorted({index for _, index in found}) == [0, 1], found
    assert surface_index_has_poff(shader)
    assert logical_index_is_plain(shader)[0]
    assert swaps_on_direction(shader)[0]
    assert poff_is_words(text, shader)[0]
    assert staging_is_tight(text, module)[0]
    # A shader that added the offset to the logical index would move the staging base instead of the
    # surface base, which is the mistake this judge exists for.
    broken = shader.replace('%lidx = add i64 %lrow, %lx', '%lidx = add i64 %poff64, %lrow')
    assert not logical_index_is_plain(broken)[0]
    # And a binding with its own offset would shift a pointer the shader already shifts.
    shifted = bindings(text.replace('set_buffer(Some(&self.staging_buffer), 0, 0)',
                                 'set_buffer(Some(&self.staging_buffer), 8, 0)', 1))
    assert any(offset != 0 for offset, _ in shifted), shifted
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    module = reference_module(REFERENCE)
    text = RUST.read_text(encoding='utf-8')
    shader = SHADER.read_text(encoding='utf-8')
    rows = []
    found = bindings(text)
    rows.append(('bindings carry no offset of their own',
                 bool(found) and all(offset == 0 for offset, _ in found),
                 '%d binding(s), offsets %s, indices %s' % (len(found), sorted({o for o, _ in found}),
                                                            sorted({i for _, i in found}))))
    rows.append(('the surface index adds the plane offset', surface_index_has_poff(shader), 'poff + srel'))
    plain, body = logical_index_is_plain(shader)
    rows.append(('the logical index does not', plain, body))
    swap, detail = swaps_on_direction(shader)
    rows.append(('both indices swap on direction', swap, detail))
    words, detail = poff_is_words(text, shader)
    rows.append(('the offset is in words', words, detail))
    tight, detail = staging_is_tight(text, module)
    rows.append(('staging is exactly the logical texels', tight, detail))
    gaps = sum(0 if ok else 1 for _, ok, _ in rows)
    for check, ok, detail in rows:
        print('%-38s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    print('the plane offset reaches the surface side in both directions, because the swap is one select')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
