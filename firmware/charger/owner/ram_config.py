#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Append the pinned NX769J uefipil.cfg FREEFORM to an offline R27 FD."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
LOADER = "041c3839e666faae81113a41f222fee369abeb29309c2354e9928c435e3106ef"
DONOR = "a8bcec9440d9984611bb7dd9e91d74ad0a59c6bb18a8c744deb2bc14e970aecc"
STOCK = "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804"
OFFICIAL = "a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53"
COMPRESSOR = "120f4721fbe14cf9d00c90e71db3e63581331f5741edad7fa7152fbfb2c893dc"
SEC_PREFIX = "c150e2b0fd7889a88741418f31a4122b95efe20e926fb8740561cec9342eaff9"
APRIORI = "fc510ee7-ffdc-11d4-bd41-0080c73c8881"
ORDER = "70056bef19798cb8f319e602bcc6ebb5d94aac321a3f9ece6d186a7492cf5cb5"
GUID = "21e9bdd9-6c3f-4f10-84a5-bbec322741f1"
CONFIG = "9454e8221b8d45a3bc9de8985bb2e94a7c6b1fb6d65ff341d9ba0444b5ff9780"
UI = "uefipil.cfg\0".encode("utf-16le")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def config_file(bt, donor, stock):
    """Compare whole FFS records, including headers, UI and RAW sections."""
    at = {OFFICIAL: 0x18D540, STOCK: 0x18D5B0}.get(sha(stock))
    require(sha(donor) == DONOR and at is not None, "Unexpected donor or NX769J UEFI")
    expanded = gzip.decompress(stock[at + 48:at + bt.size24(stock, at + 20)])

    def extract(volume):
        record, = (f for _, guid, f in bt.fv_files(volume, 8)[2] if guid == GUID)
        require(record[18] == 2 and sha(record) == CONFIG, "Unexpected FREEFORM record")
        (_, first, name), (_, second, _) = bt.sections(record, 24, len(record))
        require((first, second) == (0x15, 0x19) and name[4:] == UI, "Expected UI and RAW")
        return record

    item = extract(bt.compressed_volume(donor)[4])
    require(item == extract(expanded), "Donor differs from stock config")
    return item


def _append(bt, expanded, item):
    header, size, files = bt.fv_files(expanded, 8)
    require(not any(g == GUID or UI in f for _, g, f in files), "Duplicate PIL config")
    order, = (f for _, g, f in files if g == APRIORI)
    require(sha(order[28:]) == ORDER, "Unexpected APRIORI")
    blocks, block, end = struct.unpack_from("<IIQ", expanded, 64)
    require(block == 4096 and size == blocks * block == len(expanded) - 8 and not end,
            "Unsupported block map")
    pos = bt.align(files[-1][0] + len(files[-1][2]), 8)
    rebuilt = bytearray(expanded[:pos]) + item
    length = max(size, bt.align(len(rebuilt) - 8, block))
    require(length <= 0x410000, "Expanded FV exceeds the R27 limit")
    rebuilt.extend(b"\xff" * (length + 8 - len(rebuilt)))
    bt.put24(rebuilt, 4, length + 4)
    struct.pack_into("<Q", rebuilt, 40, length)
    struct.pack_into("<I", rebuilt, 64, length // block)
    struct.pack_into("<H", rebuilt, 58, 0)
    checksum = -sum(struct.unpack_from(f"<{header // 2}H", rebuilt, 8)) & 65535
    struct.pack_into("<H", rebuilt, 58, checksum)
    require(bt.fv_files(rebuilt, 8)[2] == files + [(pos, GUID, item)], "FFS layout changed")
    return bytes(rebuilt)


def _wrap(bt, base, packed):
    at, outer, offset, section, _ = bt.compressed_volume(base)
    require(at == 0x11000 and sha(base[:at]) == SEC_PREFIX and len(base) == 0x300000,
            "Unexpected SEC or FD size")
    require(offset == 24 and len(outer) == 24 + len(section) and bt.fv_files(base)[2][-1][0] == at,
            "Unexpected outer FV")
    updated = bytearray(outer[:48]) + packed
    bt.put24(updated, 24, len(updated) - 24)
    bt.put24(updated, 20, len(updated))
    bt.file_checksum(updated)
    free = len(base) - at - len(updated)
    require(free >= 0, "Compressed FD overflow")
    return base[:at] + updated + b"\xff" * free


def verify_config(bt, base, candidate, donor, stock):
    """Verify one inert addition and the complete original SEC, APRIORI and file list."""
    expected = _append(bt, bt.compressed_volume(base)[4], config_file(bt, donor, stock))
    at, outer, _, section, actual = bt.compressed_volume(candidate)
    require(actual == expected, "Unexpected expanded contents")
    require(int.from_bytes(section[29:37], "little") == len(actual), "Wrong LZMA output size")
    require(candidate == _wrap(bt, base, section[24:]), "Outer firmware changed")
    return dict(base_sha256=sha(base), fd_sha256=sha(candidate), config_ffs_sha256=CONFIG,
                preserved_ffs=len(bt.fv_files(actual, 8)[2]) - 1, apriori_entries=13,
                sec_prefix_sha256=SEC_PREFIX, expanded_bytes=len(actual) - 8,
                outer_free_bytes=len(candidate) - at - len(outer))


def include_config(bt, base, donor, stock, compress):
    """For a builder with an already authenticated base and a Mu compressor callback."""
    expanded = _append(bt, bt.compressed_volume(base)[4], config_file(bt, donor, stock))
    fd = _wrap(bt, base, compress(expanded))
    return fd, verify_config(bt, base, fd, donor, stock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, default=ROOT / "out/ios27/core")
    parser.add_argument("--stock", required=True, type=Path, help="NX769J Official 9008 or HyperOS4 uefi.img")
    parser.add_argument("--compressor", type=Path, help="Mu LzmaCompress for creation")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="New offline FD, never overwritten")
    mode.add_argument("--verify", type=Path, help="Recheck an existing offline FD")
    args = parser.parse_args()
    sys.path.insert(0, str(args.core / "scripts"))
    from unixnu import boot_template as bt

    base = (ROOT / "out/r27/loader1/normal.fd").read_bytes()
    require(sha(base) == LOADER, "Expected pinned R27 loader1 FD")
    donor = (ROOT / "out/vectors-59dac3a/SILICIUM_UEFI.fd").read_bytes()
    stock = args.stock.read_bytes()
    if args.verify:
        report = verify_config(bt, base, args.verify.read_bytes(), donor, stock)
    else:
        require(args.compressor and sha(args.compressor.read_bytes()) == COMPRESSOR,
                "Expected pinned Mu LzmaCompress")

        def compress(data):
            with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
                source = Path(folder) / "fv.bin"
                packed = Path(folder) / "fv.lzma"
                source.write_bytes(data)
                subprocess.run([args.compressor.resolve(), "-e", "-o", packed, source],
                               check=True, timeout=120)
                return packed.read_bytes()

        fd, report = include_config(bt, base, donor, stock, compress)
        with args.output.open("xb") as out:
            out.write(fd)
        require(args.output.read_bytes() == fd, "Output readback mismatch")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
