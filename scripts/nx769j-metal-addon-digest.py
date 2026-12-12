"""Check that the package entry table and the build digest describe the same files.

Two lists decide what reaches the device: the shasum line in the build, and the entry table in the
packager. A file in the table and not in the digest is installed without a recorded hash, so it can be
replaced later and nothing notices. A digest entry that never ships is a file whose hash buys nothing.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / 'scripts/build-nx769j-metal.sh'
PACKER = ROOT / 'scripts/make-nx769j-gpu-addon.py'
ENTRY = re.compile(r"\('([^']+)',\s*0o[0-7]+,\s*(?:executables\[(\d+)\]|(bundle / '[^']+'))\)")
EXECUTABLES = re.compile(r'executables = \[(.*?)\]', re.S)
DIGEST = re.compile(r'shasum -a 256 ((?:(?!shasum).)*?)>\s*SHA256SUMS', re.S)
GENERATED = ('addons/NativeAdrenoMetal.clients', 'addons/NativeAdrenoMetal.manifest')


def shipped(packer_text):
    """Entry name to the name it has in the output directory."""
    value = EXECUTABLES.search(packer_text)
    table = []
    if value:
        for piece in value.group(1).split(','):
            piece = piece.strip()
            inner = re.search(r"bundle / '([^']+)'", piece) or re.search(r"OUT / '([^']+)'", piece)
            if inner and 'bundle' in piece:
                table.append('NativeAdrenoMetal.bundle/' + inner.group(1))
            elif inner:
                table.append(inner.group(1))
            else:
                table.append(piece)
    rows = []
    for name, index, literal in ENTRY.findall(packer_text):
        if name in GENERATED:
            continue
        source = table[int(index)] if index else 'NativeAdrenoMetal.bundle/' + literal.split("'")[1]
        rows.append((name, source))
    return rows


def digested(build_text):
    """The names the shasum line covers, with the run-time substitute resolved both ways."""
    found = DIGEST.findall(build_text)
    if not found:
        return [], None
    # The last one is the sums file; earlier pipelines hash a single file into the record.
    segment = found[-1]
    optional = re.findall(r'echo ([A-Za-z0-9_.-]+)', segment)
    plain = re.sub(r'\$\([^)]*\)', ' ', segment).split()
    names = [token for token in plain if not token.startswith('-') and token != '\\']
    return names + optional, segment


def judge(build_text, packer_text):
    rows = []
    digest, segment = digested(build_text)
    pieces = shipped(packer_text)
    rows.append(('the build writes a digest', bool(digest), '%d name(s)' % len(digest) if digest else 'no shasum line'))
    rows.append(('the packager has an entry table', bool(pieces), '%d entry(s)' % len(pieces)))
    missing = [source for _, source in pieces if source not in digest]
    rows.append(('every shipped file is digested', not missing,
                 'not digested: ' + ', '.join(missing) if missing else 'all covered'))
    build_only = [name for name in digest if name not in {source for _, source in pieces}]
    rows.append(('digest entries that never ship are named', build_only == ['PROVENANCE'],
                 ', '.join(build_only) if build_only else 'none'))
    unique = len({name for name, _ in pieces})
    rows.append(('entry names are distinct', unique == len(pieces), '%d distinct of %d' % (unique, len(pieces))))
    return rows


def selftest():
    build = 'cd "$OUT" && shasum -a 256 NativeAdrenoMetal.bundle/x PROVENANCE v $( [ -e m ] && echo m ) > SHA256SUMS'
    packer = ("executables = [bundle / 'x', OUT / 'v', OUT / 'm']\n"
              "    files = [\n"
              "        ('addons/NativeAdrenoMetal.bundle/x', 0o755, executables[0]),\n"
              "        ('bin/v', 0o755, executables[1]),\n"
              "        ('bin/m', 0o755, executables[2]),\n"
              "    ]\n")
    rows = judge(build, packer)
    assert all(ok for _, ok, _ in rows), rows
    rows = judge(build.replace('$( [ -e m ] && echo m ) ', ''), packer)
    failed = [(check, detail) for check, ok, detail in rows if not ok]
    assert failed and failed[0][0] == 'every shipped file is digested', failed
    assert 'm' in failed[0][1], failed
    rows = judge('nothing here', packer)
    assert not rows[0][1], rows
    rows = judge(build, packer.replace("'bin/v'", "'bin/m'"))
    assert not [ok for check, ok, _ in rows if check == 'entry names are distinct'][0], rows
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = judge(Path(BUILD).read_text(encoding='utf-8', errors='replace'),
                 Path(PACKER).read_text(encoding='utf-8', errors='replace'))
    failed = 0
    for check, ok, detail in rows:
        print('%-42s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
