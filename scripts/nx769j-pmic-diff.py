#!/usr/bin/env python3
"""Which PMIC bit tracks the charger, from two captures.

The charger bit is not guessable from the register map: PM8550B's blocks have the
QPNP layout but the meaning of each real-time-status bit belongs to the charger
firmware. The measurable fact is the difference between a capture with the cable
out and one with it in, so this diffs two boot consoles and ranks the bytes that
moved:

  bit    exactly one bit changed - a status latch, the kind a plug flips
  value  a reading moved, which is a measurement and not a presence flag
  ?      the byte was unreadable on one side, so nothing can be said about it

Usage: nx769j-pmic-diff.py UNPLUGGED PLUGGED [--block PPID]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

DUMP = re.compile(r"NX769J SPMI p ([0-9a-f]{4}) r ([0-9a-f]{2}): (.+)$")


def parse(text):
    """{(ppid, offset): [byte or None, ...]} from one or more capture consoles."""
    windows = {}
    for line in text.splitlines():
        match = DUMP.search(line)
        if not match:
            continue
        ppid, off, body = int(match.group(1), 16), int(match.group(2), 16), match.group(3).split()
        values = []
        for item in body:
            if len(item) != 2:
                continue
            if item.endswith("?"):
                values.append(None)
            else:
                values.append(int(item, 16))
        windows[(ppid, off)] = values
    return windows


def classify(old, new):
    """(kind, detail) for one byte that appeared in both captures."""
    if old is None or new is None:
        return "?", "unreadable on one side"
    if old == new:
        return None, None
    delta = old ^ new
    if delta and delta & (delta - 1) == 0:
        bit = delta.bit_length() - 1
        return "bit", "bit %d %d->%d" % (bit, (old >> bit) & 1, (new >> bit) & 1)
    return "value", "%02x->%02x" % (old, new)


def diff(before, after, block=None):
    """Rows for every byte that changed, bit flips first."""
    rows = []
    for key in sorted(set(before) | set(after)):
        ppid, off = key
        if block is not None and ppid != block:
            continue
        if key not in before or key not in after:
            rows.append((2, ppid, off, None, "only in " + ("one capture"), None))
            continue
        old, new = before[key], after[key]
        for index in range(max(len(old), len(new))):
            one = old[index] if index < len(old) else None
            two = new[index] if index < len(new) else None
            kind, detail = classify(one, two)
            if kind:
                rows.append((0 if kind == "bit" else 1 if kind == "value" else 2,
                             ppid, off + index, kind, detail, (one, two)))
    rows.sort(key=lambda row: (row[0], row[1], row[2]))
    return rows


def report(rows):
    lines = ["%d byte(s) moved" % len(rows)]
    for rank, ppid, register, kind, detail, _pair in rows:
        lines.append("  %04x %02x  %-5s %s" % (ppid, register, kind or "", detail or ""))
    bits = sum(1 for row in rows if row[3] == "bit")
    values = sum(1 for row in rows if row[3] == "value")
    lines.append("summary: %d bit flip(s), %d value change(s)" % (bits, values))
    return lines


def selftest():
    before = ("NX769J SPMI p 0060 r 00: 00 12 34 5?\n"
              "NX769J SPMI p 0061 r 10: ff 00\n")
    after = ("NX769J SPMI p 0060 r 00: 00 12 74 50\n"
             "NX769J SPMI p 0062 r 10: 01\n")
    a, b = parse(before), parse(after)
    assert a[(0x60, 0x00)] == [0x00, 0x12, 0x34, None], a
    rows = diff(a, b)
    kinds = [(row[1], row[2], row[3]) for row in rows]
    # 0x34 -> 0x74 is bit 6, 0x12 -> 0x12 unchanged, the unreadable byte is '?',
    # and the two windows present on only one side are reported as such.
    assert (0x60, 0x02, "bit") in kinds, kinds
    assert (0x60, 0x03, "?") in kinds, kinds
    assert any(kind is None for _p, _o, kind in kinds), kinds
    assert rows[0][3] == "bit", rows
    lines = report(rows)
    assert lines[-1].startswith("summary: 1 bit flip"), lines
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("before", nargs="?")
    cli.add_argument("after", nargs="?")
    cli.add_argument("--block", help="only this PPID, in hex")
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.before or not args.after:
        cli.error("two captures or --selftest is required")
    block = int(args.block, 16) if args.block else None
    before = parse(Path(args.before).read_text(errors="replace"))
    after = parse(Path(args.after).read_text(errors="replace"))
    rows = diff(before, after, block)
    print("\n".join(report(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
