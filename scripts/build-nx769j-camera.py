#!/usr/bin/env python3
"""Check the 24A446 camera objects or build the camera and Virtual UVC archive."""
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
RECIPES = Path("build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837")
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
    if arguments.count(record["file"]) != 1 or arguments.count("-o") != 1 or "-c" not in arguments:
        raise SystemExit(f"invalid XNU compile recipe for {record['file']}")
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value == record["file"]:
            command.append(str(source))
        elif value == "-o":
            command.extend(["-o", str(destination)])
            index += 1
        elif value in ("-MF", "-MT", "-MJ", "-MQ", "--serialize-diagnostics", "-serialize-diagnostics"):
            index += 1
        elif value in ("-MD", "-MMD", "-MP") or value.startswith(("-MF", "-MJ", "-MT", "-MQ")):
            pass
        elif value == "-Xclang" and index + 1 < len(arguments) and arguments[index + 1].startswith("-W"):
            index += 1
        elif not value.startswith("-W"):
            command.append(value)
        index += 1
    command += ["-Wall", "-Wextra", "-Werror", "-mgeneral-regs-only"]
    # Clang 24 diagnoses XNU's own _KALLOC_TYPE_DEFINE initializers. Retain
    # the exception only for recipes that explicitly select it.
    if "-Wno-missing-designated-field-initializers" in arguments:
        command.append("-Wno-missing-designated-field-initializers")
    if source.name == "PadVirtualUvc.cpp":
        command += QUIET
    else:
        command += ["-Wno-unused-parameter", "-Wno-unnecessary-virtual-specifier",
                    "-Wno-c99-designator", "-Wno-reorder-init-list", "-Wno-deprecated-enum-enum-conversion"]
    for include in includes:
        command.extend(["-I", str(include)])
    return command


def audit_driver(driver: Path, rpmh: Path) -> dict:
    llvm_nm = shutil.which("llvm-nm")
    nm = [llvm_nm] if llvm_nm else ["xcrun", "nm"]

    def symbols(obj: Path, kind: str) -> set[str]:
        output = subprocess.check_output([*nm, "-g", str(obj)], text=True)
        return {fields[-1] for line in output.splitlines()
                if len(fields := line.split()) >= 2 and fields[-2] == kind}

    required = {"_opd2404_camera_" + name for name in (
        "capture_test", "is_present", "report", "snapshot_buf", "start",
        "stream_close", "stream_grab_yuy2", "stream_open",
    )}
    missing = required - symbols(driver, "T")
    if missing:
        raise SystemExit(f"missing camera entry points: {sorted(missing)}")
    imports = symbols(driver, "U")
    helpers = {s for s in imports if s.startswith("_qcom_")}
    if not helpers or helpers - symbols(rpmh, "T"):
        raise SystemExit("QcomRpmh does not provide the camera's RPMh imports")
    return {
        "camera_exports": sorted(required),
        "rpmh_providers": sorted(helpers),
        "external_driver_imports": sorted(imports - helpers),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-dir", type=Path, required=True)
    parser.add_argument("--uvc-abi", type=Path, help="OriginalUsbUvcABI.h generated for the active XNU kernel")
    parser.add_argument("--tree", type=Path, default=ROOT, help="staged 24A446 UniXNU tree with XNU compile recipes")
    parser.add_argument("--out", type=Path, help="separate directory for camera outputs")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--driver-only", action="store_true", help="audit PadCamera and QcomRpmh without UVC or archiving")
    args = parser.parse_args()
    report = check_only(args.camera_dir)
    if args.check_only:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if not args.driver_only and (not args.uvc_abi or not args.uvc_abi.is_file()):
        raise SystemExit("--uvc-abi is required for a linked camera build")
    tree = args.tree.resolve()
    out = (args.out or ROOT / ("out/r24-camera" if args.driver_only else "build/nx769j-camera")).resolve()
    if not (tree / "scripts/kernel_target.py").is_file():
        raise SystemExit("--tree must point to the staged UniXNU tree containing scripts/kernel_target.py")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree / "scripts"))
    from kernel_target import TRIPLE, check_object  # noqa: PLC0415

    if TRIPLE != "arm64e-apple-ios27.0" or os.environ.get("UNIXNU_IPSW_BUILD", "24A446") != "24A446":
        raise SystemExit("24A446 requires UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0")
    out.mkdir(parents=True, exist_ok=True)
    report_file = out / "camera-build.json"
    report_file.unlink(missing_ok=True)
    recipes = tree / RECIPES
    c_recipe = recipes / "bsd/DEVELOPMENT/bsd_init.o.json"
    cpp_recipe = recipes / "iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"
    c_record = json.loads(c_recipe.read_text().strip().rstrip(","))
    cxx_record = json.loads(cpp_recipe.read_text().strip().rstrip(","))
    includes = [CAMERA, ROOT / "package", out, tree / ".cache/xnu-work/osfmk", tree / ".cache/fakeroot/usr/include"]
    sources = [
        (ROOT / "package" / "QcomRpmh.c", c_record),
        (CAMERA / "PadCamera.cpp", cxx_record),
    ]
    if not args.driver_only:
        shutil.copyfile(args.uvc_abi, out / "OriginalUsbUvcABI.h")
        sources.append((CAMERA / "PadVirtualUvc.cpp", cxx_record))
    objects: list[Path] = []
    for source, record in sources:
        if not source.is_file():
            raise SystemExit(f"{source} missing")
        destination = out / (source.name + ".o")
        command = compile_command(record, source, destination, includes)
        (out / f"{source.stem}-compile-command.json").write_text(json.dumps(command, indent=2) + "\n")
        result = subprocess.run(command, cwd=record["directory"], capture_output=True, text=True,
                                env={**os.environ, "TMPDIR": str(out)})
        (out / f"{source.stem}.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise SystemExit((result.stdout + result.stderr)[-4000:])
        check_object(destination.read_bytes(), source.name)
        objects.append(destination)
    report.update({
        "target": TRIPLE,
        "tree": str(tree),
        "driver_inputs": {str(p.relative_to(ROOT)): sha256(p) for p in (
            ROOT / "package/QcomRpmh.c", ROOT / "package/QcomRpmh.h", ROOT / "package/usb/AppsSmmuLock.h",
            ROOT / "package/battery/adsp/Drv2.h",
        )},
        "recipe_sha256": {p.name: sha256(p) for p in (c_recipe, cpp_recipe)},
        "objects": [path.name for path in objects],
        "object_sha256": {path.name: sha256(path) for path in objects},
        "driver_only": args.driver_only,
    })
    if args.driver_only:
        report.update(audit_driver(out / "PadCamera.cpp.o", out / "QcomRpmh.c.o"))
    else:
        archive = out / "libNX769JCamera.a"
        archive.unlink(missing_ok=True)
        subprocess.run(["xcrun", "ar", "rcs", archive, *objects], check=True)
        report.update(archive=str(archive), uvc_abi_sha256=sha256(args.uvc_abi))
    report_file.write_text(json.dumps(report, indent=2) + "\n")
    print(f"NX769J camera: {len(objects)} objects, {TRIPLE} object audit passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
