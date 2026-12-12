"""List the steps from the patches to a composited window and say which step a judge covers.

A green suite says the judges that exist pass. It does not say which steps have no judge, and those
are the ones that fail silently later. This table names each step, the judge that covers it, and the
reason when nothing does.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

STEPS = [
    ('the kernel publishes a plugin name and class', ['nx769j-metal-plist.py']),
    ('the bundle sits where discovery looks for it', ['nx769j-metal-bundle-tree.py']),
    ('the client list names the compositor', ['nx769j-metal-clients-ship.py']),
    ('the sources are rebuilt from the patches', ['nx769j-metal-import.py']),
    ('the entry binary is compiled', None),
    ('the Rust ABI matches the qualified paths', ['nx769j-metal-contract.py']),
    ('every pixel format maps to a Vulkan one', ['nx769j-metal-formats.py']),
    ('the AIR container is recognised and cached', ['nx769j-metal-air.py']),
    ('the rotation kernel maps texels as documented', ['nx769j-rotate-reference.py']),
    ('the rotation parameter words are the kernel words', ['nx769j-rotate-params.py']),
    ('the stored extent ends where the writes end', ['nx769j-rotate-extent.py']),
    ('a row copy is refused where the mapping is strided', ['nx769j-rotate-rows.py']),
    ('the shaders are compiled for the target triple', ['nx769j-shader-toolchain.py']),
    ('the trust cache records match the header', ['nx769j-trust-cache-layout.py']),
    ('the digest width agrees across the files that use it', ['nx769j-digest-width.py']),
    ('the device loads the driver and composites', None),
]

# A judge that exists is not a judge that passes. These are the ones whose own output still names an
# open check, so a covered step is not read as a green one.
OPEN = {
    'nx769j-shader-toolchain.py': 'no toolchain here, so compilation is unmeasured',
    'nx769j-metal-air.py': 'the shader triple is macosx26.0.0 where the target is ios16.5',
    'nx769j-metal-bundle-tree.py': 'the executable is absent, which is the entry binary step',
    'nx769j-rotate-rows.py': 'the flag misses two cases until a caller uses the new predicate',
}

REASONS = {
    'the entry binary is compiled': 'no macOS toolchain on this machine and the file is one of the conflicts',
    'the device loads the driver and composites': 'needs a boot of boot-shot.img, blocked on a power cycle',
}


def judge(root, steps):
    """Return (rows, covered, uncovered) for the steps under root."""
    rows = []
    for step, names in steps:
        if not names:
            rows.append((step, [], REASONS.get(step, 'nothing'), 'uncovered'))
            continue
        missing = [n for n in names if not (Path(root) / n).exists()]
        if missing:
            rows.append((step, names, 'missing: ' + ', '.join(missing), 'uncovered'))
            continue
        untested = [n for n in names
                    if '--selftest' not in (Path(root) / n).read_text(encoding='utf-8', errors='replace')]
        if untested:
            rows.append((step, names, 'no selftest: ' + ', '.join(untested), 'uncovered'))
            continue
        open_notes = [OPEN[n] for n in names if n in OPEN]
        rows.append((step, names, 'open: ' + '; '.join(open_notes) if open_notes else 'checked', 'covered'))
    covered = sum(1 for row in rows if row[3] == 'covered')
    return rows, covered, len(rows) - covered


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        (room / 'a.py').write_text('ap.add_argument("--selftest")\n', encoding='utf-8')
        (room / 'b.py').write_text('print(1)\n', encoding='utf-8')
        rows, covered, uncovered = judge(room, [('with a judge', ['a.py']), ('nobody', None)])
        assert (covered, uncovered) == (1, 1), (rows, covered, uncovered)
        # A judge that cannot selftest covers nothing, and the row says which script.
        rows, covered, uncovered = judge(room, [('untestable', ['b.py'])])
        assert covered == 0 and 'no selftest: b.py' in rows[0][2], rows
        # A named judge that is not there is uncovered rather than assumed present.
        rows, covered, _ = judge(room, [('absent', ['nope.py'])])
        assert covered == 0 and 'missing: nope.py' in rows[0][2], rows
        # And the real table has to name a reason for every step nothing covers.
        for step, names in STEPS:
            if not names:
                assert REASONS.get(step), step
        # Every open note has to belong to a script the table actually lists.
        listed = {n for _, names in STEPS if names for n in names}
        assert set(OPEN) <= listed, set(OPEN) - listed
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows, covered, uncovered = judge(HERE, STEPS)
    for step, names, detail, status in rows:
        print('%-52s %-9s %s' % (step, status, ', '.join(names) if names else detail))
    opens = sum(1 for _, _, detail, _ in rows if detail.startswith('open:'))
    print('%d step(s), %d covered (%d with an open check), %d uncovered'
          % (len(rows), covered, opens, uncovered))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
