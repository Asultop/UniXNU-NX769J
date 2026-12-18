#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the actual commit/finish code for ARM64 and exercise its native EFI mocks under WSL."""
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
CHARGER = HERE.parents[1]
ROOT = CHARGER.parents[1]


def main():
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    include = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-Wall", "-Werror", "-Wno-unknown-pragmas", "-fshort-wchar",
            f"-I{include}", f"-I{CHARGER}", f"-I{HERE.parent}"]
    out = ROOT / "out/r29-providers"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        env = dict(os.environ, TMPDIR=folder)
        runtime = CHARGER / "NxAdspRuntime.c"
        subprocess.run(opts + [f"-I{include}/AArch64", "-ffreestanding", "--target=aarch64-pc-windows-msvc",
                               "-c", runtime, "-o", "runtime.obj"], env=env, cwd=folder, check=True)
        subprocess.run(opts + [f"-I{include}/X64", HERE / "runtime.c", "-o", "test"],
                       env=env, cwd=folder, check=True)
        subprocess.run(["./test"], env=env, cwd=folder, check=True)


if __name__ == "__main__":
    main()
