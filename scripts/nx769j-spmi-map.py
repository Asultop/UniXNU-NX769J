#!/usr/bin/env python3
"""Group a captured arbiter dump into a per-slave peripheral map.

The console prints one "NX769J SPMI api A ppid PPPP owner O" line per mapped
APID. A PPID is slave << 8 | peripheral, so the capture is a complete inventory
of what the PMIC bus exposes.
"""
import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

LINE = re.compile(r"NX769J SPMI api (\d+) ppid ([0-9a-f]{4}) owner (\d+)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("capture", type=Path)
    parser.add_argument("--full", action="store_true", help="print every peripheral address")
    args = parser.parse_args()
    text = args.capture.read_bytes().decode("utf-8", "replace")
    entries = {}
    for apid, ppid, owner in LINE.findall(text):
        entries[int(ppid, 16)] = (int(apid), int(owner))
    print(f"mapped peripherals: {len(entries)}")
    by_slave = defaultdict(list)
    for ppid in entries:
        by_slave[ppid >> 8].append(ppid & 0xff)
    for slave in sorted(by_slave):
        addresses = sorted(by_slave[slave])
        shown = " ".join(f"{a:02x}" for a in addresses) if args.full else \
            " ".join(f"{a:02x}" for a in addresses[:24]) + (" ..." if len(addresses) > 24 else "")
        print(f"slave {slave:3d}: {len(addresses):3d}  {shown}")


if __name__ == "__main__":
    main()
