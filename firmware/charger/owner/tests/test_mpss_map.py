#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile the final-map reader against Mu and replay synthetic descriptors under WSL."""
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def board_layout():
    path = ROOT / "firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c"
    source = path.read_text(encoding="utf-8")
    data = bytearray()
    for name in ("Modem", "Modem DTB", "Modem DSM", "Modem DSM 2", "QLink Log", "SMEM", "IPA GSI"):
        pattern = (r'\{\s*"' + re.escape(name) + r'",\s*(0x[\da-fA-F]+),\s*(0x[\da-fA-F]+),'
                   r'\s*AddMem,\s*MEM_RES,\s*UNCACHEABLE,\s*Reserv,\s*UNCACHED_UNBUFFERED_XN\s*\}')
        (base, size), = re.findall(pattern, source)
        data += struct.pack("<II", int(base, 16), int(size, 16))
    return data


def main():
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    inc = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-Wall", "-Werror", "-fshort-wchar", "-Wno-unknown-pragmas",
            "-DMDEPKG_NDEBUG", f"-I{inc}", HERE / "MpssMap.c"]
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, TMPDIR=folder)
        arm = opts + [f"-I{inc}/AArch64", "-ffreestanding", "-DMPSS_FIRMWARE"]
        uefi = arm + ["--target=aarch64-pc-windows-msvc", "-c"]
        subprocess.run(uefi + ["-o", "map.obj"], cwd=folder, env=env, check=True)
        undefined = subprocess.check_output(["llvm-nm", "-u", "map.obj"], cwd=folder, env=env)
        if undefined.strip():
            raise ValueError(f"Unexpected firmware dependencies: {undefined!r}")
        subprocess.run(uefi + ["-DMPSS_PAGES", "-o", "pages.obj"], cwd=folder, env=env, check=True)
        undefined = subprocess.check_output(["llvm-nm", "-u", "pages.obj"], cwd=folder, env=env)
        if undefined.split() != [b"U", b"gBS"]:
            raise ValueError(f"Unexpected allocation dependencies: {undefined!r}")
        subprocess.run(arm + ["-DMPSS_PAGES", "--target=arm64e-apple-ios27.0", "-fsyntax-only"],
                       cwd=folder, env=env, check=True)
        subprocess.run(opts + [f"-I{inc}/X64", "-o", "test"], cwd=folder, env=env, check=True)
        subprocess.run(["./test"], input=board_layout(), cwd=folder, env=env, check=True)


if __name__ == "__main__":
    main()
