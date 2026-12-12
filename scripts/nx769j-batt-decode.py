#!/usr/bin/env python3
"""Read a gauge window out of a captured console log.

Two decoders exist for the same counts: 122.070 uV per count for the direct
batt-info registers and 244.141 uV for the SRAM copy, the same factor of two
that makes one raw count of 0x4000 read as 2 V through the registers and 4 V
through the SRAM. A battery voltage between 3.0 V and 4.5 V therefore names the
path by itself, which is why this tool prints both instead of picking one.

A value is only reported when its shadow copy six bytes later matches, the way
fg-util.c pairs every measurement, because the gauge updates between the two bus
reads and a disagreeing pair is a torn read.

    python scripts/nx769j-batt-decode.py --selftest
    python scripts/nx769j-batt-decode.py capture/console.bin
"""
import argparse
import re
import sys

DIRECT_UV = 122070      # 122.070 uV per count, in nV
SRAM_UV = 244141        # 244.141 uV per count, in nV
DIRECT_UA = 488281
SRAM_UA = 488282
PLAUSIBLE_UV = (3_000_000, 4_500_000)

SPMI = re.compile(r"NX769J SPMI p ([0-9a-f]{4}) r ([0-9a-f]{2}):((?: [0-9a-f?]{2})+)")
BATT = re.compile(r"NX769J BATT p ([0-9a-f]{4}) v ([0-9a-f]{4}) d (\d+) uV s (\d+) uV")


def microvolts(count, sram):
    return count * (SRAM_UV if sram else DIRECT_UV) // 1000


def microamps(count, sram):
    signed = count - 0x10000 if count & 0x8000 else count
    return signed * (SRAM_UA if sram else DIRECT_UA) // 1000


def plausible(uv):
    return PLAUSIBLE_UV[0] <= uv <= PLAUSIBLE_UV[1]


def word(registers, register):
    """The little-endian 16-bit word at a register, or None when a byte is missing."""
    low, high = registers.get(register), registers.get(register + 1)
    if low is None or high is None:
        return None
    return low | high << 8


def pairs(windows):
    """Yield (ppid, register, value, copy) for every shadow pair a window holds."""
    for ppid, registers in windows.items():
        for register in sorted(registers):
            value = word(registers, register)
            copy = word(registers, register + 6)
            if value is None or copy is None:
                continue
            yield ppid, register, value, copy


def windows(text):
    """Keep the last observed byte at each register. A failed read invalidates that byte."""
    parsed = {}
    for ppid, register, body in SPMI.findall(text):
        registers = parsed.setdefault(int(ppid, 16), {})
        base = int(register, 16)
        for offset, cell in enumerate(body.split()):
            address = base + offset
            if "?" in cell:
                registers.pop(address, None)
            else:
                registers[address] = int(cell, 16)
    return parsed


def analyse(text):
    found = []
    for ppid, register, value, copy in pairs(windows(text)):
        if value != copy or value in (0, 0xFFFF):
            continue
        direct, sram = microvolts(value, 0), microvolts(value, 1)
        agree = [name for name, uv in (("direct", direct), ("sram", sram)) if plausible(uv)]
        found.append({
            "ppid": ppid, "register": register, "raw": value,
            "direct_uv": direct, "sram_uv": sram, "path": agree,
        })
    for ppid, raw, direct, sram in BATT.findall(text):
        found.append({
            "ppid": int(ppid, 16), "register": 0xA0, "raw": int(raw, 16),
            "direct_uv": int(direct), "sram_uv": int(sram),
            "path": [name for name, uv in (("direct", int(direct)), ("sram", int(sram))) if plausible(uv)],
        })
    # A candidate is plausible under exactly one decoder; both or neither means
    # the window is not a battery voltage.
    found.sort(key=lambda item: (len(item["path"]) != 1, item["ppid"], item["register"]))
    return found


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("capture", nargs="?", help="captured console log")
    cli.add_argument("--selftest", action="store_true", help="assert the decoders and the pairing rule")
    cli.add_argument("--limit", type=int, default=12)
    args = cli.parse_args()
    if args.selftest:
        # 0x4000 is the documented trap: 2 V direct, 4 V through the SRAM.
        assert abs(microvolts(0x4000, 0) - 2_000_000) < 100, microvolts(0x4000, 0)
        assert abs(microvolts(0x4000, 1) - 4_000_000) < 200, microvolts(0x4000, 1)
        assert plausible(microvolts(0x4000, 1)) and not plausible(microvolts(0x4000, 0))
        # 3.8 V at 122.070 uV per count.
        assert 3_700_000 < microvolts(31130, 0) < 3_900_000, microvolts(31130, 0)
        assert microamps(0x8000, 0) < 0 and microamps(0x7FFF, 0) > 0
        assert microamps(0x8000, 0) == -15_999_992, microamps(0x8000, 0)
        sample = "NX769J SPMI p 0241 r a0: 2a 79 10 00 00 00 2a 79\n"
        rows = analyse(sample)
        assert rows and rows[0]["raw"] == 0x792A and rows[0]["path"] == ["direct"], rows
        torn = "NX769J SPMI p 0241 r a0: 2a 79 10 00 00 00 2b 79\n"
        assert analyse(torn) == [], analyse(torn)
        # dumpWindow prints the high nibble followed by '?' on a failed read.
        unread = "NX769J SPMI p 0241 r a1: 0? ?? f?\n"
        assert windows(sample + unread)[0x0241] == {0xa0: 0x2a, 0xa4: 0, 0xa5: 0, 0xa6: 0x2a, 0xa7: 0x79}
        assert not analyse(sample + unread)
        print("selftest ok")
        return 0
    if not args.capture:
        cli.error("give a capture or --selftest")
    with open(args.capture, "rb") as handle:
        text = handle.read().decode("utf-8", "replace")
    rows = analyse(text)
    if not rows:
        print("no consistent pair found; the gauge is not in this capture")
        return 1
    print("%-6s %-4s %-6s %10s %10s %s" % ("ppid", "reg", "raw", "direct", "sram", "path"))
    for row in rows[: args.limit]:
        print("%04x   %02x   %04x   %8.3f V %8.3f V %s" % (
            row["ppid"], row["register"], row["raw"],
            row["direct_uv"] / 1e6, row["sram_uv"] / 1e6, ",".join(row["path"]) or "-"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
