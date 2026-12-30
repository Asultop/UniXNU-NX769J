#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile ARM64 and replay the RAM provider loading path under WSL."""
import hashlib
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_providers as packer

ROOT = packer.ROOT
STOCK = Path("/mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img")
APRIORI = UUID("fc510ee7-ffdc-11d4-bd41-0080c73c8881").bytes_le.hex()
DT = UUID("0389b776-625f-11eb-83be-c741a913de34")
# Position in both APRIORI lists, Install* service load RVA, GUID address
# passed to that service, and the expected protocol. PILProxy's ADSP
# GUID is a stack argument at the call at 0x1bb0. Rsc uses single install.
OUTPUTS = [
    (9, 0x1428, 0x8058, "f4e5c7d0-d239-47cb-aacd-7f66ef763238"),
    (10, 0x1578, 0x29068, "ae37b942-457f-4c91-a196-d9669fd347a3"),
    (11, 0x14ec, 0x6058, "9e61de7c-9927-4f28-9f3d-320705d81801"),
    (12, 0x1b4c, 0xa068, "b0760469-970c-487a-a4b5-28db7b45cef1"),
    (13, 0x14d8, 0x6058, "157a5c45-21b2-43c5-ba7c-822fee5fe599"),
    (15, 0x152c, 0x11098, "93a824b1-f77c-4880-ad95-e7bc634f9051"),
    (19, 0x142c, 0x6058, "1c34f691-d33d-4e14-b8f8-32c6c029e95b"),
    (20, 0x141c, 0x6058, "3c50e0f7-7d40-4a86-9067-11a2372bfc3d"),
    (21, 0x141c, 0x11058, "79d6c870-725e-489e-a0a1-27e7a5d0cb35"),
    (22, 0x16b8, 0xe078, "e1d0b573-f29f-495d-9352-ca0dd42a0a74"),
    (23, 0x158c, 0x9068, "5b844124-1f5a-4e10-9992-daf11cbef386"),
    (24, 0x1b98, 0x20068, "241afae6-885f-4f6c-a7ea-c28eab79c3e5"),
    (25, 0x1470, 0xb068, "5824f9de-17d2-4b1f-a5fe-5eb77fa53093"),
    (26, 0x14d8, 0x7068, "9c1eb71f-dd6c-4ed5-9f6a-5cc0ca789f16"),
    (27, 0x1534, 0xb098, "77ed108d-8524-4b8b-9d2e-34987aecb9c1"),
    (46, 0x1b40, 0x8088, "36fe27e1-33e9-45ad-98da-c88438ca8816"),
    (47, 0x1704, 0x180d8, "1f4f1da3-4d8d-4894-ba2a-13d3207f9739"),
    (86, 0x1524, 0x7068, "3806cdf0-c281-4345-9b1e-49dfb3126923"),
]


def check_install(pe, n, call, offset):
    """Check the audited ARM64 GUID operand and service call against each PE."""
    def word(pc):
        return struct.unpack_from("<I", pe, pc)[0]

    # Each of these sites uses ADRP and ADD with a positive page delta.
    # Rsc passes its address through x19. PILProxy passes ADSP on stack.
    reg = {46: 9, 86: 19}.get(n, 1)
    start = 0x1b88 if n == 46 else call - 40
    page = (offset >> 12) - (start >> 12)
    adrp = 0x90000000 | (page & 3) << 29 | (page >> 2) << 5 | reg
    add = 0x91000000 | (offset & 4095) << 10 | reg << 5 | reg
    assert any(word(pc) == adrp and add in (word(pc+8), word(pc+12))
               for pc in range(start, start + 40, 4))
    if n == 46:
        assert word(0x1b98) == 0xa90127ea  # stp x10, x9, [sp, #16]
    if n == 86:
        assert word(0x151c) == 0xaa1303e1  # mov x1, x19
    if n in (19, 20, 21, 22):
        assert word(call) == 0xf940a504 and word(call + (12 if n == 22 else 8)) == 0xd61f0080
    else:
        assert word(call) == (0xf9404108 if n == 86 else 0xf940a508)
        assert word(0x1bb0 if n == 46 else call + 4) == 0xd63f0100


def fixture():
    stock = STOCK.read_bytes()
    rows = packer.extract(stock)
    raw = packer.assemble(rows)
    packed = packer.pack(raw)
    ffs = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))
    lists = [r["payload"] for r in ffs["flatten"](ffs["collect"](stock)) if r["guid"] == APRIORI]
    assert len(lists) == 2 and lists[0] == lists[1]
    assert hashlib.sha256(lists[0]).hexdigest() == "6f9c3f992f0045dea3ba608df8956016a16b3721c54650be405aab94933e85f7"
    assert OUTPUTS == sorted(OUTPUTS) and len(rows) == len(OUTPUTS)
    for row, (n, call, offset, expected) in zip(rows, OUTPUTS):
        pe = row["payload"]
        assert lists[0][16*n:16*n+16].hex() == row["guid"]
        assert pe[offset:offset+16] == UUID(expected).bytes_le
        check_install(pe, n, call, offset)
    return packed + raw + b"".join(UUID(g).bytes_le for _, _, _, g in OUTPUTS) + DT.bytes_le


def main():
    if not __debug__:
        raise ValueError("Assertions required")
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    decoder = mu / "MdeModulePkg/Library/LzmaCustomDecompressLib"
    inc = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-DMDEPKG_NDEBUG", "-Wall", "-Werror", "-Wno-unknown-pragmas", "-fshort-wchar",
            f"-I{inc}", f"-I{mu}/CryptoPkg/Include", f"-I{mu}/MdeModulePkg/Include", f"-I{decoder}"]
    out = ROOT / "out/r29-providers"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        scratch = Path(folder)
        env = dict(os.environ, TMPDIR=folder)
        data = fixture()
        rail = ["-DNX_RAIL_DIAGNOSTIC"]
        fv = rail + ["-DNX_PROVIDER_FV"]
        limits = {f"start-{n}": fv + [f"-DNX_PROVIDER_START_LIMIT={n}"] for n in (1, 6, 16)}
        for name, flags in (("base", []), ("rail", rail), ("fv", fv),
                            ("load-only", fv + ["-DNX_PROVIDER_LOAD_ONLY"]),
                            *limits.items()):
            arm = opts + flags + [f"-I{inc}/AArch64", "-ffreestanding", HERE.parent / "NxAdspProviders.c"]
            obj = scratch / f"{name}.obj"
            subprocess.run(arm + ["--target=aarch64-pc-windows-msvc", "-c", "-o", obj],
                           check=True, env=env)
            symbols = subprocess.check_output(["llvm-nm", obj], env=env).decode()
            assert (" T NxRailCapture" in symbols) == bool(flags)
            # Load-only never reaches Committed. No live RPMh query is reachable.
            assert (" U NxRailAddresses" in symbols) == (name in ("rail", "fv") or name.startswith("start-"))
            if flags:
                subprocess.run(arm + ["--target=arm64e-apple-ios27.0", "-fsyntax-only"],
                               check=True, env=env)
            subprocess.run(opts + flags + [f"-I{inc}/X64", HERE / "Providers.c", decoder / "LzmaDecompress.c",
                                           decoder / "Sdk/C/LzmaDec.c", HERE.parents[1] / "NxAdspSha256.c",
                                           "-o", scratch / name], check=True, env=env)
            print("Provider model", name, flush=True)
            subprocess.run([scratch / name], input=data, check=True, cwd=scratch)
        for limit in (0, 17, 18):
            rejected = subprocess.run(
                arm + fv + [f"-DNX_PROVIDER_START_LIMIT={limit}", "--target=arm64e-apple-ios27.0",
                            "-fsyntax-only"], capture_output=True, text=True, env=env)
            assert rejected.returncode != 0 and "PILDxe" in rejected.stderr
            print("Provider start limit rejected", limit, flush=True)
        for limit in (0, 17, 18):
            rejected = subprocess.run(
                [sys.executable, str(ROOT / "firmware/charger/build-ram-loader.py"), "--core", "x",
                 "--mu", "x", "--base", "x", "--menu", "x", "--out", "x", "--provider-fv", "x",
                 "--provider-start-limit", str(limit)], capture_output=True, text=True)
            assert rejected.returncode != 0 and "1..16" in rejected.stderr
            print("Loader start limit rejected", limit, flush=True)


if __name__ == "__main__":
    main()
