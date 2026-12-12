"""What the plugin looks for on disk at runtime, and what its absence costs.

A file the plugin cannot find either stops the device outright or quietly changes behaviour. The difference is
visible in the source: the lookup is followed by a return nil, or it is not.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GPU2 = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
BUNDLE = ROOT / 'out/gpu-bundle/NativeAdrenoMetal.bundle'
# How far past a lookup the refusal has to appear to belong to it.
WINDOW = 12

LOOKUP = re.compile(r'(turnipLibraryPath|requestedPath)\s*\(')
NAMED = re.compile(r'requestedPath\s*\(\s*"([^"]+)"')
# The driver name lives inside turnipLibraryPath rather than at a call site.
DRIVER_NAME = re.compile(r'snprintf\(path, size, "%s", "[^"]*/([^/"]+)"\)')


def newest(directory):
    """The plugin source the later trials produced, since the older ones are superseded copies."""
    files = sorted(directory.glob('*.mm'), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def classify(text, position):
    """Fatal when the lookup is followed by a refusal, optional when control carries on."""
    window = text[position:position + 4000]
    lines = window.splitlines()[:WINDOW]
    for line in lines:
        if 'return nil' in line or 'return NULL' in line:
            return 'fatal'
        if 'return true' in line:
            return 'optional'
    return 'optional'


TYPE_WORD = re.compile(r'\s*(?:const\s+)?(?:char|void|id|int|bool|size_t|uint\w*)\b')


def is_definition(text, end):
    """A declaration's first parameter starts with a type; a call's first argument does not."""
    return bool(TYPE_WORD.match(text[end:end + 32]))


def entries(text):
    """Each runtime file with the line that looks for it and what a miss costs."""
    found = []
    driver = DRIVER_NAME.search(text)
    for match in LOOKUP.finditer(text):
        if is_definition(text, match.end()):
            continue
        line = text.count(chr(10), 0, match.start()) + 1
        if match.group(1) == 'turnipLibraryPath' and driver:
            found.append((driver.group(1), line, classify(text, match.start()), 'driver'))
        else:
            named = NAMED.search(text, match.start())
            if named:
                found.append((named.group(1), line, classify(text, match.start()), 'sibling'))
    seen = set()
    unique = []
    for name, line, cost, kind in found:
        if name in seen:
            continue
        seen.add(name)
        unique.append((name, line, cost, kind))
    return unique


def judge(text, bundle):
    rows = []
    for name, line, cost, kind in entries(text):
        present = (bundle / name).is_file() if bundle else False
        detail = '%s:%d, absent is %s' % (Path('source').name, line, cost)
        rows.append((name, present or cost == 'optional', detail, cost, kind))
    return rows


def selftest():
    body = (
        'static bool turnipLibraryPath(char *path, size_t size) {' + chr(10) +
        '    snprintf(path, size, "%s", "/redwood/lib/B/libvulkan_freedreno.dylib");' + chr(10) +
        '    return false;' + chr(10) +
        '}' + chr(10) +
        'static id open(void) {' + chr(10) +
        '    if (!turnipLibraryPath(t, sizeof t)) {' + chr(10) +
        '        consoleLog("no-turnip");' + chr(10) +
        '        return nil;' + chr(10) +
        '    }' + chr(10) +
        '    if (requestedPath("Optional.thing", p, sizeof p)) use(p);' + chr(10) +
        '    return something;' + chr(10) +
        '}'
    )
    room = Path('out/cdc-shot-host/rt-fixture')
    room.mkdir(parents=True, exist_ok=True)
    rows = judge(body, room)
    by = dict((name, (ok, cost)) for name, ok, _, cost, _ in rows)
    assert by['libvulkan_freedreno.dylib'] == (False, 'fatal'), by
    assert by['Optional.thing'] == (True, 'optional'), by
    # The same file present turns the fatal row green without changing its classification.
    (room / 'libvulkan_freedreno.dylib').write_bytes(b'\x00')
    rows = judge(body, room)
    by = dict((name, (ok, cost)) for name, ok, _, cost, _ in rows)
    assert by['libvulkan_freedreno.dylib'] == (True, 'fatal'), by
    (room / 'libvulkan_freedreno.dylib').unlink()
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    source = newest(GPU2)
    text = source.read_text(encoding='utf-8', errors='replace')
    rows = judge(text, BUNDLE)
    fatal_gap = 0
    for name, ok, detail, cost, kind in rows:
        fatal_gap += 1 if (cost == 'fatal' and not (BUNDLE / name).is_file()) else 0
        print('%-34s %-9s %s' % (name, cost, 'ok' if ok else 'gap: absent in the bundle'))
        print('%-34s %-9s %s' % ('', '', detail))
    print('%d runtime file(s), %d fatal, %d gap(s)' % (len(rows),
                                                       sum(1 for r in rows if r[3] == 'fatal'), fatal_gap))
    print('source: %s' % source.name)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
