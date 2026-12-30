#!/usr/bin/env python3
"""Patch the NX769J charger watchdog exit policy in a staged vendor config."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import os
import tempfile

STOCK_BYTES = 8751
STOCK_SHA256 = "bc00cb2fed6657babd08a0c4b480516c1a6bd3a13c1a0d97ef996e38d8cb2fe2"
POLICY_OFFSET = 5188
STOCK_POLICY = b"2"
KERNEL_OWNED_POLICY = b"1"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def patch_image(data: bytes, *, require_stock_identity: bool = True) -> bytes:
    if len(data) != STOCK_BYTES:
        raise ValueError(f"QcomChargerCfg.cfg is {len(data)} bytes, expected {STOCK_BYTES}")
    if require_stock_identity and digest(data) != STOCK_SHA256:
        raise ValueError("QcomChargerCfg.cfg does not match the pinned stock identity")
    if data[POLICY_OFFSET:POLICY_OFFSET + 1] != STOCK_POLICY:
        raise ValueError("unexpected EnableChargerWdog value at byte 5188")
    patched = bytearray(data)
    patched[POLICY_OFFSET:POLICY_OFFSET + 1] = KERNEL_OWNED_POLICY
    if patched[POLICY_OFFSET:POLICY_OFFSET + 1] != KERNEL_OWNED_POLICY:
        raise ValueError("charger watchdog patch readback failed")
    return bytes(patched)


def write_atomic(path: Path, data: bytes, *, overwrite: bool) -> None:
    path = path.resolve()
    if path.exists() and not overwrite:
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path,
                        help="stock QcomChargerCfg.cfg from the vendor Binaries tree")
    parser.add_argument("--output", required=True, type=Path,
                        help="staged QcomChargerCfg.cfg consumed by the firmware build")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    source = args.input.read_bytes()
    patched = patch_image(source)
    write_atomic(args.output, patched, overwrite=args.overwrite or args.input.resolve() == args.output.resolve())
    report = {
        "input": str(args.input.resolve()),
        "output": str(args.output.resolve()),
        "input_sha256": digest(source),
        "output_sha256": digest(patched),
        "bytes": len(patched),
        "offset": POLICY_OFFSET,
        "from": STOCK_POLICY.decode("ascii"),
        "to": KERNEL_OWNED_POLICY.decode("ascii"),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
