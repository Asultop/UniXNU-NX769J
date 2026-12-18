#!/usr/bin/env python3
"""Compile and run the NX769J Magic9 refresh switching regression."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    compiler = shutil.which("clang++") or shutil.which("c++") or shutil.which("g++")
    if not compiler:
        raise SystemExit("test_nx769j_panel_refresh: C++ compiler is unavailable")
    with tempfile.TemporaryDirectory(prefix="nx769j-panel-refresh-") as tmp:
        binary = Path(tmp) / "panel-refresh"
        subprocess.run([
            compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", str(ROOT / "package/display"),
            str(ROOT / "package/tests/Nx769jPanelRefresh.cpp"), "-o", str(binary),
        ], check=True, timeout=120)
        subprocess.run([str(binary)], check=True, timeout=30)
    builder = (ROOT / "scripts/build-gop-legacy-display-27.py").read_text(encoding="utf-8")
    assert "Nx769jPanelRefresh.o" in builder
    assert "nx769j_panel_refresh_start" in (ROOT / "package/display/LegacyDisplayProbe.cpp").read_text(encoding="utf-8")

    stubs = {
        "IOKit/IODeviceMemory.h": r"""
#pragma once
#include <stdint.h>
enum { kIOMapAnywhere = 1u, kIOMapInhibitCache = 2u };
struct IOMemoryMap { void *getVirtualAddress(); uint64_t getLength(); void release(); };
struct IODeviceMemory {
    static IODeviceMemory *withRange(uint64_t, uint64_t);
    IOMemoryMap *map(uint32_t);
    void release();
};
#define OSSafeReleaseNULL(object) do { if (object) { (object)->release(); (object) = nullptr; } } while (0)
""",
        "IOKit/IOLib.h": "#pragma once\nvoid IODelay(unsigned);\n",
        "pexpert/pexpert.h": "#pragma once\nbool PE_parse_boot_argn(const char *, void *, unsigned);\n",
        "libkern/libkern.h": "#pragma once\n#include <stdint.h>\n#include <stdio.h>\n#include <string.h>\n",
    }
    with tempfile.TemporaryDirectory(prefix="nx769j-panel-runtime-") as tmp:
        root = Path(tmp)
        for name, body in stubs.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="ascii")
        subprocess.run([
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-c",
            "-I", str(root), "-I", str(ROOT / "package/display"),
            str(ROOT / "package/display/Nx769jPanelRefresh.cpp"),
            "-o", str(root / "Nx769jPanelRefresh.o"),
        ], check=True, timeout=120)


if __name__ == "__main__":
    main()
