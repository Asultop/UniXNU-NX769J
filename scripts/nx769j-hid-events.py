#!/usr/bin/env python3
"""Check the shape of the HID key events the port injects for the side keys.

A side key only works if iOS routes the event to something that acts on it, and
that routing is decided by the usage page and usage carried in the event. A volume
key sent on the Generic Desktop page instead of Consumer is delivered successfully
and does nothing, which is why a delivery counter cannot catch it.

The check reads the injector and its callers:

  the injector builds the event on kHIDPage_Consumer and passes its edge argument
    straight through, so no caller can pin an edge
  the callers pass three usages, and they are the Consumer usages iOS acts on:
      kHIDUsage_Csmr_Power            0x30
      kHIDUsage_Csmr_VolumeIncrement  0xE9
      kHIDUsage_Csmr_VolumeDecrement  0xEA
  kHIDUsage_Csmr_Menu 0x40 is allowed as the Home key

Usage: nx769j-hid-events.py [--root PATH]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REQUIRED = {
    "kHIDUsage_Csmr_Power": 0x30,
    "kHIDUsage_Csmr_VolumeIncrement": 0xE9,
    "kHIDUsage_Csmr_VolumeDecrement": 0xEA,
}
ALLOWED = dict(REQUIRED, **{"kHIDUsage_Csmr_Menu": 0x40})
INJECT = re.compile(r"keyboardEvent\((.*?)\)\s*;", re.S)
TABLE = re.compile(r"usages\[\s*\]\s*=\s*\{(.*?)\};", re.S)
ENTRY = re.compile(r"(kHIDUsage_Csmr_\w+)")
KEYCODE = re.compile(r"(kKey[A-Za-z]+)\s*=\s*(\d+)")


def injector(source):
    """(page text, edge text) of the first keyboardEvent() call, or (None, None)."""
    for body in INJECT.findall(source):
        parts = [part.strip() for part in body.split(",")]
        if len(parts) >= 4 and "IOOptionBits" not in body and "Void" not in body:
            return parts[-3], parts[-1]
    return None, None


def usages(source):
    """The Consumer usages in the injector's table, in key-code order."""
    body = TABLE.search(source)
    return ENTRY.findall(body.group(1)) if body else []


ORDER = ["kHIDUsage_Csmr_Power", "kHIDUsage_Csmr_VolumeIncrement",
         "kHIDUsage_Csmr_VolumeDecrement", "kHIDUsage_Csmr_Menu"]


def keycodes(source):
    """kKey* constants the reader passes to the injector."""
    return {name: int(value) for name, value in KEYCODE.findall(source)}


def verdicts(source, table):
    page, edge = injector(source)
    lines = []
    if page is None:
        return ["no keyboardEvent() call with an explicit page and edge", "problems: 2"]
    page_value = table.get(page)
    if page == "kHIDPage_Consumer" or page_value == 0x0C:
        lines.append("page %s ok" % page)
        problems = 0
    else:
        lines.append("page %s is not kHIDPage_Consumer" % page)
        problems = 1
    if re.fullmatch(r"\d+", edge or ""):
        lines.append("edge is pinned to %s, so press and release look the same" % edge)
        problems += 1
    else:
        lines.append("edge %s passes through" % edge)
    seen = usages(source)
    if not seen:
        lines.append("no usages[] table in the injector")
        return lines + ["problems: %d" % (problems + 1)]
    for index, name in enumerate(seen):
        expected = ORDER[index] if index < len(ORDER) else None
        if name == expected:
            lines.append("key %d %-34s %#04x ok" % (index, name, ALLOWED.get(name, 0)))
        else:
            lines.append("key %d %-34s expected %s" % (index, name, expected))
            problems += 1
    if len(seen) != len(ORDER):
        lines.append("table has %d entries, the key codes reach %d" % (len(seen), len(ORDER)))
        problems += 1
    codes = keycodes(source)
    for index, name in enumerate(ORDER):
        symbol = {0: "kKeyPower", 1: "kKeyVolumeUp", 2: "kKeyVolumeDown", 3: "kKeyHome"}[index]
        if symbol in codes:
            if codes[symbol] == index:
                lines.append("reader %-14s %d ok" % (symbol, codes[symbol]))
            else:
                lines.append("reader %-14s %d, table expects %d" % (symbol, codes[symbol], index))
                problems += 1
    lines.append("problems: %d" % problems)
    return lines


def selftest():
    table = {"kHIDPage_Consumer": 0x0C, "kHIDPage_GenericDesktop": 0x01}
    good = ("IOHIDEvent *e = IOHIDEvent::keyboardEvent(mach_absolute_time(), "
            "kHIDPage_Consumer, usage, down);\n\t"
            "static const UInt32 usages[] = {\n"
            "\t\tkHIDUsage_Csmr_Power, kHIDUsage_Csmr_VolumeIncrement,\n"
            "\t\tkHIDUsage_Csmr_VolumeDecrement, kHIDUsage_Csmr_Menu,\n\t};\n")
    rows = verdicts(good, table)
    assert rows[-1] == "problems: 0", rows

    bad_page = good.replace("kHIDPage_Consumer, usage", "kHIDPage_GenericDesktop, usage")
    assert verdicts(bad_page, table)[0].endswith("not kHIDPage_Consumer"), verdicts(bad_page, table)

    pinned = good.replace(", usage, down)", ", usage, 1)")
    assert "pinned" in " ".join(verdicts(pinned, table)), verdicts(pinned, table)

    swapped = good.replace("kHIDUsage_Csmr_Power, kHIDUsage_Csmr_VolumeIncrement",
                          "kHIDUsage_Csmr_VolumeIncrement, kHIDUsage_Csmr_Power")
    rows = verdicts(swapped, table)
    assert rows[-1] == "problems: 2", rows

    short = good.replace("kHIDUsage_Csmr_VolumeDecrement, kHIDUsage_Csmr_Menu,\n", "")
    rows = verdicts(short, table)
    assert "table has 2 entries" in " ".join(rows), rows
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=ROOT)
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    source = ""
    for path in sorted((args.root / "package/hid").glob("SweetHID*.cpp")):
        source += path.read_text(errors="replace")
    if not source:
        print("no package/hid/SweetHID*.cpp under %s" % args.root)
        return 1
    for path in sorted((args.root / "package/keys").glob("Nx769jKeys.cpp")):
        source += path.read_text(errors="replace")
    rows = verdicts(source, {"kHIDPage_Consumer": 0x0C})
    print("\n".join(rows))
    return 0 if rows[-1] == "problems: 0" else 1


if __name__ == "__main__":
    sys.exit(main())
