"""Compile and run every test the sibling series still carries.

The import cannot rebuild most of the bundle, but several files still carry their own tests, and a
test that references nothing outside itself can be compiled here. This walks every target file,
lifts the test bodies out, and reports per file whether the tests compile standalone, compile with
the module missing, or run green. A file whose tests need the module is a different problem from a
file with no tests at all, and the table keeps them apart.
"""
import argparse
import re
import subprocess
import sys
import tempfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'

IMPORT = SourceFileLoader('metal_import', str(HERE / 'nx769j-metal-import.py')).load_module()

TEST = re.compile(r'#\[test\][^{]*?\{')


def bodies(text):
    """Every #[test] function body in the text."""
    found = []
    for match in TEST.finditer(text):
        brace = match.end() - 1
        depth = 0
        for index in range(brace, len(text)):
            if text[index] == '{':
                depth += 1
            elif text[index] == '}':
                depth -= 1
                if depth == 0:
                    found.append(text[brace + 1:index])
                    break
    return found


def program(items):
    parts = ['fn main() {']
    for index, body in enumerate(items):
        parts.append('    {' + body + '}')
    parts.append('}')
    return chr(10).join(parts) + chr(10)


def run(source, room):
    room = Path(room)
    file = room / 'fragment.rs'
    binary = room / 'fragment.exe'
    file.write_text(source, encoding='utf-8')
    build = subprocess.run(['rustc', '--edition', '2021', '-o', str(binary), str(file)],
                           capture_output=True, text=True)
    if build.returncode != 0:
        return 'needs the module', (build.stderr or '').strip().splitlines()[:2]
    ran = subprocess.run([str(binary)], capture_output=True, text=True)
    if ran.returncode == 0:
        return 'green', []
    return 'fails', (ran.stderr or '').strip().splitlines()[:2]


def survey(patch_dir, room, runner=run):
    rows = []
    directory = Path(patch_dir)
    names = set()
    for patch in sorted(directory.glob('*adrenometal*.patch')):
        for path, _is_new, _hunks in IMPORT.split_patch(patch.read_text(encoding='utf-8', errors='replace')):
            path = path[2:] if path[:2] in ('a/', 'b/') else path
            if 'dev/null' not in path:
                names.add(path)
    for name in sorted(names):
        text = IMPORT.draft_of(name, directory)
        items = bodies(text)
        if not items:
            rows.append((name, 0, 'no test'))
            continue
        verdict, _detail = runner(program(items), room)
        rows.append((name, len(items), verdict))
    return rows


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        patches = room / 'patches'
        patches.mkdir()
        (patches / 'a-adrenometal.patch').write_text(
            '+++ b/good.rs' + chr(10) + '@@ -0,0 +1,8 @@' + chr(10)
            + '+#[cfg(test)]' + chr(10) + '+mod t {' + chr(10) + '+    #[test]' + chr(10)
            + '+    fn one() {' + chr(10) + '+        assert_eq!(2 + 2, 4);' + chr(10)
            + '+    }' + chr(10) + '+}' + chr(10)
            + '+++ b/plain.rs' + chr(10) + '@@ -0,0 +1,2 @@' + chr(10) + '+fn nothing() {}' + chr(10),
            encoding='utf-8')
        rows = survey(patches, room)
    table = dict((name, (count, verdict)) for name, count, verdict in rows)
    assert table['good.rs'][0] == 1, table
    assert table['plain.rs'] == (0, 'no test'), table
    if not _has_rustc():
        print('selftest ok (rustc absent)')
        return
    assert table['good.rs'][1] == 'green', table
    assert bodies('fn f() {}') == []
    print('selftest ok')


def present_sources(root, room):
    """Compile each Rust file the repository has, as a test build."""
    rows = []
    for path in sorted(Path(root).rglob('*.rs')):
        binary = Path(room) / (path.stem + '.exe')
        build = subprocess.run(['rustc', '--edition', '2021', '--test', str(path), '-o', str(binary)],
                               capture_output=True, text=True)
        if build.returncode != 0:
            first = (build.stderr or '').strip().splitlines()
            note = next((line for line in first if line.startswith('error')), 'compile failed')
            rows.append((str(path), 'fails', note[:60]))
            continue
        ran = subprocess.run([str(binary)], capture_output=True, text=True)
        summary = [line for line in (ran.stdout or '').splitlines() if 'test result' in line]
        rows.append((str(path), 'green' if ran.returncode == 0 else 'red',
                     summary[0][:50] if summary else ''))
    return rows


def _has_rustc():
    try:
        subprocess.run(['rustc', '--version'], capture_output=True)
        return True
    except OSError:
        return False


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--present', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if not _has_rustc():
        print('rustc absent')
        return 2
    if args.present:
        with tempfile.TemporaryDirectory() as room:
            rows = present_sources(ROOT / 'package/gpu/metal', room)
        for name, verdict, note in rows:
            print('%-52s %-6s %s' % (Path(name).name, verdict, note))
        bad = len([row for row in rows if row[1] != 'green'])
        print('%d file(s), %d not green' % (len(rows), bad))
        return 0
    with tempfile.TemporaryDirectory() as room:
        rows = survey(PATCHES, room)
    tally = {}
    for name, count, verdict in rows:
        tally[verdict] = tally.get(verdict, 0) + 1
        print('%-44s %d test(s)  %s' % (name, count, verdict))
    print('%d file(s): %s' % (len(rows), ', '.join('%s %d' % (key, value) for key, value in sorted(tally.items()))))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
