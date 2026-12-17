#!/usr/bin/env python3
"""Build the NX769J Cihong-derived camera and Virtual UVC archive."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAMERA = ROOT / "package" / "camera"
OUT = ROOT / "build" / "nx769j-camera"
C_RECIPE = ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json"
CXX_RECIPE = ROOT / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"
QUIET = [
    "-Wno-unused-parameter", "-Wno-unused-variable", "-Wno-unused-function",
    "-Wno-unused-but-set-variable", "-Wno-sign-compare", "-Wno-missing-field-initializers",
    "-Wno-c99-designator", "-Wno-reorder-init-list", "-Wno-deprecated-enum-enum-conversion",
    "-Wno-unnecessary-virtual-specifier", "-Wno-shadow", "-Wno-implicit-fallthrough",
    "-Wno-unused-private-field", "-Wno-format",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_only(camera_dir: Path) -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    import nx769j_camera as camera
    expected = camera.generate_header(camera_dir)
    generated = (CAMERA / "Nx769jCameraTables.h").read_text(encoding="utf-8")
    if expected != generated:
        raise SystemExit("Nx769jCameraTables.h differs from the stock camera modules")
    source = (CAMERA / "PadCamera.cpp").read_text(encoding="utf-8")
    required = (
        "kCamCci1Base", "csiphyStart3LaneCphy", "kSc1320csMode1920x1080",
        "kSc820csMode1632x1224", "dataBytes", "NX769J_CAM_REAR_WIDTH",
    )
    missing = [token for token in required if token not in source]
    if missing:
        raise SystemExit("PadCamera.cpp is missing: " + ", ".join(missing))
    return {
        "camera_dir": str(camera_dir),
        "generated_header_sha256": sha256(CAMERA / "Nx769jCameraTables.h"),
        "source_sha256": {
            path.name: sha256(path)
            for path in sorted(CAMERA.glob("*.cpp")) + sorted(CAMERA.glob("*.h"))
        },
    }


def compile_command(record: dict, source: Path, destination: Path, includes: list[Path]) -> list[str]:
    command: list[str] = []
    arguments = record["arguments"]
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value == record["file"]:
            command.append(str(source))
        elif value == "-o":
            command.extend(["-o", str(destination)])
            index += 1
        elif value == "-Xclang" and index + 1 < len(arguments) and arguments[index + 1].startswith("-W"):
            index += 1
        elif not value.startswith("-W"):
            command.append(value)
        index += 1
    command += ["-Wall", "-Werror", *QUIET]
    for include in includes:
        command.extend(["-I", str(include)])
    return command


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-dir", type=Path, required=True)
    parser.add_argument("--uvc-abi", type=Path, help="OriginalUsbUvcABI.h generated for the active XNU kernel")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.check_only:
        print(json.dumps(check_only(args.camera_dir), indent=2, sort_keys=True))
        return 0
    if not args.uvc_abi or not args.uvc_abi.is_file():
        raise SystemExit("--uvc-abi is required for a linked camera build")
    sys.path.insert(0, str(ROOT / "scripts"))
    from kernel_target import TRIPLE, check_object  # noqa: PLC0415

    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.uvc_abi, OUT / "OriginalUsbUvcABI.h")
    c_record = json.loads(C_RECIPE.read_text().strip().rstrip(","))
    cxx_record = json.loads(CXX_RECIPE.read_text().strip().rstrip(","))
    includes = [CAMERA, ROOT / "package", OUT, ROOT / ".cache/xnu-work/osfmk"]
    sources = [
        (ROOT / "package" / "QcomRpmh.c", c_record),
        (CAMERA / "PadCamera.cpp", cxx_record),
        (CAMERA / "PadVirtualUvc.cpp", cxx_record),
    ]
    objects: list[Path] = []
    for source, record in sources:
        if not source.is_file():
            raise SystemExit(f"{source} missing")
        destination = OUT / (source.stem + (".cpp.o" if source.suffix == ".cpp" else ".c.o"))
        command = compile_command(record, source, destination, includes)
        (OUT / f"{source.stem}-compile-command.json").write_text(json.dumps(command, indent=2) + "\n")
        result = subprocess.run(command, cwd=record["directory"], capture_output=True, text=True)
        (OUT / f"{source.stem}.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise SystemExit((result.stdout + result.stderr)[-4000:])
        check_object(destination.read_bytes(), source.name)
        objects.append(destination)
    archive = OUT / "libNX769JCamera.a"
    archive.unlink(missing_ok=True)
    subprocess.run(["xcrun", "ar", "rcs", archive, *objects], check=True)
    report = {
        "target": TRIPLE,
        "archive": str(archive),
        "objects": [path.name for path in objects],
        "camera_dir": str(args.camera_dir),
        "uvc_abi_sha256": sha256(args.uvc_abi),
    }
    (OUT / "camera-build.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"NX769J camera: {len(objects)} objects, {TRIPLE} object audit passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
