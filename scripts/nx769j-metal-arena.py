"""Run the one piece of the arena that survived the series: its own test.

The buffer arena file is a fragment here. Twenty of its hunks name lines the base tree had, so
the file cannot be rebuilt, but the fragment includes the test that pins its invalidation order:
scan newest first and promote the winner to the back. That test needs nothing from the rest of
the module, so it can be compiled and run on its own, which turns a claim about the recovered
code into a result.
"""
import argparse
import subprocess
import sys
import tempfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
TARGET = 'bridge/NativeMetalBufferArena.rs'

IMPORT = SourceFileLoader('metal_import', str(HERE / 'nx769j-metal-import.py')).load_module()


def fragment(patch_dir=PATCHES, target=TARGET):
    return IMPORT.draft_of(target, patch_dir)


def first_test_body(text):
    """The body of the first #[test] function in the text, or None."""
    marker = text.find('#[test]')
    if marker < 0:
        return None
    brace = text.find('{', marker)
    if brace < 0:
        return None
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[brace + 1:index]
    return None


def program(body):
    return 'fn main() {' + body + chr(10) + '}' + chr(10)


def run_rust(source, workdir):
    workdir = Path(workdir)
    file = workdir / 'arena.rs'
    binary = workdir / 'arena.exe'
    file.write_text(source, encoding='utf-8')
    build = subprocess.run(['rustc', '--edition', '2021', '-o', str(binary), str(file)],
                           capture_output=True, text=True)
    if build.returncode != 0:
        return False, (build.stderr or '').strip().splitlines()[:3]
    ran = subprocess.run([str(binary)], capture_output=True, text=True)
    return ran.returncode == 0, (ran.stderr or '').strip().splitlines()[:3]


def selftest():
    sample = ('#[cfg(test)]' + chr(10) + 'mod mru_tests {' + chr(10)
              + '    #[test]' + chr(10) + '    fn keeps() {' + chr(10)
              + '        let order = vec![1u32, 2, 3];' + chr(10)
              + '        assert_eq!(order.len(), 3);' + chr(10)
              + '    }' + chr(10) + '}' + chr(10))
    body = first_test_body(sample)
    assert body is not None, 'no body found'
    assert 'assert_eq!(order.len(), 3);' in body, body
    assert first_test_body('fn plain() {}') is None
    if not _has_rustc():
        print('selftest ok (rustc absent, compile step skipped)')
        return
    with tempfile.TemporaryDirectory() as room:
        ok, detail = run_rust(program(body), room)
        assert ok, detail
        bad = program('    assert_eq!(1, 2);')
        ok, _detail = run_rust(bad, room)
        assert not ok, 'a failing assertion was reported as passing'
    print('selftest ok')


def _has_rustc():
    try:
        subprocess.run(['rustc', '--version'], capture_output=True)
        return True
    except OSError:
        return False


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--print', action='store_true', dest='show')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = fragment()
    if args.show:
        print(text)
        return 0
    body = first_test_body(text)
    if body is None:
        print('no test survives in %s' % TARGET)
        return 1
    if not _has_rustc():
        print('rustc absent, cannot run the recovered test')
        return 2
    with tempfile.TemporaryDirectory() as room:
        ok, detail = run_rust(program(body), room)
    if ok:
        print('recovered arena test passes: %d statement(s) compiled from the series'
              % len([line for line in body.splitlines() if line.strip()]))
    else:
        print('recovered arena test failed')
        for line in detail:
            print('  ' + line)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
