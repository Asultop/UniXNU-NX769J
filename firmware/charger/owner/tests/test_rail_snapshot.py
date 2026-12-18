#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""WSL host replay. Stock bytes are data only. No DXE dispatch or device I/O."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_providers as packer


def main():
    mu = os.getenv("NX769J_MU")
    root = packer.ROOT
    mu = Path(mu) if mu else Path((root / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    stock = Path("/mnt/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/uefi.img")
    rows = packer.extract(stock.read_bytes())
    pe = rows[9]["payload"]
    packer.check_pe(pe, packer.PINS[9])
    # Verify the lookup slot, one configured software DRV, and its hardware mapping.
    if (struct.unpack_from("<Q", pe, 0xe158)[0] != 0x188c or
            struct.unpack_from("<I", pe, 0xb598)[0] != 1 or
            struct.unpack_from("<QQ", pe, 0xb5b8) != (0xe218, 0xb598) or
            struct.unpack_from("<II", pe, 0xe218) != (2, 2) or
            struct.unpack_from("<III", pe, 0xe268) != (2, 0x17a00000, 2)):
        raise ValueError("Unexpected RpmhDxe provider layout")
    inc = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-DMDEPKG_NDEBUG", "-Wall", "-Werror", "-Wno-unknown-pragmas",
            "-fshort-wchar", f"-I{inc}", f"-I{mu}/CryptoPkg/Include"]
    out = root / "out/r33-uefi"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        env = dict(os.environ, TMPDIR=folder)
        fixture = HERE / "RailSnapshot.c"
        subprocess.run(opts + [f"-I{inc}/AArch64", "-ffreestanding", "--target=aarch64-pc-windows-msvc",
                               "-c", fixture, "-o", "rail.obj"], check=True, cwd=folder, env=env)
        subprocess.run(opts + [f"-I{inc}/X64", fixture, HERE.parents[1] / "NxAdspSha256.c",
                               "-o", "test"], check=True, cwd=folder, env=env)
        subprocess.run(["./test"], input=pe, check=True, cwd=folder)


if __name__ == "__main__":
    main()
