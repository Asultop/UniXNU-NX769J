#!/usr/bin/env python3
"""Perturb what a check reads and confirm the check notices.

Thirty checks pass, and several of them had defects that looked exactly like the thing
they were checking - a label compared against the wrong spelling, a path that silently
resolved elsewhere. A check that cannot fail is worse than no check, so each entry here
copies the artefact a check reads - or writes a capture - breaks one specific thing, and
requires the check to say so. The capture cases assert both readings: the clean one must
produce the good phrase before the broken one is allowed to produce the bad one.
to say so.

Usage: nx769j-gate-mutations.py   |   --selftest
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COMPONENT = ROOT / 'out/cdc-shot-host/NativeAdrenoCpInit.cpp.snapshot'
PWREG = ROOT / 'out/cdc-shot-host/NativeAdrenoPwrupRegs.h.snapshot'
DEFS = ROOT / 'out/cdc-shot-host/NativeAdrenoA740HwInit.h.snapshot'
PORT = ROOT / 'package/gpu/GpuCommand.cpp'
DOCS = ROOT / 'docs'


def run(argv):
    """(exit code, output) for one check run."""
    done = subprocess.run([sys.executable] + argv, cwd=str(ROOT),
                          capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def broken_copy(source, swap):
    """A copy of source with swap applied, in its own directory."""
    folder = Path(tempfile.mkdtemp())
    copy = folder / source.name
    text = source.read_text(errors='replace')
    for old, new in swap:
        assert old in text, 'mutation anchor missing: %r' % old
        text = text.replace(old, new, 1)
    copy.write_text(text, encoding='utf-8')
    return folder, copy


def cpinit_mask(work):
    """The port's mask bit moves, and the comparison must show a different word."""
    folder, copy = broken_copy(COMPONENT, [('(1u<<0)|', '(1u<<9)|')])
    try:
        code, out = run([str(HERE / 'nx769j-cpinit-words.py'), '--component', str(copy)])
        return code != 0 and 'packet 1 word 1' in out, out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def aperture_bound(work):
    """The loop stops one pipe early, so BV must appear as not selected."""
    folder, copy = broken_copy(PORT, [('pipe <= 2; ++pipe', 'pipe <= 1; ++pipe')])
    try:
        code, out = run([str(HERE / 'nx769j-aperture.py'), '--port', str(copy)])
        return 'A7XX_PIPE_BV(2)' in out.split('not selected:')[-1], out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def pwrup_short(work):
    """One offset leaves the list, so the check may not call it complete."""
    folder, copy = broken_copy(PWREG, [('    0x00000e09,\n', '')])
    try:
        code, out = run([str(HERE / 'nx769j-pwrup-list.py'), '--component', str(copy),
                         '--defines', str(DEFS)])
        return 'complete' not in out, out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def doc_number(work):
    """A cited offset is wrong by one, and the check must name the line."""
    folder = Path(tempfile.mkdtemp())
    try:
        (folder / 'claim.md').write_text('see CP_RB_WPTR (0x0805) for the doorbell\n', encoding='utf-8')
        code, out = run([str(HERE / 'nx769j-doc-claims.py'), '--docs', str(folder)])
        return code != 0 and 'CP_RB_WPTR at 0x0805' in out, out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def capture_case(lines, consumer):
    """(exit code, output) for one consumer run over a written capture."""
    folder = Path(tempfile.mkdtemp())
    try:
        path = folder / 'fixture.log'
        path.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')
        return run([str(HERE / consumer), str(path)])
    finally:
        shutil.rmtree(folder, ignore_errors=True)


EXEC = ('NX769J GPU exec: RBBM_STATUS 00000003 INT 00000000 cp-int 00005 protect 00000000 '
        'stat 0 opcode 00000000 rptr/wptr 0/4 shadow 0 fence 1 rptraddr 03051000 sqe 03050000 '
        'smmu-fsr 0 intmask 33d283c2 ifh 0 wptr 4/0/0/0 fencepolls 4')


def wptr_poll(_work):
    """A read that was checked must stop reading as checked when the poll disappears."""
    code, before = capture_case([EXEC, 'NX769J GPU sqe: base 03050000 first f0d1f003'],
                               'nx769j-capture-report.py')
    if 'hook was read 4 time' not in before:
        return False, before
    code, after = capture_case([EXEC.replace('fencepolls 4', 'fencepolls 0'),
                               'NX769J GPU sqe: base 03050000 first f0d1f003'],
                              'nx769j-capture-report.py')
    return 'never reached' in after and 'hook was read' not in after, after


def sqe_content(_work):
    """A base with content must stop reading as fine when the content is zero."""
    code, before = capture_case([EXEC, 'NX769J GPU sqe: base 03050000 first f0d1f003'],
                               'nx769j-capture-report.py')
    if 'did not run or did not land' in before:
        return False, before
    code, after = capture_case([EXEC, 'NX769J GPU sqe: base 03050000 first 00000000'],
                              'nx769j-capture-report.py')
    return 'did not run or did not land' in after, after


def keys_baseline(_work):
    """A held key must be reported separately from a relaxed baseline."""
    clean = 'NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0'
    pressed = 'NX769J KEYS baseline pon 80 gpio 01 -> power 1 volume-down 0 volume-up 0'
    code, before = capture_case([clean], 'nx769j-milestone.py')
    if 'read relaxed at boot' not in before:
        return False, before
    code, after = capture_case([pressed], 'nx769j-milestone.py')
    return 'read pressed at boot' in after and 'read relaxed at boot' not in after, after


CASES = (
    ('cpinit mask bit', cpinit_mask),
    ('aperture loop bound', aperture_bound),
    ('pwrup list entry', pwrup_short),
    ('doc offset', doc_number),
    ('wptr poll', wptr_poll),
    ('sqe content', sqe_content),
    ('keys baseline', keys_baseline),
)


def selftest():
    """The harness itself: a swap that is not applied must be reported, not ignored."""
    try:
        broken_copy(COMPONENT, [('this text is not in the file', 'x')])
    except AssertionError as error:
        assert 'mutation anchor missing' in str(error), error
    else:
        raise AssertionError('a missing anchor was accepted')
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    failures = 0
    for name, case in CASES:
        try:
            noticed, out = case(None)
        except AssertionError as error:
            print('%-22s SKIP  %s' % (name, error))
            failures += 1
            continue
        print('%-22s %s' % (name, 'notices' if noticed else 'MISSED'))
        if not noticed:
            failures += 1
            print('  last lines: ' + ' / '.join(out.strip().splitlines()[-3:]))
    print('mutations: %d case(s), %d missed' % (len(CASES), failures))
    return 0 if failures == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
