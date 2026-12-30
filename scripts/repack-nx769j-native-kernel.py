#!/usr/bin/env python3
"""Replace only the resident kernel member in a verified 24A446 boot image."""
from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import struct
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOT = runpy.run_path(str(ROOT / "scripts/repack-nx769j-boot-adt.py"))
from pyfatfs.PyFatFS import PyFatFS

MEMBER = "/EFI/UniXNU/Payloads/kernel.macho"
PARTITION_SIZE = 100663296


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def edit_factory(kernel: bytes, *, sparse: bool):
    if sparse:
        pack = runpy.run_path(str(ROOT / "scripts/nx769j_wifi_payload.py"))["pack"]
        payload = pack(kernel)
        expand = runpy.run_path(str(ROOT / "scripts/nx769j_wifi_payload.py"))["expand"]
        if bytes(expand(payload)) != kernel:
            raise ValueError("sparse kernel readback mismatch")
    else:
        payload = kernel
    def edit(bundle: bytes, work: Path):
        fat = work / "source.fat"
        fat.write_bytes(bundle[BOOT["FAT_OFFSET"]:])
        with PyFatFS(str(fat), read_only=True) as volume:
            before = volume.readbytes(MEMBER)
        if len(payload) > len(bundle) - BOOT["FAT_OFFSET"]:
            raise ValueError("native kernel exceeds the 128 MiB payload volume")
        with PyFatFS(str(fat)) as volume:
            volume.remove(MEMBER)
            volume.writebytes(MEMBER, payload)
        with PyFatFS(str(fat), read_only=True) as volume:
            after = volume.readbytes(MEMBER)
        if after != payload:
            raise ValueError("FAT kernel readback mismatch")
        return bundle[:BOOT["FAT_OFFSET"]] + fat.read_bytes(), {
            "member": MEMBER,
            "old_member_sha256": hashlib.sha256(before).hexdigest(),
            "old_member_bytes": len(before),
            "kernel_sha256": hashlib.sha256(kernel).hexdigest(),
            "kernel_bytes": len(kernel),
            "payload_bytes": len(payload),
            "sparse": sparse,
        }
    return edit


def main(args: argparse.Namespace) -> None:
    source = args.source.resolve()
    kernel = args.kernel.resolve().read_bytes()
    if len(kernel) < 32 or struct.unpack_from("<I", kernel)[0] != 0xfeedfacf:
        raise ValueError("kernel is not an arm64e Mach-O")
    if b"24A446" not in kernel:
        raise ValueError("kernel is not pinned to iOS 27.0.1 / 24A446")
    if args.output.exists():
        raise ValueError("output must be new")
    report = args.report.resolve() if args.report else None
    if report and report.exists():
        raise ValueError("report must be new")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        result = BOOT["repack"](source, args.output.resolve(), args.avbtool.resolve(), None,
                                 edit_factory(kernel, sparse=args.sparse))
    result.update({
        "variant": "r123-native-kernel",
        "source_sha256": sha(source),
        "output_sha256": sha(args.output),
        "output_bytes": args.output.stat().st_size,
        "kernel_source": str(args.kernel.resolve()),
    })
    if report:
        report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--avbtool", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--sparse", action="store_true",
                        help="store the DarwinBoot DBRDISK1 sparse representation")
    main(parser.parse_args())
