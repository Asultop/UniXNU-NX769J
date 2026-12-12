"""Check the rotation shader module before it can become a metallib.

Three things make an air file unusable and none of them is a compile error at this stage: the module
being concatenated more than once, the triple naming another platform, and the kernel name disagreeing
with the name the worker asks for. Each is checked here against the worker rather than against a copy.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHADER = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'
WORKER = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'
TARGET_PLATFORM = 'ios'
TARGET_VERSION = '16.5'

TRIPLE = re.compile(r'target triple = "air(\d+)(?:_v(\d+))?-apple-([a-z]+)([0-9.]*)"')
REQUESTED = re.compile(r'new_function_with_name\("([A-Za-z0-9_]+)"\)')
DEFINED = re.compile(r'^define [^@]*@([A-Za-z0-9_]+)\(', re.M)


def enclosing_fn(text, needle):
    """(the function holding the first occurrence of needle, whether it locks before reaching it)."""
    at = text.find(needle)
    if at < 0:
        return None, False
    start = text.rfind('fn ', 0, at)
    body = text[start:at] if start >= 0 else ''
    name = re.search(r'fn\s+([A-Za-z0-9_]+)', body)
    return (name.group(1) if name else None), 'lock(' in body


def judge(shader, worker, platform=TARGET_PLATFORM, version=TARGET_VERSION):
    text = Path(shader).read_text(encoding='utf-8', errors='replace')
    checks = []
    modules = len(re.findall(r'^target datalayout', text, re.M))
    checks.append(('one module', modules == 1, '%d module(s)' % modules))
    triples = TRIPLE.findall(text)
    if not triples:
        checks.append(('triple present', False, 'no target triple'))
    else:
        air, minor, found_platform, found_version = triples[0]
        checks.append(('triple platform matches this target', found_platform == platform,
                       '%s, this target is %s' % (found_platform, platform)))
        checks.append(('triple version matches this target', found_version.startswith(version),
                       '%s, this target is %s' % (found_version, version)))
        checks.append(('triple is one', len(triples) == 1, '%d triple(s)' % len(triples)))
    defined = DEFINED.findall(text)
    checks.append(('one kernel', len(defined) == 1, ', '.join(defined) or 'none'))
    head = Path(shader).read_bytes()[:4]
    if head == b'MTLB':
        container = 'metallib'
    elif head == bytes([0x42, 0x43, 0xC0, 0xDE]):
        container = 'bitcode'
    elif text.lstrip().startswith((';', 'target')):
        container = 'text'
    else:
        container = 'unknown'
    checks.append(('container is readable', container != 'unknown', container))
    checks.append(('build step', True, 'NMB_ROTATE_AIR must point at the compiled metallib' if container == 'text' else 'compiled'))
    wanted = REQUESTED.findall(Path(worker).read_text(encoding='utf-8', errors='replace'))
    requested = wanted[0] if wanted else None
    checks.append(('kernel name matches the worker',
                   bool(defined) and defined[0] == requested,
                   '%s vs %s' % (defined[0] if defined else None, requested)))
    worker_text = Path(worker).read_text(encoding='utf-8', errors='replace')
    production = worker_text.split('#[cfg(test)]')[0]
    calls = production.count('from_air(')
    checks.append(('from_air call site', calls > 0, '%d call(s) outside tests' % calls))
    checks.append(('one library per worker', calls == 1, '%d load(s) outside tests' % calls))
    holder, guarded = enclosing_fn(production, 'from_air(')
    checks.append(('the load sits behind a guard', guarded,
                   ('inside %s' % holder if holder else 'no enclosing fn') if guarded else 'no lock before the decode'))
    return checks


def selftest():
    import tempfile
    good = ('; SPDX-License-Identifier: MIT' + chr(10)
            + 'target datalayout = "e-p:64:64:64"' + chr(10)
            + 'target triple = "air64_v28-apple-ios16.5.0"' + chr(10)
            + 'define void @rotate_surface(ptr %a) {' + chr(10) + '  ret void' + chr(10) + '}' + chr(10))
    worker = ('impl Worker {' + chr(10)
              + '    fn pipeline(&self) {' + chr(10)
              + '        let mut guard = self.cache.lock().unwrap_or_else(|e| e.into_inner());' + chr(10)
              + '        let library = Library::from_air(AIR).unwrap();' + chr(10)
              + '        library.new_function_with_name("rotate_surface");' + chr(10)
              + '    }' + chr(10)
              + '}' + chr(10)
              + '#[cfg(test)]' + chr(10)
              + 'mod tests { fn fixture() { Library::from_air(AIR); } }' + chr(10))
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        (room / 'worker.rs').write_text(worker, encoding='utf-8')
        shader = room / 'shader.ll'
        shader.write_text(good, encoding='utf-8')
        checks = judge(shader, room / 'worker.rs')
        assert all(ok for _, ok, _ in checks), [row for row in checks if not row[1]]

        shader.write_text(good + good, encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert 'one module' in failed and 'triple is one' in failed, failed

        shader.write_text(good.replace('apple-ios16.5.0', 'apple-macosx26.0.0'), encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert failed == ['triple platform matches this target', 'triple version matches this target'], failed

        shader.write_text(good.replace('@rotate_surface', '@rotate'), encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert failed == ['kernel name matches the worker'], failed

        shader.write_text(good, encoding='utf-8')
        # A second load outside tests is one decode per rotation, which is the failure this row exists for.
        twice = worker.replace('let library = Library::from_air(AIR).unwrap();',
                               'let library = Library::from_air(AIR).unwrap(); Library::from_air(AIR).unwrap();')
        (room / 'worker.rs').write_text(twice, encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert failed == ['one library per worker'], failed

        # A decode on the draw path happens once per frame, and the row names it.
        late = ('fn render(&self) {' + chr(10)
                + '    let library = Library::from_air(AIR).unwrap();' + chr(10)
                + '    library.new_function_with_name("rotate_surface");' + chr(10) + '}' + chr(10))
        (room / 'worker.rs').write_text(late, encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert failed == ['the load sits behind a guard'], failed

        # A worker with no load at all has nothing to run, and the rows say so rather than passing silently.
        silent = ('fn pipeline(&self) {' + chr(10) + '    self.pipeline.new_function_with_name("rotate_surface");'
                  + chr(10) + '}' + chr(10))
        (room / 'worker.rs').write_text(silent, encoding='utf-8')
        failed = [name for name, ok, _ in judge(shader, room / 'worker.rs') if not ok]
        assert failed == ['from_air call site', 'one library per worker', 'the load sits behind a guard'], failed
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--shader', default=str(SHADER))
    ap.add_argument('--worker', default=str(WORKER))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    checks = judge(args.shader, args.worker)
    failed = 0
    for name, ok, detail in checks:
        print('%-30s %-6s %s' % (name, 'ok' if ok else 'failed', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d failed' % (len(checks), failed))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
