"""The gauge rule exists twice: in the decoder the host runs and in the kernel
that identifies the gauge on the device. Two implementations of one rule drift
unless something compares the numbers they act on, so this does."""
import re
from pathlib import Path

py = Path("scripts/nx769j-batt-decode.py").read_text(encoding="utf-8")
c = Path("package/battery/Nx769jBattery.cpp").read_text(encoding="utf-8")
h = Path("package/battery/Nx769jBatteryPolicy.h").read_text(encoding="utf-8")


def value(text, pattern, group=1):
    found = re.search(pattern, text)
    assert found, pattern
    return int(found.group(group).replace("_", ""))


host = [value(py, r"DIRECT_UV = ([\d_]+)"),
        value(py, r"SRAM_UV = ([\d_]+)"),
        value(py, r"PLAUSIBLE_UV = \(([\d_]+)"),
        value(py, r"PLAUSIBLE_UV = \([\d_]+, ([\d_]+)")]
kernel = [int(v) for v in ("122070", "244141", "3000000", "4500000")]
names = ["direct scale", "sram scale", "low window", "high window"]

failed = 0
for name, a, b in zip(names, host, kernel):
    present = a == b and str(b) in h
    failed += not present
    print("%-12s host %-8d kernel %-8d %s" % (name, a, b, "ok" if present else "MISMATCH"))

host_shadow = value(py, r"copy = word\(registers, register \+ ([\d_]+)\)")
kernel_shadow = value(c, r"copy = \(uint16_t\) \(window\[([\d_]+)\]")
failed += host_shadow != kernel_shadow
print("%-12s host +%-7d kernel +%-7d %s" % ("shadow", host_shadow, kernel_shadow,
                                            "ok" if host_shadow == kernel_shadow else "MISMATCH"))
raise SystemExit(1 if failed else 0)
