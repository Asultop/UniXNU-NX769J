"""Rank the peripherals of a console capture by how much they look like a charger.

The sweep prints one line per sixteen bytes: "NX769J SPMI p PPPP r RR: BB BB ...".
The first 16 bytes of every peripheral are the common block, which is a pointer
table and not a measurement, so scoring starts at 0x10. From there a charger or
fuel gauge block holds aligned sixteen-bit little-endian values in the ranges a
voltage and a current occupy. Nothing here proves a charger; it orders the
peripherals so the next read is aimed instead of exhaustive.
"""
import re
import sys
from pathlib import Path

LINE = re.compile(r"NX769J SPMI p ([0-9a-f]{4}) r ([0-9a-f]{2}): ([0-9a-f ?]+)")
SWEEP = re.compile(r"NX769J SPMI sweep slave (\d+): (\d+) mapped")
FUNCTION_BLOCK = 0x10


def parse(text):
    windows = {}
    for ppid_hex, base_hex, body in LINE.findall(text):
        base = int(base_hex, 16)
        block = windows.setdefault(int(ppid_hex, 16), {})
        for index, token in enumerate(body.split()):
            block[base + index] = None if "?" in token else int(token, 16)
    return windows


def score(block):
    voltages, currents, live = 0, 0, 0
    for address in sorted(block):
        value = block[address]
        if value is None or address < FUNCTION_BLOCK:
            continue
        if value not in (0x00, 0xff):
            live += 1
        if address % 2:
            continue
        high = block.get(address + 1)
        if high is None or value is None:
            continue
        word = value | (high << 8)
        if 2000 <= word <= 5200:
            voltages += 1
        elif 100 <= word <= 8000:
            currents += 1
    return (voltages, currents, live)


def report(text, limit=12):
    windows = parse(text)
    sweeps = SWEEP.findall(text)
    print("sweeps:", sweeps or "none")
    print("peripherals with a window:", len(windows))
    ranked = sorted(windows.items(), key=lambda item: score(item[1]), reverse=True)
    for ppid, block in ranked[:limit]:
        voltages, currents, live = score(block)
        print(f"  ppid {ppid:#06x} (slave {ppid >> 8}, peripheral {ppid & 0xff:#04x})"
              f"  live {live:3d}  voltage-like {voltages:2d}  current-like {currents:2d}")
    return len(windows)


SELF_TEST = (
    "NX769J SPMI sweep slave 7: 3 mapped peripherals\n"
    "NX769J SPMI p 0701 r 00: 01 04 05 06 08 09 0a 0b 0c 0e 0f 14 16 17 18 19\n"
    "NX769J SPMI p 0701 r 10: 02 00 00 00 01 00 00 00 03 00 00 00 00 00 00 00\n"
    "NX769J SPMI p 0710 r 00: 00 00 00 00 64 00 00 00 d0 07 00 00 2c 01 00 00\n"
    "NX769J SPMI p 0710 r 10: e4 0c ac 0d 20 0a 00 00 6d 01 00 00 05 00 00 00\n"
)

if __name__ == "__main__":
    if len(sys.argv) == 1:
        windows = parse(SELF_TEST)
        ranked = sorted(windows.items(), key=lambda item: score(item[1]), reverse=True)
        assert ranked[0][0] == 0x0710, [hex(ppid) for ppid, _ in ranked]
        assert score(windows[0x0710])[0] == 3, score(windows[0x0710])
        print("self test ok", [hex(ppid) for ppid, _ in ranked])
        report(SELF_TEST)
    else:
        text = Path(sys.argv[1]).read_bytes().decode("utf-8", "replace")
        report(text)
