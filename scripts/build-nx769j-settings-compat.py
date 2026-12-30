#!/usr/bin/env python3
"""Build the arm64e NX769J Preferences compatibility dylib on macOS."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "package/userland/Nx769jSettingsCompat.mm"
CORE = ROOT / "package/userland/Nx769jSettingsCompatCore.h"
OUTPUT_NAME = "libnx769j_settings_compat.dylib"
INSTALL_NAME = "/private/var/nx769j-settings/libnx769j_settings_compat.dylib"
INJECT_LINE = "; /private/var/nx769j-settings/libnx769j_settings_compat.dylib Preferences"
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2
INJECT_CONFIG = "/private/var/nx769j-settings/inject.conf"
RUNTIME_LOG_MARKER = "[nx769j-settings] loaded in Preferences"
KERNEL_EXEC_INJECT_MARKERS = (b"kern.exec_inject", b"LIBRARY NAME")


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def build_command(source: Path, output: Path, sdk: str, deployment_target: str) -> list[str]:
    require(source == SOURCE.resolve() or source.is_file(), "missing settings compatibility source")
    require(deployment_target.count(".") == 1 and all(p.isdigit() for p in deployment_target.split(".")),
            "deployment target must look like 17.0")
    xcrun = shutil.which("xcrun") or "xcrun"

    return [
        xcrun, "--sdk", sdk, "clang++",
        "-arch", "arm64e",
        f"-miphoneos-version-min={deployment_target}",
        "-std=gnu++17", "-fblocks", "-fno-objc-arc",
        "-Oz", "-Wall", "-Wextra", "-Werror",
        "-dynamiclib", "-install_name", INSTALL_NAME,
        str(source), "-framework", "Foundation", "-framework", "CoreFoundation",
        "-o", str(output),
    ]


def macho_cpu(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    require(len(data) >= 32, "short Mach-O")
    magic = data[:4]
    if magic in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe"):
        require(magic in (b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"),
                "big-endian Mach-O is unsupported")
        cpu, subtype = struct.unpack_from("<II", data, 4)
        return cpu, subtype & 0xFF
    require(magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"), "not a Mach-O or universal image")
    require(magic == b"\xca\xfe\xba\xbe", "big-endian universal image is unsupported")
    count = struct.unpack_from(">I", data, 4)[0]
    require(0 < count <= 32, "invalid universal slice count")
    for index in range(count):
        cpu, subtype, offset = struct.unpack_from(">III", data, 8 + index * 20)
        require(offset + 16 <= len(data), "truncated universal slice")
        if (cpu & 0xFFFFFFFF) == CPU_TYPE_ARM64:
            return cpu, subtype & 0xFF
    raise ValueError("universal image has no arm64 slice")


def validate_dylib(path: Path) -> dict:
    require(path.is_file(), "dylib was not produced")
    cpu, subtype = macho_cpu(path)
    require((cpu & 0xFFFFFFFF) == CPU_TYPE_ARM64, "dylib is not arm64")
    require(subtype == CPU_SUBTYPE_ARM64E, f"dylib cpusubtype is {subtype}, expected arm64e")
    data = path.read_bytes()
    require(INSTALL_NAME.encode() in data, "install name is absent")
    for marker in (
        b"SASupport",
        b"STStorageDiskMonitor",
        b"STStorageSpace",
        b"PSGAboutDataSource",
        b"fileURLWithPath:isDirectory:",
    ):
        require(marker in data, f"missing runtime marker {marker!r}")
    return {
        "path": str(path),
        "bytes": len(data),
        "cputype": cpu,
        "cpusubtype": subtype,
        "install_name": INSTALL_NAME,
    }


def validate_kernel_loader(path: Path) -> dict:
    """Require the exact sysctl and description emitted by exec-inject support."""
    require(path.is_file(), "kernel executable was not found")
    data = path.read_bytes()
    require(len(data) >= 32, "kernel executable is empty or truncated")
    missing = [marker.decode("ascii") for marker in KERNEL_EXEC_INJECT_MARKERS
               if marker not in data]
    require(not missing, "kernel does not expose kern.exec_inject; missing " + ", ".join(missing))
    return {
        "path": str(path.resolve()),
        "bytes": len(data),
        "sysctl": "kern.exec_inject",
        "inject_config": INJECT_CONFIG,
        "runtime_log_marker": RUNTIME_LOG_MARKER,
    }


def write_inject(path: Path) -> None:
    require(not path.exists(), "refusing to replace an existing inject.conf")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((INJECT_LINE + "\n").encode("ascii"))
    require(path.read_bytes() == (INJECT_LINE + "\n").encode("ascii"), "inject.conf readback failed")


def plan(args: argparse.Namespace) -> dict:
    output = args.out_dylib.resolve()
    source = args.source.resolve()
    command = build_command(source, output, args.sdk, args.deployment_target)
    return {
        "source": str(source),
        "core_header": str(CORE.resolve()),
        "output": str(output),
        "output_name": OUTPUT_NAME,
        "install_name": INSTALL_NAME,
        "inject_line": INJECT_LINE,
        "command": command,
        "data_path": INSTALL_NAME,
        "inject_config": INJECT_CONFIG,
        "runtime_log_marker": RUNTIME_LOG_MARKER,
        "requires_macos": True,
        "requires_kernel_exec_inject": True,
        "loading_verified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--out-dylib", type=Path, required=True)
    parser.add_argument("--out-inject", type=Path)
    parser.add_argument("--plan-out", type=Path)
    parser.add_argument("--sdk", default="iphoneos")
    parser.add_argument("--deployment-target", default="17.0")
    parser.add_argument("--kernel", type=Path,
                        help="built or unstripped kernel Mach-O to require kern.exec_inject")
    args = parser.parse_args()

    recipe = plan(args)
    if args.kernel is not None:
        recipe["kernel_loader"] = validate_kernel_loader(args.kernel)
    if args.plan_out is not None:
        require(not args.plan_out.exists(), "refusing to replace an existing plan")
        args.plan_out.parent.mkdir(parents=True, exist_ok=True)
        args.plan_out.write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(recipe, indent=2))
        return

    require(os.name == "posix" and shutil.which("xcrun") is not None,
            "compile this arm64e dylib on macOS with Xcode command-line tools")
    args.out_dylib.parent.mkdir(parents=True, exist_ok=True)
    require(not args.out_dylib.exists(), "refusing to replace an existing dylib")
    subprocess.run(recipe["command"], check=True)
    subprocess.run([shutil.which("xcrun"), "strip", "-x", str(args.out_dylib)], check=True)
    subprocess.run([shutil.which("xcrun"), "codesign", "-f", "-s", "-", str(args.out_dylib)], check=True)
    subprocess.run([shutil.which("xcrun"), "codesign", "-v", str(args.out_dylib)], check=True)
    report = validate_dylib(args.out_dylib)
    if args.out_inject is not None:
        write_inject(args.out_inject)
        report["inject_conf"] = str(args.out_inject.resolve())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

