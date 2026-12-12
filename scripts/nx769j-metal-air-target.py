"""Which AIR target declarations can be retargeted in place and which need a recompile.

The plugin's shaders name a triple. If that name lives in LLVM IR text, changing it is an edit. If it lives
in a compiled module, the whole module has to be rebuilt, because the name is inside the header the runtime
reads rather than a line a text editor can reach.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TRIPLE = re.compile(r'air\d+_v\d+-apple-([A-Za-z]+)([0-9.]*)')
BITCODE = b'BC\xc0\xde'


def parse(text):
    """The parts of a triple, whether or not it arrives wrapped in its declaration."""
    m = TRIPLE.search(text)
    if not m:
        return None
    air = m.group(0).split('-apple-')[0]
    return {'air': air, 'version': int(air.split('_v')[1]),
            'platform': m.group(1), 'os': m.group(2)}


def kind(blob):
    """Text IR can be edited; a bitcode module cannot, whatever a grep finds in it."""
    if blob.startswith(BITCODE) or BITCODE in blob[:4096]:
        return 'bitcode'
    try:
        blob.decode('utf-8')
    except UnicodeDecodeError:
        return 'binary'
    return 'text'


def retarget(parts, platform, version):
    """The line a text IR site needs, keeping the air version the source asked for."""
    return 'target triple = "%s-apple-%s%s"' % (parts['air'], platform, version)


def scan(where, blob):
    """Every declaration in one file, with the file kind that decides whether editing can help."""
    how = kind(blob)
    rows = []
    for m in TRIPLE.finditer(blob.decode('utf-8', 'replace')):
        parts = parse(m.group(0))
        rows.append((where, m.group(0), parts['platform'], parts['os'], how))
    return rows


def selftest():
    text = b'target triple = "air64_v28-apple-macosx26.0.0"'
    assert kind(text) == 'text'
    bit = BITCODE + b'\x00' * 40 + text
    assert kind(bit) == 'bitcode'
    assert scan('a.ll', text) == [('a.ll', 'air64_v28-apple-macosx26.0.0', 'macosx', '26.0.0', 'text')]
    assert scan('a.air', bit)[0][4] == 'bitcode'
    parts = parse('air64_v28-apple-macosx26.0.0')
    assert parts == {'air': 'air64_v28', 'version': 28, 'platform': 'macosx', 'os': '26.0.0'}, parts
    # Retargeting keeps the air version: it is the compiler's promise, not a name to shorten.
    assert retarget(parts, 'ios', '16.5.0') == 'target triple = "air64_v28-apple-ios16.5.0"'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = []
    for base in ('3rds', 'package', 'patches'):
        for path in sorted((ROOT / base).rglob('*')):
            if not path.is_file() or path.stat().st_size > 40_000_000:
                continue
            try:
                blob = path.read_bytes()
            except OSError:
                continue
            if b'target triple' not in blob and BITCODE not in blob[:4096]:
                continue
            rows.extend(scan(path.relative_to(ROOT), blob))
    if not rows:
        print('no AIR target declaration in the tree')
        return 0
    for where, triple, platform, os_version, how in rows:
        print('%-52s %-30s %-8s %s' % (where, triple, platform, how))
    text_sites = [r for r in rows if r[4] == 'text']
    print('%d declaration(s): %d editable in place, %d need a recompile'
          % (len(rows), len(text_sites), len(rows) - len(text_sites)))
    for where, triple, platform, os_version, how in text_sites:
        if platform != 'ios':
            print('  %s -> %s' % (where, retarget(parse(triple), 'ios', '16.5.0')))
    # The air version is the toolchain's promise about language features, not a label: a name edit that keeps
    # it is only correct when the compiler that produced it can target the platform at all.
    print('  retargeting is a name change; the air version has to come from a toolchain that targets iOS')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
