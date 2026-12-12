"""Whether a symbol the plugin calls has a body somewhere in this tree.

An undefined call is two different problems. If the body exists in another file the build is missing an
object; if nothing defines it, the function has to be written. This sorts the two apart and names the file.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
_spec = importlib.util.spec_from_file_location('und178', HERE / 'nx769j-metal-undefined.py')
Undefined = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(Undefined)


def body_definition(text, name):
    """A function with a body, or a variable, in this text."""
    plain = re.escape(name.split('::')[-1])
    if re.search(r'\b%s\s*\([^;{]*\)\s*(?:const\s*)?\{' % plain, text):
        return True
    if re.search(r'(?:^|\s)(?:static\s+|extern\s+|const\s+|constexpr\s+)*[A-Za-z_][\w:<>,\s*&]*\s\b%s\s*(?:=|;)' % plain, text):
        return True
    return False


def declaration_only(text, name):
    """A declaration, which says the body lives somewhere else."""
    plain = re.escape(name.split('::')[-1])
    return bool(re.search(r'\b%s\s*\([^;{]*\)\s*;' % plain, text))


def candidates():
    """Every text that could hold a body, patches by their added lines and sources whole."""
    files = []
    for pattern in ('patches/**/*.patch', '3rds/*/patches/**/*.patch', 'package/**/*.cpp',
                    'package/**/*.h', 'package/**/*.mm', 'package/**/*.m',
                    '3rds/*/patches/**/*.mm', '3rds/*/patches/**/*.cpp', '3rds/*/patches/**/*.h'):
        files.extend(sorted(ROOT.glob(pattern)))
    out = []
    base = []
    for path in files:
        text = path.read_text(encoding='utf-8', errors='replace')
        if path.suffix == '.patch':
            added, context = Undefined.split(text)
            text = added
            base.append((path.relative_to(ROOT).as_posix(), context))
        out.append((path.relative_to(ROOT).as_posix(), text))
    return out, base


def use_site(name, texts):
    """The first added line that uses the name, so a missing definition has an address."""
    plain = name.split('::')[-1]
    for path, text in texts:
        for line in text.splitlines():
            if re.search(r'\b%s\b' % re.escape(plain), line):
                return '%s: %s' % (path, line.strip()[:70])
    return ''


def classify(names, texts, base=()):
    """Where each name is defined, if anywhere, and whether the patch base already mentions it."""
    rows = []
    for name in names:
        where = [path for path, text in texts if body_definition(text, name)]
        if where:
            rows.append((name, 'defined', where[0]))
        elif any(declaration_only(text, name) for _, text in texts):
            rows.append((name, 'declared only', ''))
        elif any(re.search(r'\b%s\b' % re.escape(name.split('::')[-1]), text) for _, text in base):
            rows.append((name, 'in the patch base', ''))
        else:
            rows.append((name, 'absent', ''))
    return rows


def selftest():
    texts = [('a.cpp', 'void native_bridge_metal_open(int fd) { return; }'),
             ('b.h', 'extern int nmb_binary_archive_release(void);'),
             ('c.mm', 'static int gDraws = 0;')]
    rows = {name: (state, path) for name, state, path in classify(
        ['native_bridge_metal_open', 'nmb_binary_archive_release', 'gDraws', 'gNowhere'], texts)}
    assert rows['native_bridge_metal_open'][0] == 'defined', rows
    assert rows['nmb_binary_archive_release'][0] == 'declared only', rows
    assert rows['gDraws'][0] == 'defined', rows
    assert rows['gNowhere'][0] == 'absent', rows
    # A patch defines only through its added lines, so a removed body must not count.
    patch = '@@ -1 +1 @@' + chr(10) + '-void gone(void) { }' + chr(10) + '+void kept(void) { }'
    added = Undefined.split(patch)[0]
    assert body_definition(added, 'kept') and not body_definition(added, 'gone')
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--top', type=int, default=30)
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    paths = sorted(Undefined.PATCHES.glob('*.patch'))
    used, missing = Undefined.report(paths)
    texts, base = candidates()
    rows = classify(missing, texts, base)
    defined = [r for r in rows if r[1] == 'defined']
    declared = [r for r in rows if r[1] == 'declared only']
    inbase = [r for r in rows if r[1] == 'in the patch base']
    absent = [r for r in rows if r[1] == 'absent']
    print('%d name(s) the plugin needs and its own patches do not define, across %d candidate file(s)'
          % (len(rows), len(texts)))
    print('  %d have a body elsewhere in the tree, so the build is missing an object' % len(defined))
    print('  %d are declared somewhere but no body exists' % len(declared))
    print('  %d appear in patch context, so the tree the patches apply to owns them' % len(inbase))
    # Absence cannot be proven from patches alone: a base file nobody patched leaves no trace here.
    print('  %d appear in no vendored text and no patch context, so only the base tree can settle them'
          % len(absent))
    print('-- bodies that exist:')
    for name, _, path in defined[:args.top]:
        print('  %-44s %s' % (name, path))
    if declared:
        print('-- declared here, body expected from the upstream tree:')
        for name, _, _ in declared[:args.top]:
            print('  %s' % name)
    print('-- unseen here, with the line that uses it:')
    for name, _, _ in absent[:args.top]:
        print('  %-34s %s' % (name, use_site(name, texts)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))