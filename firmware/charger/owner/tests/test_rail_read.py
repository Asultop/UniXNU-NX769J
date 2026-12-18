#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""WSL synthetic CmdDB pages and AArch64 code generation. No device access."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def main():
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    inc = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-Wall", "-Werror", "-fshort-wchar", "-Wno-unknown-pragmas",
            "-DMDEPKG_NDEBUG", f"-I{inc}", f"-I{HERE.parent}"]
    out = ROOT / "out/r33-uefi"
    out.mkdir(parents=True, exist_ok=True)
    board = (HERE.parents[1] / "NxAdspBoard.c").read_text()
    start = board.index("STATIC BOOLEAN\nReadable (")
    end = board.index("\n}", start) + 2
    with tempfile.TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        env = dict(os.environ, TMPDIR=folder)
        # Compile the real translation check, but only run the host model.
        (work / "Arm.c").write_text('#include <Uefi.h>\n' + board[start:end] +
                                    '\n#include "NxRailRead.h"\n')
        arm = opts + [f"-I{inc}/AArch64", "-ffreestanding", "--target=aarch64-pc-windows-msvc"]
        subprocess.run(arm + ["-S", "Arm.c", "-o", "Arm.s"], cwd=work, env=env, check=True)
        asm = (work / "Arm.s").read_text().lower()
        if not (re.search(r"\bat\s+s1e1r", asm) and re.search(r"\bldar\s+w\d+", asm)):
            raise ValueError("Missing AT S1E1R or ordered 32-bit load")
        subprocess.run(arm + ["-c", "Arm.c", "-o", "Arm.obj"], cwd=work, env=env, check=True)
        subprocess.run(opts + [f"-I{inc}/X64", HERE / "RailRead.c", "-o", "test"],
                       cwd=work, env=env, check=True)
        subprocess.run(["./test"], cwd=work, env=env, check=True)


if __name__ == "__main__":
    main()
