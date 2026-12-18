#!/usr/bin/env python3
"""Build an isolated NX769J PIL inventory for inspection only. Never package or launch it."""

import argparse
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import uuid
import zlib

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "package/battery/adsp/tests"
sys.path[:0] = [str(TESTS), str(ROOT / "out/ios27/core/scripts")]
import prepare_pil as plan
from prepare_pil import ADDITIONS, pinned, require, sha, pil

PROFILE = "ios-27.0.1-24A446"
PARTITION = "7da597a65fdaf60422dff2a68c5a072ee4039884eb2bbff53ab74d8efcfcf2f3"
OUT = ROOT / "out/r25-pil-v2"


def dependencies(rows, names):
    """Decode the stock subset. GUID literals indicate references, not installations."""
    expressions = {}
    consumers = {}
    for name in names:
        data = rows[name]["depex"]
        if not data:
            expressions[name] = "no expression"
            continue
        stack = []
        i = 0
        while i < len(data):
            op = data[i]
            i += 1
            if op == 2:
                require(i + 16 <= len(data), "Truncated PUSH")
                guid = uuid.UUID(bytes_le=data[i : i + 16])
                consumers.setdefault(guid, set()).add(name)
                stack.append(str(guid))
                i += 16
            elif op == 3 and len(stack) >= 2:
                right = stack.pop()
                stack[-1] += " AND " + right
            elif op == 6:
                stack.append("TRUE")
            elif op == 8 and len(stack) == 1 and i == len(data):
                expressions[name] = stack.pop()
                break
            else:
                raise ValueError(f"Unexpected DEPEX in {name}")
        require(name in expressions, f"Missing END in {name}")
    references = {}
    missing = []
    for guid, users in consumers.items():
        matches = sorted(
            n
            for n, row in rows.items()
            if n not in users and row["type"] in (5, 7) and guid.bytes_le in row["payload"]
        )
        references[str(guid)] = dict(consumers=sorted(users), other_payload_references=matches)
        if not matches:
            missing.append(str(guid))
    return dict(
        expressions=expressions,
        protocols=references,
        missing_references=missing,
        installation_verified=False,
    )


def assemble(base, donor, pe, directory):
    from unixnu import boot_template as bt

    old = plan.inventory(donor, ADDITIONS)[0]
    at, outer, offset, section, expanded = bt.compressed_volume(base)
    require(
        offset == 24 and len(outer) == 24 + len(section) and bt.fv_files(base)[2][-1][0] == at,
        "Unexpected nested FV",
    )
    header, length, files = bt.fv_files(expanded, 8)
    by_guid = {
        uuid.UUID(g).bytes_le.hex(): f for _, g, f in bt.fv_files(bt.compressed_volume(donor)[4], 8)[2]
    }
    # Keep R24 APRIORI and original files intact. New drivers retain native DEPEX.
    # This is an offline inventory, not a statement about dispatch or protocol publication.
    end = files[-1][0] + len(files[-1][2])
    data = bytearray(expanded[:end])
    require(
        pe[:2] == b"MZ"
        and struct.unpack_from("<H", pe, struct.unpack_from("<I", pe, 60)[0] + 4)[0] == 0xAA64,
        "Expected AARCH64",
    )
    require(
        "modem_a".encode("utf-16le") in pe and "modem_b".encode("utf-16le") not in pe,
        "Wrong slot filter",
    )
    for name in ADDITIONS:
        src = by_guid[old[name]["guid"]]
        if name == "PartitionDxe":
            parts = list(bt.sections(src, 24, len(src)))
            require([t for _, t, _ in parts] == [0x10, 0x15], "Unexpected PartitionDxe layout")
            src = bytearray(src[:24] + b"\0\0\0\x10" + pe + parts[1][2])
            bt.put24(src, 24, len(pe) + 4)
            bt.put24(src, 20, len(src))
            bt.file_checksum(src)
        data.extend(b"\xff" * (-len(data) % 8))
        data.extend(src)
    blocks, block, zero = struct.unpack_from("<IIQ", expanded, 64)
    require(block == 4096 and blocks * block == length and not zero, "Unexpected FV block map")
    size = bt.align(len(data) - 8, block)
    data.extend(b"\xff" * (8 + size - len(data)))
    struct.pack_into("<Q", data, 40, size)
    struct.pack_into("<I", data, 64, size // block)
    bt.put24(data, 4, size + 4)
    struct.pack_into("<H", data, 58, 0)
    struct.pack_into("<H", data, 58, -sum(struct.unpack_from(f"<{header // 2}H", data, 8)) & 65535)
    built = bt.fv_files(data, 8)[2]
    require(
        built[: len(files)] == files and len(built) == len(files) + len(ADDITIONS), "R24 module changed"
    )
    require(len({g for _, g, _ in built}) == len(built), "Duplicate FFS GUID")
    (directory / "expanded.bin").write_bytes(data)
    tool = (
        Path("out/r24-uefi/wsl-path.txt").read_text().strip()
        + "/Mu_Basecore/BaseTools/Source/C/bin/LzmaCompress"
    )
    require(
        subprocess.check_output(["wsl", "-e", "sha256sum", tool]).split()[0]
        == b"120f4721fbe14cf9d00c90e71db3e63581331f5741edad7fa7152fbfb2c893dc",
        "Wrong compressor",
    )
    subprocess.run(
        ["wsl", "-e", tool, "-e", "-o", "lzma.bin", "expanded.bin"], cwd=directory, check=True
    )
    item = bytearray(outer[:48]) + (directory / "lzma.bin").read_bytes()
    bt.put24(item, 24, len(item) - 24)
    bt.put24(item, 20, len(item))
    bt.file_checksum(item)
    space = len(base) - at - len(item)
    require(space > 0, "FD overflow")
    fd = base[:at] + item + b"\xff" * space
    require(len(fd) == 0x300000 and bt.compressed_volume(fd)[4] == data, "Invalid FD round trip")
    return fd, space, size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("--android", type=Path, default=ROOT / "out/r25/android-charge")
    parser.add_argument("--reuse-partition", action="store_true", help="verify the pinned local build")
    args = parser.parse_args()
    require(
        Path.cwd() == ROOT and OUT.resolve() == OUT,
        "Run in the board checkout with a local output directory",
    )
    base = pinned(ROOT / "out/r24-uefi/normal.fd", plan.R24)
    boot = pinned(
        ROOT / "out/r24/boot.img", "8a898a90c4a7cd8d02d5bdf7814acc2fe257e1bba564e93bca0cf94b0dfb3bcd"
    )
    status = json.loads((ROOT / "out/r24/status.json").read_text())
    require(
        status["profiles"]["os"].endswith("/" + PROFILE)
        and zlib.decompress(boot[4096:], 31)[0x28200C0:0x2B200C0] == base,
        "Wrong R24 profile or boot FD",
    )
    donor = pinned(
        ROOT / "out/vectors-59dac3a/SILICIUM_UEFI.fd",
        "a8bcec9440d9984611bb7dd9e91d74ad0a59c6bb18a8c744deb2bc14e970aecc",
    )
    stock, order = plan.inventory(
        pinned(args.stock / "uefi.img", plan.STOCK), set(ADDITIONS).union(pil.FILESYSTEM)
    )
    pil.check_pil(stock)
    xbl = pil.STOCK[plan.STOCK][1]
    pil.check_proxy(pinned(args.stock / "xbl_config.img", xbl))
    package = plan.package(args.stock)
    android = plan.android_capture(args.android, args.stock, package)
    if not args.reuse_partition:
        OUT.mkdir()
        subprocess.run(
            ["wsl", "-e", "bash", "package/battery/adsp/tests/build_pil_partition.sh", "out/r25-pil-v2"],
            check=True,
        )
    pe = pinned(OUT / "PartitionDxe.efi", PARTITION)
    for filename in ("expanded.bin", "lzma.bin", "offline-only.fd", "inventory.json"):
        require(
            not (OUT / filename).is_symlink() and not (OUT / filename).exists(),
            f"Refusing to overwrite {filename}",
        )
    fd, free, size = assemble(base, donor, pe, OUT)
    comparison = plan.audit(base, fd, stock, partition_sha256=PARTITION)
    final = plan.inventory(fd)[0]
    power = runpy.run_path(str(ROOT / "scripts/build-power-on-image.py"))
    power["check_recovery_protocols"](
        final["UniXNU"]["payload"], final["Nx769jPowerOnFatDxe"]["payload"]
    )
    power["check_high_ram_descriptors"](fd)
    report = dict(
        scope="Offline inspection only. No dispatch, live slot or PAS evidence.",
        profile=PROFILE,
        boot_sha256=sha(boot),
        donor_sha256=sha(donor),
        uefi_sha256=plan.STOCK,
        xbl_sha256=xbl,
        firmware=package,
        android=android,
        stock_apriori=order,
        comparison=comparison,
        free_bytes=free,
        expanded_fv_bytes=size,
        dependencies=dependencies(final, ADDITIONS),
        additions={n: sha(final[n]["payload"]) for n in ADDITIONS},
    )
    (OUT / "inventory.json").write_text(json.dumps(report, indent=2) + "\n")
    (OUT / "offline-only.fd").write_bytes(fd)
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
