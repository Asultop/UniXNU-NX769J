"""Compile and run the tests of the Rust modules in the bundle bridge.

All tested modules go into one crate root, because they import each other as crate:: paths and a
module compiled alone cannot resolve those. A module that reads a build variable with env! is
reported as needing that variable rather than as broken: the value comes from the build, and
inventing one here would prove nothing.
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BRIDGE = ROOT / 'package/gpu/metal/bridge'
TESTED = re.compile(r'^#\[cfg\(test\)\]', re.M)
NEEDS = re.compile(r'env!\("([A-Za-z0-9_]+)"\)')
RESULT = re.compile(r'test result: (\w+)\. (\d+) passed; (\d+) failed')
ERROR = re.compile(r'^error(?:\[E\d+\])?: (.+)$', re.M)


def module_files(bridge):
    found = []
    for path in sorted(Path(bridge).glob('*.rs')):
        if TESTED.search(path.read_text(encoding='utf-8', errors='replace')):
            found.append(path)
    return found


def build_variables(path):
    """Names a module reads at compile time."""
    return sorted(set(NEEDS.findall(Path(path).read_text(encoding='utf-8', errors='replace'))))


def run_together(paths, room, rustc='rustc', timeout=300, env=None):
    """Compile every module in one crate and run its tests."""
    root = Path(room) / 'bundle_root.rs'
    lines = []
    for path in paths:
        lines.append('pub mod %s { include!("%s"); }' % (path.stem, str(path).replace(chr(92), '/'))
                     )
    root.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')
    binary = Path(room) / 'bundle_tests.exe'
    build = subprocess.run([rustc, '--test', '--edition', '2021', str(root), '-o', str(binary)],
                           capture_output=True, text=True, timeout=timeout, env=env)
    if build.returncode != 0:
        first = ERROR.search(build.stderr)
        return False, 'does not compile: %s' % (first.group(1) if first else 'see stderr'), 0
    ran = subprocess.run([str(binary)], capture_output=True, text=True, timeout=timeout)
    match = RESULT.search(ran.stdout + ran.stderr)
    if not match:
        return False, 'no test result line', 0
    passed, failed = int(match.group(2)), int(match.group(3))
    return failed == 0 and ran.returncode == 0, '%d passed, %d failed' % (passed, failed), passed


def report(bridge, room, rustc='rustc'):
    """Return (compiled_rows, waiting_rows) for every tested module."""
    files = module_files(bridge)
    waiting = [(path.name, build_variables(path)) for path in files if build_variables(path)]
    compiled = [path for path in files if not build_variables(path)]
    rows = []
    if compiled:
        ok, detail, passed = run_together(compiled, room, rustc)
        rows.append((' + '.join(path.stem for path in compiled), ok, detail, passed))
    return rows, waiting


def selftest():
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        (room / 'base.rs').write_text('pub fn two() -> u32 { 2 }' + chr(10) + chr(10)
                                      + '#[cfg(test)]' + chr(10)
                                      + 'mod tests { #[test] fn base_holds() { assert_eq!(super::two(), 2); } }' + chr(10),
                                      encoding='utf-8')
        (room / 'good.rs').write_text('use crate::base::two;' + chr(10) + chr(10)
                                      + '#[cfg(test)]' + chr(10)
                                      + 'mod tests { #[test] fn holds() { assert_eq!(super::two(), 2); } }' + chr(10),
                                      encoding='utf-8')
        (room / 'broken.rs').write_text('pub fn broken() -> u32 { missing_name }' + chr(10) + chr(10)
                                        + '#[cfg(test)]' + chr(10)
                                        + 'mod tests { #[test] fn never() { } }' + chr(10),
                                        encoding='utf-8')
        (room / 'needs.rs').write_text('pub fn air() -> &\'static str { env!("NMB_AIR") }' + chr(10) + chr(10)
                                       + '#[cfg(test)]' + chr(10)
                                       + 'mod tests { #[test] fn never() { } }' + chr(10),
                                       encoding='utf-8')
        (room / 'quiet.rs').write_text('pub fn plain() -> u32 { 1 }' + chr(10), encoding='utf-8')
        files = module_files(room)
        assert [p.name for p in files] == ['base.rs', 'broken.rs', 'good.rs', 'needs.rs'], [p.name for p in files]
        assert build_variables(room / 'needs.rs') == ['NMB_AIR']
        rows, waiting = report(room, room)
        assert waiting == [('needs.rs', ['NMB_AIR'])], waiting
        name, ok, detail, passed = rows[0]
        assert 'good' in name and 'broken' in name, name
        assert ok is False and 'does not compile' in detail, (ok, detail)
        (room / 'broken.rs').unlink()
        rows, waiting = report(room, room)
        name, ok, detail, passed = rows[0]
        assert ok is True and passed == 2, (ok, detail, passed)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--bridge', default=str(BRIDGE))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    with tempfile.TemporaryDirectory() as room:
        rows, waiting = report(args.bridge, room)
    total = 0
    failed = 0
    for name, ok, detail, passed in rows:
        total += passed
        failed += 0 if ok else 1
        print('%-28s %-6s %s' % (name, 'ok' if ok else 'failed', detail))
    for name, variables in waiting:
        print('%-28s %-6s needs %s at build time' % (name, 'held', ', '.join(variables)))
    print('%d test(s) ran, %d module(s) not green, %d waiting on a build variable'
          % (total, failed, len(waiting)))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
