#!/usr/bin/env python3
"""Run every judge's selftest and report the suite in one table.

The gate covers the checks that decide the objective. The rest of the scripts each carry a
selftest that pins what their fixtures must produce, and after a long sequence of edits the
only cheap way to know none of them rotted is to run them all. A script that needs a capture
or a device tree instead of a selftest is reported as skipped, not as a failure.

Usage: nx769j-sweep.py [--quiet]
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP = ('flash-boot', 'console-read', 'console-send', 'after-boot', 'sahara', 'edl-probe',
        'power-gate', 'sweep')


def classify(name, output, code):
    """'ok', 'skipped' or 'failed' for one script's run."""
    said = output.strip().splitlines()[-1] if output.strip() else ''
    if 'the following arguments are required' in output:
        return 'skipped', 'needs an argument, not a selftest'
    # Success is not one phrase: a script may end on its own summary line, so a clean exit
    # counts when the last word says so.
    if code == 0 and (said.endswith('ok') or 'selftest ok' in output or 'parses' in output):
        return 'ok', said[:60]
    if code != 0 and 'No such file or directory' in output:
        return 'skipped', 'no selftest entry point'
    return 'failed', said[:70]


def selftest():
    assert classify('x', 'selftest ok', 0)[0] == 'ok'
    assert classify('x', 'error: the following arguments are required: dtb', 2)[0] == 'skipped'
    real = "FileNotFoundError: [Errno 2] No such file or directory: '--selftest'"
    assert classify('x', real, 1)[0] == 'skipped'
    assert classify('x', 'AssertionError: rows', 1)[0] == 'failed'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--quiet', action='store_true')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    counts = {'ok': 0, 'skipped': 0, 'failed': 0}
    failures = []
    for path in sorted(HERE.glob('nx769j-*.py')):
        if any(word in path.name for word in SKIP):
            continue
        done = subprocess.run([sys.executable, str(path), '--selftest'],
                              capture_output=True, text=True)
        state, detail = classify(path.name, done.stdout + done.stderr, done.returncode)
        counts[state] += 1
        if state == 'failed':
            failures.append((path.name, detail))
        if not args.quiet or state == 'failed':
            print('%-8s %-34s %s' % (state, path.name, detail))
    print('%d ok, %d skipped, %d failed' % (counts['ok'], counts['skipped'], counts['failed']))
    for name, detail in failures:
        print('failed: %s %s' % (name, detail))
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())