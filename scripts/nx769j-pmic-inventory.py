#!/usr/bin/env python3
"""Name the PMICs on the SPMI bus from a board or vendor device tree.

Each qcom,spmi-pmic child carries its slave number in reg and the PMIC part in
its node name, which is the half of the inventory the arbiter map cannot supply.
Reads a flattened device tree and prints one line per PMIC.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fdt


def cells(value):
    return [int.from_bytes(value[i:i + 4], "big") for i in range(0, len(value) - 3, 4)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dtb", type=Path)
    args = parser.parse_args()
    nodes = dict(fdt.walk(args.dtb.read_bytes()))
    rows = {}
    for path, props in nodes.items():
        compat = props.get("compatible", b"").decode("utf-8", "replace").strip("\x00")
        if compat != "qcom,spmi-pmic":
            continue
        name = path.rsplit("/", 1)[-1]
        reg = props.get("reg")
        values = cells(reg) if reg else []
        slave = values[0] if values else None
        if slave is None or slave > 0x40:
            continue
        rows.setdefault(slave, name)
    for slave in sorted(rows):
        print(f"slave {slave:3d}  {rows[slave]}")
    print(f"{len(rows)} PMICs")


if __name__ == "__main__":
    main()
