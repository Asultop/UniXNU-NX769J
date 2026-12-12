"""Where the rotation kernel came from, and whether it still matches.

The shader in this port is not written here. It is the sibling port's file, and the sibling targets iOS 26, which
is why its triple says macosx26.0.0. This judge proves the provenance instead of assuming it, so the triple
question can be asked of the right file.
"""
import argparse
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCH = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/g1-adrenometal-nx789j.patch'
OURS = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'
HEADER = 'diff --git a/shaders/rotate_surface.ll'


def from_patch(text, header=HEADER):
    """The added side of the hunk that creates the named file."""
    lines = text.splitlines()
    for at, line in enumerate(lines):
        if line.startswith(header):
            break
    else:
        return None
    body = []
    started = False
    for line in lines[at + 1:]:
        if line.startswith('@@'):
            started = True
            continue
        if not started:
            continue
        if line.startswith('diff --git'):
            break
        if line.startswith('+'):
            body.append(line[1:])
    return chr(10).join(body) + chr(10) if body else None


def judge(patch_text, ours):
    sibling = from_patch(patch_text)
    rows = []
    rows.append(('the sibling patch carries the kernel', sibling is not None,
                 '%d line(s)' % (sibling.count(chr(10)) if sibling else 0)))
    if sibling is None or ours is None:
        return rows
    rows.append(('this port has a copy', True, '%d line(s)' % ours.count(chr(10))))
    same = hashlib.sha256(sibling.encode()).hexdigest() == hashlib.sha256(ours.encode()).hexdigest()
    rows.append(('the copy is byte for byte the sibling file', same,
                 hashlib.sha256(ours.encode()).hexdigest()[:12]))
    triple = [line for line in ours.splitlines() if line.startswith('target triple')]
    rows.append(('the triple comes with the sibling file', bool(triple),
                 triple[0].split('=')[-1].strip() if triple else 'none'))
    return rows


def selftest():
    import tempfile
    body = ['; kernel', 'target triple = "air64_v28-apple-ios16.5.0"', 'define void @rotate_surface() {', '}']
    patch = ('diff --git a/shaders/rotate_surface.ll b/shaders/rotate_surface.ll' + chr(10)
             + 'new file mode 100644' + chr(10) + '--- /dev/null' + chr(10)
             + '+++ b/shaders/rotate_surface.ll' + chr(10) + '@@ -0,0 +1,4 @@' + chr(10)
             + chr(10).join('+' + line for line in body) + chr(10))
    made = from_patch(patch)
    assert made == chr(10).join(body) + chr(10), repr(made)
    rows = judge(patch, made)
    assert all(ok for _, ok, _ in rows), rows
    assert 'ios16.5' in rows[3][2], rows[3]

    # A copy that has drifted is not the sibling file any more, and the row says which.
    drifted = made.replace('}', '}', 1) + '; local edit' + chr(10)
    rows = judge(patch, drifted)
    assert [name for name, ok, _ in rows if not ok] == ['the copy is byte for byte the sibling file'], rows

    # A patch without the file is a gap, not a crash.
    rows = judge('diff --git a/other.rs b/other.rs' + chr(10), made)
    assert not rows[0][1], rows
    with tempfile.TemporaryDirectory() as room:
        assert judge(patch, None)[0][1]
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = judge(PATCH.read_text(encoding='utf-8', errors='replace'),
                 OURS.read_text(encoding='utf-8', errors='replace') if OURS.exists() else None)
    gaps = 0
    for check, ok, detail in rows:
        print('%-46s %-9s %s' % (check, 'ok' if ok else 'gap', detail))
        gaps += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
