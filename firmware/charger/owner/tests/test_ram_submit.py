#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise late RAM media and PIL selection under WSL with mtools."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CHARGER = HERE.parents[1]
ROOT = CHARGER.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import nx769j_adsp_ram as ram


def main():
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    inc = mu / "MdePkg/Include"
    opts = ["clang", "-O2", "-Wall", "-Werror", "-Wno-unknown-pragmas", "-Wno-deprecated-declarations",
            "-fshort-wchar", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            "-DNX_ADSP_LATE", f"-I{inc}", f"-I{inc}/X64", f"-I{mu}/CryptoPkg/Include",
            f"-I{mu}/MdeModulePkg/Include", f"-I{mu}/MdeModulePkg/Library/LzmaCustomDecompressLib",
            f"-I{CHARGER}", f"-I{HERE.parent}"]
    out = ROOT / "out/r29-providers"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        env = dict(os.environ, TMPDIR=folder)
        subprocess.run(opts + [HERE / "submit.c", "-lcrypto", "-o", "test"], check=True, env=env, cwd=work)
        raw = ram.verify((ROOT / "out/r27/charger/adsp.lzm").read_bytes())
        (work / "adsp.fat").write_bytes(raw)
        subprocess.run(["mcopy", "-i", "adsp.fat", "::/IMAGE/*", "."], env=env, cwd=work, check=True)
        files = [f for f in work.iterdir() if f.name.lower().startswith(("adsp.", "adsp_dtb.")) and f.suffix != ".fat"]
        if len(files) != 60:
            raise ValueError("Expected all 60 stock files")
        for f in files:
            if f.name != f.name.lower():
                f.rename(work / f.name.lower())
        subprocess.run(["./test"], env=env, cwd=work, check=True)


if __name__ == "__main__":
    main()
