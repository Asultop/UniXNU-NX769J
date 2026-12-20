"""List what the compositor needs from the plugin, and who in this tree records it.

The plugin source cannot be imported, but the part that decides whether the render server gets a device
is readable: three environment variables and two preferences for backboardd, one variable for anything
else, and a shader cache directory chosen by a sandbox probe. A port that forgets one of these does not
fail loudly; the process gets a device and then renders through a path the driver cannot back.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCH = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/adrenometal-cc0a4e8-nx789j.patch'
SETENV = re.compile(r'setenv\(\s*"([A-Za-z0-9_]+)"\s*,\s*([^,]+?)\s*,\s*[01]\s*\)')
PREF = re.compile(r'CFPreferencesSetAppValue\(\s*CFSTR\("([A-Za-z0-9_]+)"\)\s*,\s*([^,]+?)\s*,')


def keep(text):
    """The file a patch would produce: context and added lines, without the removed ones."""
    out = []
    for line in text.splitlines():
        if line.startswith(('---', '+++', '@@', 'diff ', 'index ')):
            continue
        if line.startswith('-'):
            continue
        out.append(line[1:] if line.startswith('+') else line)
    return chr(10).join(out)

def body(text):
    """The clientDevice body, found by name and closed by brace counting."""
    at = text.find('static id clientDevice(unsigned port)')
    if at < 0:
        return ''
    depth = 0
    started = False
    for index in range(at, len(text)):
        if text[index] == '{':
            depth += 1
            started = True
        elif text[index] == '}':
            depth -= 1
            if started and depth == 0:
                return text[at:index + 1]
    return text[at:]


LABELS = {'if (isRenderServer)': 'render server', 'if (strstr(me, "Poster"))': 'Poster'}


def enclosing(source, at):
    """The innermost `if` whose block holds this offset, or None at the top of the function."""
    best = None
    for match in re.finditer(r'if \(([^()]*(?:\([^()]*\)[^()]*)*)\)', source[:at]):
        index = match.end()
        while index < at and source[index] in ' \t\r\n':
            index += 1
        if index < at and source[index] == '{':
            depth = 0
            end = index
            while end < len(source):
                if source[end] == '{':
                    depth += 1
                elif source[end] == '}':
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
        else:
            end = source.find(';', index)
            if end < 0:
                end = len(source)
        if index <= at <= end:
            best = match.group(0).strip()
    return best


def scopes(source):
    """The enclosing condition for every character, by walking the braces once."""
    labels = [None] * len(source)
    stack = []
    pending = None
    index = 0
    while index < len(source):
        if source.startswith('if (', index):
            depth = 0
            end = index + 3
            while end < len(source):
                if source[end] == '(':
                    depth += 1
                elif source[end] == ')':
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            pending = source[index:end + 1].strip()
        char = source[index]
        if char == '{':
            stack.append(pending or 'block')
            pending = None
        elif char == '}':
            if stack:
                stack.pop()
        labels[index] = stack[-1] if stack else None
        index += 1
    return labels


def contract(text):
    """Every variable and preference, with the process it applies to."""
    source = body(text)
    rows = []
    def scope_at(at):
        raw = enclosing(source, at)
        return LABELS.get(raw, 'every client' if raw is None else raw)
    for match in SETENV.finditer(source):
        rows.append((match.group(1), match.group(2).strip(), scope_at(match.start())))
    for match in PREF.finditer(source):
        rows.append((match.group(1) + ' (preference)', match.group(2).strip(), scope_at(match.start())))
    unique = {}
    for name, value, scope in rows:
        unique.setdefault((name, scope), value)
    return [(name, value, scope) for (name, scope), value in unique.items()]


SEARCH = ('package', 'scripts', 'configs', 'dts')
# Code, not prose: a name written into a document is a note about the requirement, not a consumer of it.
TEXTS = ('.py', '.cpp', '.c', '.h', '.mm', '.rs', '.ll', '.plist', '.sh', '.dts', '.dtsi', '.toml')


def recorded(name, tree):
    """Files in this tree that mention the variable."""
    tree = Path(tree)
    found = []
    for folder in SEARCH:
        for path in sorted((tree / folder).rglob('*')):
            if not path.is_file() or path.suffix not in TEXTS:
                continue
            if path.name.startswith('nx769j-metal-compositor-contract'):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                text = path.read_text(encoding='utf-8', errors='ignore')
                # A judge is an instrument, not a consumer: it names variables in order to look for them.
                if '--selftest' in text and path.suffix == '.py':
                    continue
                if name in text:
                    found.append(str(path.relative_to(tree)))
            except OSError:
                continue
    return found


def selftest():
    sample = (
        'static id clientDevice(unsigned port) {\n'
        '    setenv("EXAMPLE_BLOCK_MB", big ? "16" : "8", 0);\n'
        '    if (isRenderServer) {\n'
        '        setenv("CA_DISABLE_FRAMEBUFFER_COMPRESSION", "1", 1);\n'
        '    }\n'
        '    if (strstr(me, "Poster")) {\n'
        '        setenv("NB_MIN_COMMIT_MS", "100", 0);\n'
        '    }\n'
        '}\n')
    rows = contract(sample)
    scopes = {name: scope for name, _, scope in rows}
    assert scopes['EXAMPLE_BLOCK_MB'] == 'every client', scopes
    assert scopes['CA_DISABLE_FRAMEBUFFER_COMPRESSION'] == 'render server', scopes
    assert scopes['NB_MIN_COMMIT_MS'] == 'Poster', scopes
    twice = sample + sample.replace('EXAMPLE_BLOCK_MB', 'EXAMPLE_BLOCK_MB')
    names = [name for name, _, _ in contract(twice)]
    assert len(names) == len(set((n, s) for n, _, s in contract(twice))), names
    assert body('nothing here') == ''
    assert contract('setenv("X", "1", 0)') == [], contract('setenv("X", "1", 0)')
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--tree', default=str(ROOT))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = contract(keep(PATCH.read_text(encoding='utf-8', errors='replace')))
    missing = 0
    for name, value, scope in rows:
        plain = name.replace(' (preference)', '')
        where = recorded(plain, args.tree)
        state = 'recorded' if where else 'not recorded'
        missing += 0 if where else 1
        print('%-34s %-14s %-24s %s' % (name, scope, value, state))
    print('%d requirement(s), %d not recorded in this tree' % (len(rows), missing))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
