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
            "IOKit/IOLib.h": "#pragma once\nstruct IOLock {};\nIOLock *IOLockAlloc();\nvoid IOLockFree(IOLock *);\nvoid IOLockLock(IOLock *);\nbool IOLockTryLock(IOLock *);\nvoid IOLockUnlock(IOLock *);\nvoid IODelay(unsigned);\n",
            "kern/task.h": "#pragma once\nextern void *kernel_task;\n",
            "pexpert/pexpert.h": "#pragma once\nextern \"C\" int PE_parse_boot_argn(const char *, void *, unsigned);\n",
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
            str(ROOT / "package/display/Nx769jScanoutMode.cpp"),
            str(ROOT / "package/display/Nx769jDpuSmmu.cpp"),
            str(ROOT / "package/tests/Nx769jDpuSmmu.cpp"), "-o", str(binary),
        ], check=True, timeout=120)
        for case in ("planner", "disabled", "short-map", "short-table", "shared", "refused-lock",
                     "install", "readback", "enable", "fault", "rollback", "map-timeout",
                     "unmap-timeout", "context-lost", "sync-timeout", "paired", "peer",
                     "bad-cbar", "bad-cba2r", "bad-fsr", "bad-tlb", "route-change",
                     "tbi", "no-hint", "both", "changed-tbi", "lost-sep", "lost-as",
                     "lost-pasize", "lost-tcr", "lost-low", "lost-asid", "lost-high", "lost-mair"):
            log = subprocess.run([str(binary), case], check=True, timeout=30,
                                 stdout=subprocess.PIPE, text=True).stdout
            print(log, end="")
            if case in ("tbi", "no-hint", "both"):
                assert "start=ok" in log and "fsr=0x400 us=50000" in log
            if case.startswith("lost-"):
                assert "readback=config" in log and "us=0 restored=1" in log
                assert "12345000" not in log and "30002" not in log
            detail = {
                "changed-tbi": "readback=settled off=10",
                "sync-timeout": "readback=sync off=7f4 busy=1",
                "enable": "readback=enable off=0",
                "lost-asid": "off=24 base_diff=0 asid_diff=1",
                "lost-high": "off=24 base_diff=1 asid_diff=0",
                "lost-low": "off=20 base_diff=1 asid_diff=0",
            }.get(case)
            if detail:
                assert detail in log, log

        # The upstream GopFramebuffer patch and the SMMU owner must return the
        # same safe CPU mode when dpu-scanout is absent. Device R40 proved that
        # anonymous DPU staging reaches 9008 before its first swap.
        mode_source = Path(tmp) / "scanout-mode.cpp"
        mode_source.write_text(r"""
#include <cassert>
#include <cstdlib>
#include <cstring>
#include "Nx769jScanoutMode.h"
static const char *boot_arg;
extern "C" int PE_parse_boot_argn(const char *key, void *out, unsigned size)
{
    assert(std::strcmp(key, "dpu-scanout") == 0 && size == sizeof(unsigned));
    if (!boot_arg) return 0;
    *static_cast<unsigned *>(out) = unsigned(std::strtoul(boot_arg, nullptr, 0));
    return 1;
}
int main()
{
    boot_arg = nullptr; assert(nx769j_scanout_mode() == 0);
    boot_arg = "0"; assert(nx769j_scanout_mode() == 0);
    boot_arg = "1"; assert(nx769j_scanout_mode() == 1);
    boot_arg = "2"; assert(nx769j_scanout_mode() == 2);
    boot_arg = "3"; assert(nx769j_scanout_mode() == 3);
}
""", encoding="ascii")
        mode_binary = Path(tmp) / "scanout-mode"
        subprocess.run([
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
            "-I", str(root), "-I", str(ROOT / "package/display"),
            str(mode_source), str(ROOT / "package/display/Nx769jScanoutMode.cpp"),
            "-o", str(mode_binary),
        ], check=True, timeout=120)
        subprocess.run([str(mode_binary)], check=True, timeout=30)

    builder = (ROOT / "scripts/build-gop-legacy-display-27.py").read_text(encoding="utf-8")
    assert "Nx769jDpuSmmu.o" in builder
    assert "Nx769jScanoutMode.o" in builder
    assert "nx769j_display_dpu_start" in (ROOT / "package/display/LegacyDisplayProbe.cpp").read_text(encoding="utf-8")


if __name__ == "__main__":
    main()
