#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the late board inventory and FV2 checks with R24 and a selected R29 FD under WSL."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
CHARGER = HERE.parents[1]
ROOT = CHARGER.parents[1]
FFS = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))
R24 = "2b292c520b07782a6d2b9737b02732cc7488193335af1dfbe7b2c064d1143459"
CONFIG = "a250cac9f91baa349dfe21b3602d94d78bd406a0a9d9a0511300679318e1c553"
DARWIN = UUID("1b64af87-8415-4b57-9b16-680d70913b9f").bytes_le.hex()


def records(data):
    return list(FFS["flatten"](FFS["collect"](data)))


def fixture(candidate, work):
    original = (ROOT / "out/r24-uefi/normal.fd").read_bytes()
    assert hashlib.sha256(original).hexdigest() == R24
    before = records(original)
    late = records(candidate)
    base = [r for r in before if r["type"] in (5, 7, 9)]
    current = [r for r in late if r["type"] in (5, 7, 9)]
    assert len(base) == len(current) == len({r["guid"] for r in base}) == 40
    assert base[0]["name"] == "DxeCore" and base[33]["guid"] == DARWIN
    for a, b in zip(base, current):
        for key in ("type", "name", "guid", "depex"):
            assert a[key] == b[key]
        assert (a["payload"] != b["payload"]) == (a["guid"] == DARWIN)
    ids = [bytes.fromhex(row["guid"]) for row in base]
    assert b"".join(ids) in current[33]["payload"]
    (work / "NxAdspFv.inc").write_text("".join(
        "  {" + ",".join(hex(b) for b in guid) + "},\n" for guid in ids))
    cfg, = (r for r in late if r["name"] == "uefipil.cfg")
    assert cfg["type"] == 2 and cfg["guid"] == UUID("21e9bdd9-6c3f-4f10-84a5-bbec322741f1").bytes_le.hex()
    assert len(cfg["payload"]) == 6856 and hashlib.sha256(cfg["payload"]).hexdigest() == CONFIG
    assert [(r["guid"], r["type"]) for r in late] == [(r["guid"], r["type"]) for r in before] + [(cfg["guid"], 2)]
    return b"".join(bytes.fromhex(r["guid"]) for r in current) + cfg["payload"]


def main():
    if not __debug__:
        raise ValueError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fd", type=Path, default=ROOT / "out/r29/loader4/normal.fd")
    args = parser.parse_args()
    mu = os.getenv("NX769J_MU")
    mu = Path(mu) if mu else Path((ROOT / "out/r24-uefi/wsl-path.txt").read_text().strip()) / "Mu_Basecore"
    inc = mu / "MdePkg/Include"
    out = ROOT / "out/r29-providers"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        env = dict(os.environ, TMPDIR=folder)
        data = args.fd.read_bytes()
        inputs = fixture(data, work)
        # Never build or execute the platform register reads in the native test.
        prefix, suffix = (CHARGER / "NxAdspBoard.c").read_text().split("STATIC BOOLEAN\nReadable (")
        assert "NxAdspConfiguration (" in prefix and "__asm__" not in prefix and "NxAdspEdgeRead (" in suffix
        (work / "BoardChecks.c").write_text(prefix)
        opts = ["clang", "-O2", "-Wall", "-Werror", "-Wno-unknown-pragmas", "-fshort-wchar",
                "-DMDEPKG_NDEBUG", f"-I{inc}", f"-I{mu}/CryptoPkg/Include", f"-I{CHARGER}",
                f"-I{HERE.parent}", f"-I{work}"]
        subprocess.run(opts + [f"-I{inc}/AArch64", "-ffreestanding", "--target=aarch64-pc-windows-msvc",
                               "-c", "BoardChecks.c", "-o", "board.obj"], env=env, cwd=work, check=True)
        subprocess.run(opts + [f"-I{inc}/X64", "-D_PCD_GET_MODE_32_PcdMaximumDevicePathNodeCount=0",
                               "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
                               "BoardChecks.c", HERE / "board.c", CHARGER / "NxAdspSha256.c",
                               mu / "MdePkg/Library/UefiDevicePathLib/DevicePathUtilities.c", "-o", "test"],
                       env=env, cwd=work, check=True)
        subprocess.run(["./test"], input=inputs, cwd=work, env=env, check=True)
        print("FD fixture", args.fd, hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
