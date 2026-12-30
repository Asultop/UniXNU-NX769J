#!/usr/bin/env python3
"""Map the pinned Fuxi sources to a prepared Frame 09 tree. Offline, WSL only."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess as sp

BOARD = Path(__file__).resolve().parents[1]
FUXI = BOARD / "3rds/UniXNU-fuxi"
SOC = BOARD / "3rds/UniXNU-sm8550-common-fuxi"
PIN = "b829e4611f431234f549d4842f41e7b2c2e3e2c7"
SOC_PIN = "69cbd21c3b1172c7f5263ac5720302331170791c"
WORK = Path.home() / "unixnu-out"
FRAME = WORK / "nx769j-frame-09"
ROOT = WORK / "prelink-revival"
GPU = ROOT / "perf426/gpu-c"
DISPLAY = ROOT / "runtime429/display-c"
CLIENT = BOARD / "out/prelink-revival/compositor48/final-source/drivers"
TREE = WORK / "r87-stream-round1/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree"
# These align roles across boards. Other pairs require identical relative names.
ROLES = {
    "soc/dts/sm8550.dtsi": BOARD / "drivers/Unixnu-sm8650-common/dts/sm8650.dtsi",
    "dts/fuxi.dts": BOARD / "dts/nx769j.dts",
    "configs/fuxi_defconfig": BOARD / "configs/nx769j_ios27_defconfig",
    "scripts/build-fuxi-legacy-display-27.py": BOARD / "scripts/build-nx769j-frame.py",
    "scripts/build-fuxi-adreno740-accelerator.py": BOARD / "scripts/build-nx769j-gpu.py",
    "package/CpuFreqProbe.cpp": FRAME / "ObserverEpss.cpp",
    "package/GpuPowerProbe.cpp": FRAME / "GpuPower.cpp",
    "package/GpuDcvsPolicy.h": BOARD / "package/gpu/FrameBandwidth.h",
    "package/LegacyDisplayProbe.cpp": DISPLAY / "LegacyDisplayProbe.cpp",
    "package/SourceStorage.cpp": ROOT / "radio_native422/Nx769jSourceStorage.cpp",
    "drivers/QcomDsiDcsDisplay/src/QcomDpu9FuxiScanout.cpp": FRAME / "HoujiDpu10Backend.cpp",
    "drivers/GopFramebuffer/NativeLegacyDisplay.cpp": DISPLAY / "NativeLegacyDisplay.cpp",
    "drivers/GopFramebuffer/NativeGOPPresenter.cpp": GPU / "official/NativeGOPPresenter.cpp",
    "drivers/Adreno740/NativeAdrenoPublish.cpp": FRAME / "NativeAdrenoPublish.cpp",
    "drivers/Adreno740/NativeAdrenoVm.cpp": FRAME / "NativeAdrenoVm.cpp",
    "drivers/ShengUfs/RootWindowRead.h": FRAME / "ufs/RootWindowRead.h",
    "drivers/ShengUfs/NativeUfs.cpp": FRAME / "ufs/NativeUfs.cpp",
}


def inventory(root, pin, prefix, revisions):
    actual = sp.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if actual != pin:
        raise ValueError(f"{root} expected {pin}, found {actual}")
    revisions[prefix or "."] = pin
    raw = sp.check_output(["git", "ls-tree", "-rz", "HEAD"], cwd=root)
    for entry in raw.rstrip(b"\0").split(b"\0"):
        header, name = entry.decode().split("\t", 1)
        mode, kind, sha = header.split()
        if kind == "commit":
            yield from inventory(root / name, sha, prefix + name + "/", revisions)
        else:
            yield prefix + name, root / name, sha, mode


def target(name):
    if name in ROLES:
        return "role", ROLES[name]
    if name.startswith("soc/"):
        return "soc-source", BOARD / "drivers/Unixnu-sm8650-common" / name[4:]
    if name.startswith("drivers/"):
        _, driver, rel = name.split("/", 2)
        if driver == "NativeMetal":
            return "client", CLIENT / driver / rel
        if driver == "Adreno740":
            return "perf426", GPU / "adreno740" / rel
        if driver == "ShengUfs":
            return "prepared", TREE / name
        if (ROOT / "core30/drivers" / driver).is_dir():
            return "core30", ROOT / "core30" / name
    return "board", BOARD / name


def differences(left, right):
    run = sp.run(["diff", "--strip-trailing-cr", "-U0", left, right],
                 stdout=sp.PIPE, check=False)
    if run.returncode != 1:
        raise ValueError(f"Unexpected diff status {run.returncode} for {left} and {right}")
    spans = re.findall(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", run.stdout, re.M)
    if not spans:
        raise ValueError(f"No text hunks for {left} and {right}")
    return [[int(a), int(b or 1), int(c), int(d or 1)] for a, b, c, d in spans]


def inspect(name, src, blob, mode):
    source = src.read_bytes()
    raw = source.replace(b"\r\n", b"\n")
    # Windows checkouts can expand LF. Reject edits beyond line endings.
    if not any(hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == blob
               for data in (source, raw)):
        raise ValueError(f"Reference differs from pinned blob {name}")
    role, dest = target(name)
    row = dict(blob=blob, sha256=hashlib.sha256(raw).hexdigest(), mode=mode)
    if b"\0" not in raw:
        row["lines"] = len(raw.splitlines())
    if not dest.is_file():
        if role == "role":
            raise FileNotFoundError(dest)
        return dict(row, state="reference-only")
    other = dest.read_bytes().replace(b"\r\n", b"\n")
    row.update(nx=str(dest), origin=role, nx_sha256=hashlib.sha256(other).hexdigest())
    if raw == other:
        return dict(row, state="equal")
    if b"\0" in raw or b"\0" in other:
        return dict(row, state="binary")
    return dict(row, state="changed", hunks=differences(src, dest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    revisions, files = {}, {}
    for root, pin, prefix in ((FUXI, PIN, ""), (SOC, SOC_PIN, "soc/")):
        for name, src, blob, mode in inventory(root, pin, prefix, revisions):
            files[name] = inspect(name, src, blob, mode)
    if ROLES.keys() - files.keys():
        raise ValueError(sorted(ROLES.keys() - files.keys()))
    counts = Counter(row["state"] for row in files.values())
    hunks = sum(len(row.get("hunks", [])) for row in files.values())
    report = dict(revisions=revisions, counts=counts, hunks=hunks,
                  columns=["fuxi_start", "fuxi_count", "nx_start", "nx_count"], files=files)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(len(revisions), "repositories,", len(files), "files,", hunks, "hunks,", dict(counts))


if __name__ == "__main__":
    main()
