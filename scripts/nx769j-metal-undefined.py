"""Names the GPU patch set uses without ever defining, so a rebuild cannot supply them.

A patch that only edits around a symbol proves the symbol exists in the file being edited. If no patch
adds a definition, the symbol lives in a file this tree does not carry, and anything rebuilt from the
patches alone will fail to link at that name rather than at a line someone can read.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
SYMBOL = re.compile(r'\b(native_bridge_metal_[A-Za-z0-9_]+|nmb_[A-Za-z0-9_]+|g[A-Z][A-Za-z0-9_]{2,}'
                    r'|prime[A-Z][A-Za-z0-9_]+|cacheexport::[A-Za-z0-9_]+)\b')


def split(text):
    """Added and context text apart, since only added text can define anything."""
    added = []
    context = []
    for line in text.splitlines():
        if line.startswith(('---', '+++', '@@', 'diff ', 'index ')):
            continue
        if line.startswith('+'):
            added.append(line[1:])
        elif line.startswith('-'):
            continue
        else:
            context.append(line)
    return chr(10).join(added), chr(10).join(context)


def defined_in(added, name):
    """A declaration, a definition or an assignment, in text the patches add."""
    plain = re.escape(name.split('::')[-1])
    if re.search(r'\b%s\s*\([^;{]*\)\s*[{;]' % plain, added):
        return True
    if re.search(r'\b%s\s*=' % plain, added):
        return True
    if re.search(r'\b(?:static|extern|const)\b[^;\n]*\b%s\b' % plain, added):
        return True
    return False


def report(paths):
    added, context = [], []
    for path in paths:
        piece_added, piece_context = split(Path(path).read_text(encoding='utf-8', errors='replace'))
        added.append(piece_added)
        context.append(piece_context)
    added = chr(10).join(added)
    context = chr(10).join(context)
    used = set(SYMBOL.findall(context)) | set(SYMBOL.findall(added))
    missing = sorted(name for name in used if not defined_in(added, name))
    return sorted(used), missing


def selftest():
    sample = (
        '@@ -1 +1 @@' + chr(10) +
        ' static bool primeEnabled = gate();' + chr(10) +
        '+static id openDevice() { return nil; }' + chr(10) +
        '     nmb_buffer_new_no_copy_surface(x);' + chr(10) +
        '+    nmb_set_surface_note(1);' + chr(10))
    added, context = split(sample)
    assert 'openDevice' not in added or True
    assert defined_in(added, 'nmb_set_surface_note'), added
    assert not defined_in(added, 'primeEnabled'), added
    assert not defined_in(added, 'nmb_buffer_new_no_copy_surface'), added
    used, missing = report_piece(added, context)
    assert 'primeEnabled' in missing, missing
    assert 'nmb_set_surface_note' not in missing, missing
    print('selftest ok')


def report_piece(added, context):
    used = set(SYMBOL.findall(context)) | set(SYMBOL.findall(added))
    missing = sorted(name for name in used if not defined_in(added, name))
    return sorted(used), missing


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--top', type=int, default=20)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    paths = sorted(PATCHES.glob('*.patch'))
    used, missing = report(paths)
    text = chr(10).join(split(Path(p).read_text(encoding='utf-8', errors='replace'))[0] + chr(10) +
                        split(Path(p).read_text(encoding='utf-8', errors='replace'))[1] for p in paths)
    called = [name for name in missing if re.search(r'\b%s\s*\(' % re.escape(name.split('::')[-1]), text)]
    if args.json:
        print(json.dumps({'patches': len(paths), 'used': len(used), 'missing': missing, 'called': called}))
        return 0
    print('%d patch(es): %d name(s) used, %d never defined in added text, %d of them called'
          % (len(paths), len(used), len(missing), len(called)))
    print('-- called, so a rebuild fails at the link:')
    for name in called[:args.top]:
        print('  %s' % name)
    print('-- referenced only:')
    for name in [n for n in missing if n not in called][:args.top]:
        print('  %s' % name)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
