#!/usr/bin/env python3
"""Exercise the production NX769J display SMMU driver with host MMIO and IOKit."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    compiler = shutil.which("clang++") or shutil.which("c++") or shutil.which("g++")
    if not compiler:
        raise SystemExit("test_nx769j_dpu_smmu: C++ compiler is unavailable")
    with tempfile.TemporaryDirectory(prefix="nx769j-dpu-smmu-") as tmp:
        binary = Path(tmp) / "dpu-smmu"
        stubs = {
            "IOKit/IOBufferMemoryDescriptor.h": r"""
#pragma once
#include <stdint.h>
#include <stddef.h>
using IOOptionBits = uint32_t;
using IOByteCount = size_t;
enum { kIODirectionInOut = 1, kIOMemoryPhysicallyContiguous = 2, kIOMemoryMapperNone = 4 };
struct IOBufferMemoryDescriptor {
    static IOBufferMemoryDescriptor *inTaskWithOptions(void *, unsigned, size_t, size_t);
    void *getBytesNoCopy();
    uint64_t getPhysicalSegment(size_t, size_t *, unsigned);
    void release();
};
extern void *kernel_task;
""",
            "IOKit/IODeviceMemory.h": r"""
#pragma once
#include <stdint.h>
enum { kIOMapAnywhere = 1u, kIOMapInhibitCache = 2u };
struct IOMemoryMap { uintptr_t getVirtualAddress(); uint64_t getLength(); void release(); };
struct IODeviceMemory {
    static IODeviceMemory *withRange(uint64_t, uint64_t);
    IOMemoryMap *map(uint32_t);
    void release();
};
#define OSSafeReleaseNULL(object) do { if (object) { (object)->release(); (object) = nullptr; } } while (0)
""",
            "IOKit/IOLib.h": "#pragma once\nstruct IOLock {};\nIOLock *IOLockAlloc();\nvoid IOLockFree(IOLock *);\nvoid IOLockLock(IOLock *);\nvoid IOLockUnlock(IOLock *);\nvoid IODelay(unsigned);\n",
            "kern/task.h": "#pragma once\nextern void *kernel_task;\n",
            "pexpert/pexpert.h": "#pragma once\nbool PE_parse_boot_argn(const char *, void *, unsigned);\n",
            "libkern/libkern.h": "#pragma once\n#include <stdint.h>\n#include <stdio.h>\n#include <string.h>\n",
        }
        root = Path(tmp) / "stubs"
        for name, body in stubs.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="ascii")
        subprocess.run([
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2", "-Dweak_import=weak",
            "-I", str(root), "-I", str(ROOT / "package/display"),
            str(ROOT / "package/display/Nx769jDpuSmmu.cpp"),
            str(ROOT / "package/tests/Nx769jDpuSmmu.cpp"), "-o", str(binary),
        ], check=True, timeout=120)
        for case in ("planner", "disabled", "short-map", "short-table", "shared", "refused-lock",
                     "install", "readback", "enable", "fault", "rollback", "map-timeout",
                     "unmap-timeout", "context-lost", "sync-timeout"):
            subprocess.run([str(binary), case], check=True, timeout=30)

    builder = (ROOT / "scripts/build-gop-legacy-display-27.py").read_text(encoding="utf-8")
    assert "Nx769jDpuSmmu.o" in builder
    assert "nx769j_display_dpu_start" in (ROOT / "package/display/LegacyDisplayProbe.cpp").read_text(encoding="utf-8")


if __name__ == "__main__":
    main()
