"""List the symbols the rotation worker takes from each missing path.

An import line says which module is missing, not what the module has to provide. Qualified paths
are exact: Type::Variant appears in the source and cannot be confused with anything else. Method
names are reported separately and labelled as candidates, because a call on a receiver does not
name the receiver's type.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCES = ROOT / 'package/gpu/metal'

USE = re.compile(r'^use\s+([A-Za-z0-9_:{},\s]+?);', re.M)
QUALIFIED = re.compile(r'\b([A-Z][A-Za-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)')
CALL = re.compile(r'\.([a-z_][A-Za-z0-9_]*)\s*\(')


def imports(text):
    """[(crate, [names])] from the use lines, names without the module path."""
    found = []
    for match in USE.finditer(text):
        path = match.group(1).split(' as ')[0].replace(' ', '').replace(chr(10), '')
        parts = [part for part in path.split('::') if part]
        if not parts:
            continue
        crate = parts[0]
        last = parts[-1]
        if last.startswith('{'):
            names = [part.strip() for part in last[1:-1].split(',') if part.strip()]
        elif len(parts) > 1:
            names = [last]
        else:
            names = [crate]
        found.append((crate, [name for name in names if name]))
    return found


def qualified(text):
    """type -> sorted variants the source names."""
    table = {}
    for kind, name in QUALIFIED.findall(text):
        table.setdefault(kind, set()).add(name)
    return {kind: sorted(names) for kind, names in table.items()}


def contract(text, skip_stdlib=True):
    """(type, variants, uses) for each imported type, plus the candidate methods."""
    table = qualified(text)
    rows = []
    for crate, names in imports(text):
        if skip_stdlib and crate == 'std':
            continue
        for name in names:
            variants = table.get(name, [])
            rows.append((crate, name, variants, len(variants)))
    methods = sorted(set(CALL.findall(text)))
    return rows, methods


def selftest():
    source = chr(10).join([
        'use crate::resources::{Buffer, ResourceOptions};',
        'use metal2vulkan::metal::{PixelFormat, TextureType};',
        'use std::sync::Arc;',
        'let format = PixelFormat::Bgra8Unorm;',
        'let kind = TextureType::Type2D;',
        'let options = ResourceOptions::StorageModePrivate;',
        'buffer.did_modify_range();',
    ])
    rows, methods = contract(source)
    names = {name for _, name, _, _ in rows}
    assert names == {'Buffer', 'ResourceOptions', 'PixelFormat', 'TextureType'}, names
    by_name = {name: variants for _, name, variants, _ in rows}
    assert by_name['PixelFormat'] == ['Bgra8Unorm'], by_name
    assert by_name['TextureType'] == ['Type2D'], by_name
    assert by_name['ResourceOptions'] == ['StorageModePrivate'], by_name
    assert by_name['Buffer'] == [], by_name
    assert methods == ['did_modify_range'], methods
    assert 'Arc' not in names, names

    # A type that only appears on the left of a use line must not borrow another's variants.
    alone = 'use a::One;' + chr(10) + 'use b::Two;' + chr(10) + 'One::Alpha();'
    rows, methods = contract(alone, skip_stdlib=False)
    by_name = {name: variants for _, name, variants, _ in rows}
    assert by_name['One'] == ['Alpha'], by_name
    assert by_name['Two'] == [], by_name
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--source')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    paths = [Path(args.source).resolve()] if args.source else sorted(SOURCES.rglob('*.rs'))
    missing = 0
    for path in paths:
        text = path.read_text(encoding='utf-8', errors='replace')
        rows, methods = contract(text)
        if not rows:
            continue
        print(path.name)
        for crate, name, variants, count in rows:
            listing = ', '.join(variants) if variants else '-'
            print('  %-22s %-26s %2d variant(s)  %s' % (crate, name, count, listing))
            missing += 1 if not variants else 0
        print('  %d type(s) with no qualified use; %d candidate method(s)' % (missing, len(methods)))
        if methods:
            print('    ' + ', '.join(methods[:12]))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
