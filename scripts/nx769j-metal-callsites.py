"""What the absent symbols are called with, since a stub has to match the call site.

A missing symbol is one problem. A symbol called with three arguments here and two there is a second one:
the link picks one prototype and the other call passes what it does not expect. One pass over the plugin's
code collects every call and every definition, so the conflict shows up before a stub is written.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
# A call, anywhere: the balanced scan below stops at the closing parenthesis.
CALL = re.compile(r'([A-Za-z_]\w*)\s*\(')
# A body, not a call: the parameter list may not cross a semicolon or a brace.
BODY = re.compile(r'([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{')
CAP = 4096
# The bridge is the plugin's own surface; the rest of the corpus calls libraries that are not shipped here.
FAMILY = ('nmb_', 'nbm_', 'native_bridge_', 'redwood_', 'agx_')


def patches(directory=PATCHES):
    """The plugin's code whatever its container: whole sources as they ship, and the surviving lines of patches."""
    out = {}
    for path in sorted(Path(directory).iterdir()):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if path.suffix == '.patch':
            text = strip_patch(text)
        out[path.name] = text
    return out


def strip_patch(text):
    """A patch's surviving code: removed lines gone, the marker off added ones."""
    kept = []
    for line in text.splitlines():
        if line.startswith('-') and not line.startswith('---'):
            continue
        kept.append(line[1:] if line.startswith('+') and not line.startswith('+++') else line)
    return '\n'.join(kept)

# A word before the name that makes the occurrence a declaration rather than a call.
TYPEWORDS = ('static', 'extern', 'inline', 'virtual', 'const', 'constexpr', 'void', 'int', 'unsigned',
             'long', 'short', 'char', 'bool', 'float', 'double', 'auto', 'struct', 'class', 'union',
             'enum', 'typedef', 'id', 'instancetype', 'BOOL', 'NSUInteger', 'NSInteger', 'SEL', 'fn', 'pub')
# A word before the name that makes it a call even though it reads like a type position.
CALLWORDS = ('return', 'if', 'while', 'switch', 'case', 'else', 'for', 'do', 'new', 'delete', 'throw',
             'co_return', 'yield', 'sizeof', 'and', 'or', 'not', 'in', 'let', 'match')


def is_declaration(text, start):
    """Whether this occurrence declares a symbol instead of calling one."""
    before = text[:start].rstrip()
    if before.endswith('*') or before.endswith('&&'):
        return True
    word = re.search(r'([A-Za-z_]\w*)$', before)
    if word:
        token = word.group(1)
        if token in CALLWORDS:
            return False
        if token in TYPEWORDS:
            return True
    line_start = text.rfind('\n', 0, start) + 1
    head = text[line_start:start].strip()
    if head and re.fullmatch(r'[A-Za-z_][\w:<>, \t\*]*', head) and not before.endswith(('=', '(', ',', '?', ':', '&', '|', '+', '-', '{', '}')):
        return True
    return False

def arity(args):
    """Top-level comma count plus one, ignoring commas inside nested parentheses."""
    # A trailing comma is punctuation, not an argument: Rust calls are written with one per line.
    args = args.strip()
    while args.endswith(','):
        args = args[:-1].rstrip()
    if not args:
        return 0
    depth = 0
    count = 1
    for char in args:
        if char in '([':
            depth += 1
        elif char in ')]':
            depth -= 1
        elif char == ',' and depth == 0:
            count += 1
    return count


def scan(text):
    """Every call in one pass: name to the arities it is called with, and to the first one's text."""
    found = {}
    first = {}
    for match in CALL.finditer(text):
        if is_declaration(text, match.start()):
            continue
        depth = 0
        limit = min(len(text), match.end() + CAP)
        for index in range(match.end() - 1, limit):
            if text[index] == '(':
                depth += 1
            elif text[index] == ')':
                depth -= 1
                if depth == 0:
                    name = match.group(1)
                    args = text[match.end():index]
                    found.setdefault(name, set()).add(arity(args))
                    if name not in first:
                        first[name] = (text.count('\n', 0, match.start()) + 1, args)
                    break
    return found, first


def collect(texts):
    """Called arities per name, and the set of names some file gives a body."""
    called = {}
    defined = set()
    first = {}
    for where, text in texts.items():
        found, seen = scan(text)
        for name, arities in found.items():
            called.setdefault(name, set()).update(arities)
            if name not in first:
                first[name] = (where, seen[name][0], seen[name][1])
        defined.update(BODY.findall(text))
    return called, defined, first


def judge(texts, family=None):
    called, defined, _ = collect(texts)
    rows = []
    for name in sorted(called):
        if family and not name.startswith(family):
            continue
        if name in defined:
            continue
        rows.append((name, sorted(called[name])))
    return rows


def selftest():
    texts = {'a.patch': 'int f(void) { return g(1, 2); }',
             'b.patch': 'void h(void) { g(1, 2, 3); k(); }',
             'c.mm': strip_patch('+    n(7);\n-    n(1, 2);')}
    assert 'n(1, 2)' not in texts['c.mm'], texts['c.mm']
    rows = dict(judge(texts))
    assert 'f' not in rows, rows
    assert rows['g'] == [2, 3], rows
    assert rows['k'] == [0], rows
    # A removed line in a patch is not a call in the plugin, so it must not create a second arity.
    assert rows['n'] == [1], rows
    assert arity('a, b(c, d), e') == 3
    # Six arguments written one per line with a trailing comma are still six.
    assert arity('a,\n  b,\n  c,\n') == 3
    # A prototype is not a call, and a call after return is a call.
    assert is_declaration('NmbDevice *d = f(1);', 15) is False
    assert is_declaration('NmbBuffer *nmb_new(NmbDevice *device, int n);', 11) is True
    assert is_declaration('  return nmb_new(a, b);', 9) is False
    assert arity('') == 0
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--conflicts', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--table', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = judge(patches(), None if args.all else FAMILY)
    conflicts = [(name, arities) for name, arities in rows if len(arities) > 1]
    if args.conflicts:
        for name, arities in conflicts:
            print('%-40s called with %s' % (name, arities))
    if args.table:
        _, _, first = collect(patches())
        for name, arities in rows:
            where, line, args = first[name]
            flat = ' '.join(args.split())
            print('%-38s %d  %s:%d  (%s)' % (name, arities[0], where, line, flat[:70]))
    print('%d called but never defined, %d with conflicting arity' % (len(rows), len(conflicts)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))