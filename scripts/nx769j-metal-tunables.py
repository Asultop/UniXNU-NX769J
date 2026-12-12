"""Read the plugin tunables out of the patch: the log labels, and the defaults each variable carries.

Pairing a label to an argument by position works for the first few and then drifts, because some
arguments are expressions rather than getenv calls. The variables and their defaults do not need
pairing: every knob is read through getenv with a literal fallback, so the fallback is the default.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
LABEL = re.compile(r'([A-Za-z][A-Za-z0-9_]*)=%[0-9.]*[suf]')
GETENV = re.compile(r'getenv\("([A-Z0-9_]{3,})"\)\s*\?:\s*"([^"]*)"')
BOOTARG = re.compile(r'bootArgSet\("([a-z0-9.=-]+)"\)')


def keep(text):
    """Context and added lines only: a removed line is not part of the file."""
    out = []
    for line in text.splitlines():
        if line.startswith(('---', '+++', '@@', 'diff ', 'index ')):
            continue
        if line.startswith('-'):
            continue
        out.append(line[1:] if line.startswith('+') else line)
    return chr(10).join(out)


def ordered(folder):
    """Plugin patches newest first, since a later patch states the current default."""
    found = []
    for path in Path(folder).glob('g*-plugin.patch'):
        digit = re.match(r'g(\d+)', path.name)
        if digit:
            found.append((int(digit.group(1)), path))
    return [path for _, path in sorted(found, reverse=True)]


def labels(text):
    """The knob names the open line prints, in order."""
    for line in text.splitlines():
        if 'backboardd opened AdrenoMetal' in line:
            return LABEL.findall(line)
    return []


def knobs(text):
    """Every variable read with a literal fallback, mapped to that fallback."""
    found = {}
    for name, value in GETENV.findall(text):
        found.setdefault(name, value)
    return found


def boot_args(text):
    """Boot arguments the plugin checks, which switch a path off."""
    return sorted(set(BOOTARG.findall(text)))


def consumers(name, tree):
    """Code that sets or reads the knob, not documents that name it."""
    found = []
    for folder in ('package', 'scripts', 'configs', 'dts'):
        for path in sorted((Path(tree) / folder).rglob('*')):
            if not path.is_file() or path.suffix not in ('.py', '.cpp', '.c', '.h', '.mm', '.rs', '.ll', '.sh', '.plist', '.toml'):
                continue
            try:
                body = path.read_text(encoding='utf-8', errors='ignore')
            except OSError:
                continue
            # A judge names variables in order to look for them; it is an instrument, not a consumer.
            if '--selftest' in body and path.suffix == '.py':
                continue
            if name in body:
                found.append(str(path.relative_to(tree)))
    return found


def selftest():
    sample = (
        'consoleLog("backboardd opened AdrenoMetal (cache=%s TU_DEBUG=%s PRIME=%u)",' + chr(10) +
        '    getenv("TU_DEBUG") ?: "", getenv("M2V_BLOCK_MB") ?: "4");' + chr(10) +
        'const bool primeEnabled = !bootArgSet("gpu-prime=0") && !gCacheDirectory.empty();' + chr(10))
    assert labels(sample) == ['cache', 'TU_DEBUG', 'PRIME'], labels(sample)
    found = knobs(sample)
    assert found == {'TU_DEBUG': '', 'M2V_BLOCK_MB': '4'}, found
    assert boot_args(sample) == ['gpu-prime=0'], boot_args(sample)
    assert labels('nothing') == [] and knobs('nothing') == {}
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--tree', default=str(ROOT))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    found = {}
    printed = []
    names = []
    gates = set()
    for path in ordered(PATCHES):
        text = keep(path.read_text(encoding='utf-8', errors='replace'))
        for name, value in knobs(text).items():
            if name not in found:
                found[name] = value
                names.append(path.name)
        for label in labels(text):
            if label not in printed:
                printed.append(label)
        gates.update(boot_args(text))
    print('%d patch(es), %d knob(s) printed, %d variable(s) read'
          % (len(ordered(PATCHES)), len(printed), len(found)))
    missing = 0
    for name in sorted(found):
        where = consumers(name, args.tree)
        missing += 0 if where else 1
        print('%-36s default %-10s %s' % (name, found[name] or '(empty)',
                                          'recorded' if where else 'not recorded'))
    print('boot arguments: %s' % (', '.join(sorted(gates)) or 'none'))
    print('%d variable(s), %d not recorded in this tree' % (len(found), missing))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
