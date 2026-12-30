#!/usr/bin/env python3
"""Add the NX769J scratch-Data ADT marker to an existing packed boot image."""
from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADT = runpy.run_path(str(ROOT / "scripts/nx769j_data_adt.py"))
add_marker = ADT["add_scratch_data_marker"]
check_marker = ADT["check_scratch_data_marker"]
FAT_OFFSET = 0x2B21000
LARGE_SIZE = 128 << 20
PARTITION_SIZE = 100663296
SALT = "5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110"
MEMBER = "/EFI/UniXNU/Payloads/kernel.macho.adt"


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def padded(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4096)


def verify_dual_entry(dual_entry: bytes) -> None:
    """Require a split-carrier entry shim that parses the vendor XNUP prefix.

    An older non-dual-boot entry (such as R93b's 7957-byte entry) leaves
    nx_boot_info.xnup zeroed and causes ResidentLoader.c to fail in UEFI at
    stage 02 (EFI_COMPROMISED_DATA) before CPU1 CDC or CPU2 XNU starts.
    """
    require(bool(dual_entry) and len(dual_entry) <= 0xf000,
            "Invalid dual-boot entry size")
    require(b"linux,initrd-start\0" in dual_entry,
            "Dual-boot entry misses linux,initrd-start handling")
    words = struct.unpack_from(f"<{len(dual_entry) // 4}I", dual_entry, 0)

    def has_u32(value: int) -> bool:
        lo = value & 0xffff
        hi = (value >> 16) & 0xffff
        movz = any((w & 0xffe00000) == 0x52800000 and ((w >> 5) & 0xffff) == lo for w in words)
        movk = any((w & 0xffe00000) == 0x72a00000 and ((w >> 5) & 0xffff) == hi for w in words)
        return (movz and movk) or struct.pack("<I", value) in dual_entry

    has_xnup_store = any(
        ((w & 0xffc00000) == 0xf9000000 and ((w >> 10) & 0xfff) == 20) or
        ((w & 0xffc00000) == 0xa9000000 and ((w >> 15) & 0x7f) == 20)
        for w in words
    )
    require(has_u32(0x50554e58) and has_u32(0x315df825) and has_xnup_store,
            "Dual-boot entry lacks vendor XNUP prefix support (nx_boot_info.xnup)")


def unpack_boot(image: bytes, *, fat_bytes=LARGE_SIZE) -> tuple[bytes, bytes, bytes]:
    require(len(image) == PARTITION_SIZE and image[:8] == b"ANDROID!", "Expected a 96 MiB Android v4 boot image")
    compressed_size = struct.unpack_from("<I", image, 8)[0]
    require(4096 + compressed_size <= len(image), "Compressed bundle exceeds image")
    compressed = image[4096:4096 + compressed_size]
    stream = zlib.decompressobj(31)
    bundle = stream.decompress(compressed)
    require(fat_bytes in (64 << 20, LARGE_SIZE) and stream.eof and stream.unused_data and
            len(bundle) == FAT_OFFSET + fat_bytes,
            "Unexpected packed bundle layout")
    return image[:4096], bundle, stream.unused_data


def patch_embedded_fat(bundle: bytes, work: Path) -> tuple[bytes, str]:
    source = work / "source.fat"
    changed = work / "changed.fat"
    source.write_bytes(bundle[FAT_OFFSET:])
    from pyfatfs.PyFatFS import PyFatFS
    with PyFatFS(str(source), read_only=True) as volume:
        original = volume.readbytes(MEMBER)
    patched_adt = add_marker(original)
    source_bytes = source.read_bytes()
    changed.write_bytes(source_bytes)
    with PyFatFS(str(changed)) as volume:
        volume.remove(MEMBER)
        volume.writebytes(MEMBER, patched_adt)
    adt_digest = hashlib.sha256(patched_adt).hexdigest()
    fat = changed.read_bytes()
    require(len(fat) == LARGE_SIZE, "Patched FAT changed size")
    from pyfatfs.PyFatFS import PyFatFS
    with PyFatFS(str(changed), read_only=True) as volume:
        check_marker(volume.readbytes(MEMBER))
    return bundle[:FAT_OFFSET] + fat, adt_digest


def build(source: Path, output: Path, avbtool: Path, report_path: Path | None) -> dict:
    def patch_adt(bundle, work):
        patched, digest = patch_embedded_fat(bundle, work)
        return patched, {"adt_member": MEMBER, "adt_sha256": digest,
                         "property": "/filesystems/DoNotUseSEP=1"}

    return repack(source, output, avbtool, report_path, patch_adt)


def repack(source: Path, output: Path, avbtool: Path, report_path: Path | None, edit,
           *, firmware=None, menu_only=False, dual_entry=None) -> dict:
    """Rebuild the Android envelope after a verified edit of the embedded FAT."""
    require(source.is_file() and avbtool.is_file(), "Missing source image or avbtool")
    require(not output.exists(), "Output must be a new file")
    require(report_path is None or (not report_path.exists() and report_path.resolve() != output.resolve()),
            "Report must be a new, separate file")
    image = source.read_bytes()
    header, bundle, tail = unpack_boot(image)
    before_bundle = sha256(bundle)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp_name:
        work = Path(tmp_name)
        patched, details = edit(bundle, work)
        size = (64 << 20) if menu_only else LARGE_SIZE
        require(len(patched) == FAT_OFFSET + size and patched[:FAT_OFFSET] == bundle[:FAT_OFFSET],
                "Entry, firmware or FAT size changed")
        if menu_only:
            require(firmware is not None and dual_entry and len(dual_entry)<=0xf000 and
                    struct.unpack_from('<Q',bundle,16)[0] == len(bundle),
                    "Expected large normal boot carrier and a matching split driver")
            verify_dual_entry(dual_entry)
            patched = patched[:16] + struct.pack('<Q',len(patched)) + patched[24:]
            patched = patched[:0x2801000] + dual_entry.ljust(0xf000,b'\0') + patched[0x2810000:]
            details["dual_entry_sha256"] = sha256(dual_entry)
        if firmware is not None:
            start = 0x2820000 + 192
            require(len(firmware) == 3 << 20, "Unexpected NX769J FD size")
            patched = patched[:start] + firmware + patched[start + len(firmware):]
            details["fd_sha256"] = sha256(firmware)
        compressed = zlib.compress(patched, 9, wbits=31) + tail
        preimage = bytearray(header + padded(compressed))
        struct.pack_into("<I", preimage, 8, len(compressed))
        staged = work / "boot.img"
        staged.write_bytes(preimage)
        command = [
            sys.executable, str(avbtool), "add_hash_footer",
            "--image", str(staged), "--partition_name", "boot",
            "--partition_size", str(PARTITION_SIZE), "--algorithm", "NONE",
            "--salt", SALT,
            "--prop", "com.android.build.boot.os_version:14",
            "--prop", "com.android.build.boot.security_patch:2025-03-01",
            "--prop", "com.android.build.boot.fingerprint:nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys",
        ]
        subprocess.run(command, check=True)
        subprocess.run([sys.executable, str(avbtool), "verify_image", "--image", str(staged)], check=True)
        result = staged.read_bytes()
    require(len(result) == PARTITION_SIZE, "Repacked image size changed")
    out_header, out_bundle, out_tail = unpack_boot(result, fat_bytes=size)
    require(out_header[:8] == header[:8] and out_header[12:] == header[12:] and out_tail == tail, "Header or transport DTB changed")
    require(out_bundle == patched, "Repacked bundle differs from the verified edit")
    output.write_bytes(result)
    report = {
        "source": str(source.resolve()),
        "source_sha256": sha256(image),
        "output": str(output.resolve()),
        "output_sha256": sha256(result),
        "bundle_sha256_before": before_bundle,
        "bundle_sha256_after": sha256(out_bundle),
        **details,
    }
    if report_path:
        require(not report_path.exists(), "Report must be a new file")
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--avbtool", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output, args.avbtool, args.report), indent=2))


if __name__ == "__main__":
    main()
