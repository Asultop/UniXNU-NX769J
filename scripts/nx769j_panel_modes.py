#!/usr/bin/env python3
"""Extract the authenticated Magic9 60/90/120 Hz command sets.

The ABL DTB and Android dtbo overlay agree byte-for-byte for the selected
panel timing nodes. This tool reads both, validates that agreement, and emits
the complete stateful DCS packet arrays. It never talks to a panel.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

import fdt

DEFAULT_ABL = Path("out/menu-hardware-20261211-175320/android-abl.dtb")
DEFAULT_DTBO = Path("D:/FastBOOT/NX769J/Official/9008/dtbo.img")
DTBO_ENTRY_OFFSET = 0x310C8A
DTBO_ENTRY_SIZE = 549771
RATES = (60, 90, 120)
EXPECTED_COMMANDS = (318, 316, 355)


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def dtbo_payload(path: Path) -> bytes:
    raw = path.read_bytes()
    require(len(raw) >= 32, "short dtbo table")
    magic, total, header, entry_size, count, entries_off, _page, version = struct.unpack_from(">8I", raw)
    require(magic == 0xD7B7AB1E and total <= len(raw) and version == 0, "invalid dtbo table")
    require(entry_size >= 32 and entries_off + entry_size * count <= len(raw), "invalid dtbo entries")
    matches = []
    for index in range(count):
        at = entries_off + index * entry_size
        size, offset, dt_id, rev = struct.unpack_from(">4I", raw, at)
        if offset == DTBO_ENTRY_OFFSET and size == DTBO_ENTRY_SIZE:
            matches.append((index, dt_id, rev))
        require(offset + size <= len(raw), f"dtbo entry {index} exceeds file")
    require(len(matches) == 1, f"expected one pinned dtbo entry, found {matches}")
    payload = raw[DTBO_ENTRY_OFFSET:DTBO_ENTRY_OFFSET + DTBO_ENTRY_SIZE]
    require(hashlib.sha256(payload).hexdigest() ==
            "6e9e1f04fae4c28a6c3993fd96052a5ab06a5ba709f9ef5930ff5d24c9b2bc7c",
            "unexpected Magic9 dtbo payload")
    return payload


def packets(value: bytes) -> list[dict[str, int | str]]:
    rows = []
    offset = 0
    page = None
    while offset < len(value):
        require(offset + 7 <= len(value), "short DCS header")
        packet_type, _reserved, vc, flags, wait, length = struct.unpack_from(">5BH", value, offset)
        require(length and vc == 0 and offset + 7 + length <= len(value), "invalid DCS packet")
        payload = value[offset + 7:offset + 7 + length]
        if payload[0] == 0xFE:
            require(length == 2, "page select must carry one page byte")
            page = payload[1]
        rows.append({
            "type": packet_type,
            "flags": flags,
            "wait_ms": wait,
            "page": page,
            "payload": payload.hex(),
        })
        offset += 7 + length
    return rows


def load_modes(abl_path: Path, dtbo_path: Path) -> list[dict]:
    abl = abl_path.read_bytes()
    overlay = dtbo_payload(dtbo_path)
    a = dict(fdt.walk(abl))
    o = dict(fdt.walk(overlay))
    panel, = [name for name in a if name.endswith("magic9_dsc_cmd")]
    overlay_panel = "/fragment@31/__overlay__" + panel[4:]
    modes = []
    for index, hz in enumerate(RATES):
        node = f"/qcom,mdss-dsi-display-timings/timing@{index}"
        left = a[panel + node]
        right = o[overlay_panel + node]
        require(left == right and len(left) == 64, f"timing@{index} differs between ABL and dtbo")
        states = [value for key, value in left.items() if key.endswith("-state")]
        require(states == [b"dsi_lp_mode\0"] * 19, f"timing@{index} state mismatch")
        sets = {key: packets(value) for key, value in left.items()
                if key.endswith(("-command", "-commands"))}
        count = sum(map(len, sets.values()))
        require(len(sets) == 19 and count == EXPECTED_COMMANDS[index],
                f"timing@{index} command count {count}")
        rate = int.from_bytes(left["qcom,mdss-dsi-panel-framerate"], "big")
        require(rate == hz or rate >> 16 == hz, f"timing@{index} is not {hz} Hz")
        modes.append({
            "index": index,
            "hz": hz,
            "transfer_time_us": int.from_bytes(left["qcom,mdss-mdp-transfer-time-us"], "big"),
            "phy_timings": left["qcom,mdss-dsi-panel-phy-timings"].hex(),
            "on": sets["qcom,mdss-dsi-on-command"],
            "switch": sets["qcom,mdss-dsi-timing-switch-command"],
        })
    return modes


def c_header(modes: list[dict]) -> str:
    chunks = [
        "// SPDX-License-Identifier: BSD-2-Clause-Patent",
        "// Generated from the authenticated NX769J Magic9 ABL/dtbo timing-switch commands.",
        "#pragma once",
        "#include <stdint.h>",
        "struct Nx769jDsiPacket { uint8_t type, flags, waitMs, length; uint8_t payload[14]; };",
        "typedef struct Nx769jDsiPacket NX769J_DSI_PACKET;",
    ]
    for mode in modes:
        chunks.append(c_array(f"kNx769jSwitch{mode['hz']}", mode["switch"]))
    return "\n".join(chunks) + "\n"


def c_array(name: str, rows: list[dict]) -> str:
    out = [f"static const NX769J_DSI_PACKET {name}[{len(rows)}] = {{"]
    for row in rows:
        payload = bytes.fromhex(str(row["payload"]))
        values = ", ".join(f"0x{value:02x}" for value in payload)
        out.append(
            f"  {{0x{int(row['type']):02x},0x{int(row['flags']):02x},"
            f"{int(row['wait_ms'])},{len(payload)},{{{values}}}}},"
        )
    out.append("};")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--abl", type=Path, default=DEFAULT_ABL)
    parser.add_argument("--dtbo", type=Path, default=DEFAULT_DTBO)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--header", type=Path)
    args = parser.parse_args()
    modes = load_modes(args.abl, args.dtbo)
    if args.header:
        args.header.write_text(c_header(modes), encoding="utf-8")
        print(f"{args.header}: {len(modes)} timing-switch arrays")
        return
    if args.json:
        print(json.dumps(modes, indent=2))
        return
    for mode in modes:
        print(f"timing@{mode['index']} {mode['hz']} Hz: on={len(mode['on'])} "
              f"switch={len(mode['switch'])} transfer={mode['transfer_time_us']}us")
        print(c_array(f"kNx769jSwitch{mode['hz']}", mode["switch"]))


if __name__ == "__main__":
    main()
