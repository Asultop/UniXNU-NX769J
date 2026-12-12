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


def retarget(text, platform=TARGET_PLATFORM, version=TARGET_VERSION):
    """The same module with the triple naming this target, nothing else touched."""
    return TRIPLE.sub(lambda m: 'target triple = "air%s%s-apple-%s%s"'
                      % (m.group(1), ('_v' + m.group(2)) if m.group(2) else '', platform, version), text, count=1)


def assembler():
    """llvm-as is enough to turn AIR text into bitcode; clang's Metal frontend is not needed for that."""
    import shutil
    import subprocess
    native = shutil.which('llvm-as')
    if native:
        return [native]
    for candidate in ('/usr/lib/llvm-18/bin/llvm-as', '/usr/bin/llvm-as'):
        try:
            found = subprocess.run(['wsl.exe', '--', 'test', '-x', candidate], capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        if found.returncode == 0:
            return ['wsl.exe', '--', candidate]
    return None


WRAPPER = bytes([0xDE, 0xC0, 0x17, 0x0B])


def bitcode(head):
    """Either magic counts: llvm-as wraps a Darwin module, and the wrapper is what a metallib expects."""
    return head[:4] in (b'BC' + bytes([0xC0, 0xDE]), WRAPPER)


def wsl_path(path):
    """A Windows path as the same file under /mnt, which is the only name both sides share."""
    text = str(Path(path).resolve()).replace(chr(92), '/')
    if len(text) > 2 and text[1] == ':':
        return '/mnt/' + text[0].lower() + text[2:]
    return text


def assembles(shader):
    """(whether a retargeted copy becomes bitcode, what the attempt said)."""
    import subprocess
    import tempfile
    tool = assembler()
    if not tool:
        return None, 'llvm-as is not reachable'
    text = retarget(Path(shader).read_text(encoding='utf-8', errors='replace'))
    with tempfile.TemporaryDirectory() as room:
        source = Path(room) / 'retargeted.ll'
        source.write_text(text, encoding='utf-8')
        if tool[0] == 'wsl.exe':
            # The file has to live where both sides can see it: a Windows temp path is not a Linux one.
            shared = ROOT / 'out' / 'air-assemble'
            shared.mkdir(parents=True, exist_ok=True)
            beside = shared / 'retargeted.ll'
            beside.write_text(text, encoding='utf-8')
            inside = wsl_path(beside)
            try:
                done = subprocess.run(tool + [inside, '-o', inside + '.bc'], capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as problem:
                return None, 'the assembler could not be run: %s' % problem
            if done.returncode != 0:
                return False, (done.stderr or b'').decode('utf-8', 'replace').strip()[:70]
            made = Path(str(beside) + '.bc')
            if not made.is_file():
                return False, 'no output'
            return bitcode(made.read_bytes()[:4]), 'wrapped bitcode' if made.read_bytes()[:4] == WRAPPER else 'bitcode'
        done = subprocess.run(tool + [str(source), '-o', str(source) + '.bc'], capture_output=True, timeout=60)
        if done.returncode != 0:
            return False, (done.stderr or b'').decode('utf-8', 'replace').strip()[:70]
        head = Path(str(source) + '.bc').read_bytes()[:4]
        return bitcode(head), 'wrapped bitcode' if head == WRAPPER else 'bitcode'

def candidates(shader, versions, outdir):
    """One module per AIR version, assembled, so the version becomes something a boot can measure."""
    import subprocess
    text = Path(shader).read_text(encoding='utf-8', errors='replace')
    tool = assembler()
    if not tool:
        return [], 'llvm-as is not reachable'
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    built = []
    for version in versions:
        body = re.sub(r'air' + r'(\d+)' + r'(_v' + r'\d+)?-apple-[a-z0-9.]+',
                      lambda m: 'air%s_v%s-apple-ios%s.0' % (m.group(1), version, TARGET_VERSION), text, count=1)
        source = outdir / ('rotate_surface.v%s.bc.ll' % version)
        source.write_text(body, encoding='utf-8')
        target = outdir / ('rotate_surface.v%s.air' % version)
        if tool[0] == 'wsl.exe':
            done = subprocess.run(tool + [wsl_path(source), '-o', wsl_path(target)], capture_output=True, timeout=90)
        else:
            done = subprocess.run(tool + [str(source), '-o', str(target)], capture_output=True, timeout=90)
        head = target.read_bytes()[:4] if target.is_file() else b''
        built.append((version, done.returncode == 0 and bitcode(head),
                      '%d bytes, %s' % (target.stat().st_size if target.is_file() else 0,
                                        'wrapped' if head == WRAPPER else 'other')))
    return built, 'assembled with %s' % ' '.join(tool)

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
    made, said = assembles(shader)
    checks.append(('a retargeted module assembles to bitcode', made is True,
                   said if made is not None else 'llvm-as not reachable here'))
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
    ap.add_argument('--candidates', metavar='DIR', help='assemble one module per AIR version into DIR')
    ap.add_argument('--shader', default=str(SHADER))
    ap.add_argument('--worker', default=str(WORKER))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.candidates:
        built, said = candidates(SHADER, range(22, 29), args.candidates)
        for version, ok, detail in built:
            print('v%s  %-4s %s' % (version, 'ok' if ok else 'gap', detail))
        print('%d of %d candidate(s) assembled; %s' % (sum(1 for _, ok, _ in built if ok), len(built), said))
        return 0 if built and all(ok for _, ok, _ in built) else 1
    checks = judge(args.shader, args.worker)
    failed = 0
    for name, ok, detail in checks:
        print('%-30s %-6s %s' % (name, 'ok' if ok else 'failed', detail))
        failed += 0 if ok else 1
    # The version is the one part of the triple this port did not choose, and a reader has to know that.
    named = TRIPLE.findall(SHADER.read_text(encoding='utf-8', errors='replace'))
    version = named[0][1] if named else None
    print('note: air64_v%s comes from the iOS 26 sibling module; nothing in the corpus says which' % (version or '?'))
    print('      version this iOS accepts, so a version mismatch fails at library load, not here.')
    print('%d check(s), %d failed' % (len(checks), failed))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
