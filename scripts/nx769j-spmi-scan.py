#!/usr/bin/env python3
"""Rank the power peripherals from a whole-bus SPMI sweep.

A capture from nx769j-spmi=4 holds two windows of every mapped peripheral, so
nothing has to be guessed before the boot: this tool ranks what came back. It
reuses the decoder constants from nx769j-batt-decode.py rather than restating
them, because two copies of 122.070 uV per count drift apart.

Two signals, strongest first:

  paired    a count whose shadow six bytes later agrees and decodes inside
            3.0 V to 4.5 V - the gauge rule, so a torn read never qualifies
  single    a count that decodes inside that band with no shadow to check it

    python scripts/nx769j-spmi-scan.py --selftest
    python scripts/nx769j-spmi-scan.py capture/console.bin
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPMI = re.compile(r"NX769J SPMI p ([0-9a-f]{4}) r ([0-9a-f]{2}):((?: [0-9a-f?]{2})+)")
SHADOW = 6


def decoder():
    path = ROOT / "scripts/nx769j-batt-decode.py"
    spec = importlib.util.spec_from_file_location("batt_decode", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def windows(text):
    """ppid -> {register: byte} over every dump line in the capture."""
    out = {}
    for ppid, base, body in SPMI.findall(text):
        registers = out.setdefault(int(ppid, 16), {})
        for offset, cell in enumerate(body.split()):
            if cell != "??":
                registers[int(base, 16) + offset] = int(cell, 16)
    return out


def words(registers):
    """Even register -> 16-bit little-endian count, when both bytes are present."""
    for register in sorted(registers):
        if register & 1 or register + 1 not in registers:
            continue
        yield register, registers[register] | registers[register + 1] << 8


def scan(registers, decode, shadow=SHADOW):
    rows = []
    for register, count in words(registers):
        for sram_path, microvolts in ((False, decode.microvolts(count, False)),
                                      (True, decode.microvolts(count, True))):
            if not decode.plausible(microvolts):
                continue
            # The shadow decides the verdict only when the block actually has
            # one: a zero at the shadow address is absence, not disagreement,
            # and a torn read is a non-zero shadow that differs.
            partner = register + shadow
            copy = None
            if partner in registers and partner + 1 in registers:
                shadowed = registers[partner] | registers[partner + 1] << 8
                if shadowed:
                    copy = shadowed == count
            rows.append({"register": register, "count": count, "sram": sram_path,
                         "microvolts": microvolts, "paired": bool(copy),
                         "torn": copy is False})
    # A shadow copy is reported once, under the register it shadows.
    seen = {row["register"] for row in rows}
    return [row for row in rows if row["register"] - shadow not in seen]


def rank(parsed, decode):
    report = []
    for ppid, registers in sorted(parsed.items()):
        rows = scan(registers, decode)
        report.append({
            "ppid": ppid,
            "paired": [row for row in rows if row["paired"]],
            "single": [row for row in rows if row["paired"] is False and not row["torn"]],
            "torn": len([row for row in rows if row["torn"]]),
        })
    report.sort(key=lambda entry: (-len(entry["paired"]), -len(entry["single"]), entry["ppid"]))
    return report


def render(report):
    lines = []
    gauges = [entry for entry in report if entry["paired"]]
    singles = [entry for entry in report if entry["single"]]
    for entry in gauges:
        for row in entry["paired"]:
            lines.append("gauge %04x r %02x %04x %s %d uV paired"
                         % (entry["ppid"], row["register"], row["count"],
                            "sram" if row["sram"] else "direct", row["microvolts"]))
    for entry in singles:
        for row in entry["single"]:
            lines.append("single %04x r %02x %04x %s %d uV"
                         % (entry["ppid"], row["register"], row["count"],
                            "sram" if row["sram"] else "direct", row["microvolts"]))
    if not lines:
        lines.append("no plausible battery voltage in the sweep")
    lines.append("swept %d peripherals: %d paired, %d single, %d torn"
                 % (len(report), len(gauges), len(singles),
                    sum(entry["torn"] for entry in report)))
    return "\n".join(lines)


ZERO = "NX769J SPMI p 0162 r a0: 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00"


def selftest():
    decode = decoder()
    text = "\n".join([
        "NX769J SPMI p 0160 r a0: 00 40 00 00 00 00 00 40 00 00 00 00 00 00 00 00",
        "NX769J SPMI p 0161 r a0: 20 40 00 00 00 00 00 00 00 00 00 00 00 00 00 00",
        ZERO,
    ])
    parsed = windows(text)
    assert set(parsed) == {0x160, 0x161, 0x162}, parsed
    report = rank(parsed, decode)
    assert report[0]["ppid"] == 0x160 and report[0]["paired"], report[0]
    assert [row["register"] for row in report[0]["paired"]] == [0xa0], report[0]
    entry = [item for item in report if item["ppid"] == 0x161][0]
    assert entry["single"] and not entry["paired"], entry
    rendered = render(report)
    assert "gauge 0160 r a0 4000 sram 4000006 uV paired" in rendered, rendered
    assert "single 0161" in rendered, rendered
    assert "swept 3 peripherals: 1 paired, 1 single, 0 torn" in rendered, rendered
    torn = windows("NX769J SPMI p 0160 r a0: 00 40 00 00 00 00 00 80 00 00 00 00 00 00 00 00")
    rows = scan(torn[0x160], decode)
    assert rows and all(row["torn"] for row in rows), rows
    empty = render(rank(windows(ZERO), decode))
    assert "no plausible battery voltage" in empty and "swept 1 peripherals" in empty, empty
    print("selftest ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("capture", nargs="?")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.capture:
        parser.error("a capture path or --selftest is required")
    text = Path(args.capture).read_bytes().decode("utf-8", "replace")
    parsed = windows(text)
    if not parsed:
        print("no SPMI windows in the capture")
        return 1
    print(render(rank(parsed, decoder())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
