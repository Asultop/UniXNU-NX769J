#!/usr/bin/env python3
"""Compile and run the NX769J Magic9 refresh switching regression."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

PROBE = r"""
#define main dpu_fixture
#include "DpuQualify.cpp"
#undef main
#include "../display/dpu/DpuQualifyProbe.cpp"
#include <vector>

static IODeviceMemory device;
static IOMemoryMap maps[4];
static uint64_t bases[4];
static std::vector<uint32_t> words[4];
static unsigned mapped, advance;
static bool change;
static const auto hw = dpu::sm8650();
static const auto model = state(hw, kNx769j);
// MinGW PE resolves an undefined weak function to 0x100000000 and calls it
// unconditionally above -O0. Define the runtime symbol explicitly in this
// host fixture; zero keeps the firmware horizontal-total fallback path.
extern "C" unsigned native_legacy_refresh_hz(void) { return 0; }
IODeviceMemory *IODeviceMemory::withRange(uint64_t base, uint64_t size) {
    assert(mapped < 4 && !(size % 4));
    bases[mapped] = base;
    words[mapped].assign(size / 4, 0);
    for (unsigned i = 0; i < model.count; ++i) {
        const auto &r = model.regs[i];
        if (r.address >= base && r.address - base < size)
            words[mapped][(r.address - base) / 4] = r.value;
    }
    if (base == hw.mdssBase) {
        words[mapped][0x362b4 / 4] = 0x80000001;
        words[mapped][0x360a4 / 4] = kFrame0;
    }
    return &device;
}
IOMemoryMap *IODeviceMemory::map(uint32_t) { return &maps[mapped++]; }
void IODeviceMemory::release() {}
void *IOMemoryMap::getVirtualAddress() { return words[this - maps].data(); }
void IOMemoryMap::release() {}
bool PE_parse_boot_argn(const char *, void *, unsigned) { return false; }
void IOSleep(unsigned ms) {
    assert(ms == 50 && mapped == 4);
    for (unsigned i = 0; i < mapped; ++i) {
        if (bases[i] != hw.mdssBase) continue;
        words[i][advance / 4] += 6;
        if (change) words[i][0x362b4 / 4] = 0;
        return;
    }
    assert(false);
}
int main() {
    advance = 0x360a4;
    assert(nx769j_dpu_qualify_probe());
    mapped = 0;
    advance = 0x360ac;
    assert(!nx769j_dpu_qualify_probe());
    mapped = 0;
    change = true;
    assert(!nx769j_dpu_qualify_probe());
    std::puts("PASS NX769J DPU 10 command-mode counter selection");
}
"""

TIMING = r"""
#define main panel_fixture
#include "Nx769jPanelRefresh.cpp"
#undef main

using namespace nx769j_panel;
static uint64_t now;
static uint64_t clockUs() { return now; }

static void check(unsigned lateWindow, uint32_t lateUs, Result expected, unsigned packets) {
    Model model;
    seed(model);
    unsigned window = 0;
    auto read = [&](uint64_t address) { return model.get(address); };
    auto write = [&](uint64_t address, uint32_t value) {
        if (address == kDsiBase + kDsiCmdTrigger)
            assert(!(model.get(kIntfBase + kIntfAutoRefresh) & 0x80000000u));
        model.put(address, value);
    };
    auto wait = [&](uint32_t us) {
        if (us == kMeasureUs && ++window == lateWindow) us = lateUs;
        now += us;
        model.wait(us);
    };
    Switcher<decltype(read), decltype(write), decltype(wait)> sw{read, write, wait, clockUs};
    const auto measured = sw.run(120);
    assert(sw.result == expected && model.triggers == packets);
    assert((expected == Result::Measure && measured == 60) || measured == 0);
    assert(model.get(kIntfBase + kIntfAutoRefresh) == 0x80000002u);
    assert(model.get(kIntfBase + kIntfTearVsync) == 100);
}

int main() {
    // A delayed read of an unchanged 60 Hz display can look like 120 Hz.
    check(1, 240000, Result::Busy, 0);
    check(1, 119999, Result::Busy, 0);
    check(2, 240000, Result::Measure, 74);
    check(3, 240000, Result::RollbackFailed, 74);
    check(1, kMaxMeasureUs, Result::Measure, 74);
    std::puts("PASS NX769J real-time sampling and quiescent rollback");
}
"""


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
        source = Path(tmp) / "timing.cpp"
        source.write_text(TIMING, encoding="ascii")
        timed = Path(tmp) / "timing"
        subprocess.run([
            compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", str(ROOT / "package/tests"), str(source), "-o", str(timed),
        ], check=True, timeout=120)
        subprocess.run([str(timed)], check=True, timeout=30)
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
        "IOKit/IOLib.h": "#pragma once\nvoid IODelay(unsigned);\nvoid IOSleep(unsigned);\n",
        "mach/mach_time.h": "#pragma once\n#include <stdint.h>\nuint64_t mach_absolute_time();\n"
                            "void absolutetime_to_nanoseconds(uint64_t, uint64_t *);\n",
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
        (root / "probe.cpp").write_text(PROBE, encoding="ascii")
        subprocess.run([
            compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", str(root), "-I", str(ROOT / "package/tests"),
            "-I", str(ROOT / "drivers/Unixnu-sm8650-common/kits/Sm8650Platform"),
            str(root / "probe.cpp"), "-o", str(root / "probe"),
        ], check=True, timeout=120)
        subprocess.run([str(root / "probe")], check=True, timeout=30)


if __name__ == "__main__":
    main()
