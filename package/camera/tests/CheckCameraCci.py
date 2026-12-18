"""Exercise the kernel CCI routines against simulated queues and interrupts."""
import os
from pathlib import Path
import subprocess
import tempfile

CAMERA = Path(__file__).resolve().parents[1]

MODEL = r"""
#include "Nx769jSensor.h"
#include <cassert>
#include <cstdio>
#include <array>
static unsigned delays;
static void IODelay(unsigned) { ++delays; }
static void IOSleep(unsigned) {}
struct Window {
    mutable std::array<unsigned, 1024> regs{};
    mutable unsigned writes = 0, starts = 0, resets = 0, halts = 0;
    unsigned lost = 0;
    enum Mode { Ok, Timeout, Nack, StuckHalt, BadCount, ExtraData } mode = Ok;
    unsigned &at(unsigned offset) const { return regs.at(offset / 4); }
};
struct Clock {
    std::array<unsigned, 0x16000 / 4> regs{};
    unsigned writes = 0, lost = ~0u;
};
static unsigned rd(const Clock &w, unsigned at) { return w.regs.at(at / 4); }
static void wr(Clock &w, unsigned at, unsigned value) {
    ++w.writes;
    if (w.lost == at) return;
    if (at == 0x15070 || at == 0x131cc) value &= ~1u;
    w.regs.at(at / 4) = value;
}
static void upd(Clock &w, unsigned at, unsigned mask, unsigned v) {
    wr(w, at, (rd(w, at) & ~mask) | (v & mask));
}
struct {
    Window cci0, cci1;
    Clock camcc;
    unsigned pll0Mode, pll2Mode;
    bool fault;
} gCam{};

static unsigned rd(const Window &w, unsigned at) {
    if (at == 0x118 || at == 0x218) --w.at(at + 4);
    return w.at(at);
}
static void wr(const Window &w, unsigned at, unsigned value) {
    const bool rear = &w == &gCam.cci0;
    const unsigned master = rear ? 1 : 0;
    ++w.writes;
    if (at == w.lost && at) return;
    w.at(at) = value;
    auto &irq = w.at(0xc0c);
    if (at == 0xc08) {
        assert(!(value & ~irq));
        irq &= ~value;
    } else if (at == 4) {
        assert(value == (rear ? 0x3f001u : 0x3f1u));
        for (unsigned i = 0; i < 5; ++i) w.at(0x100 + master * 0x100 + 4 * i) = 0;
        ++w.resets;
        irq |= 1u << 24;
    } else if (at == 0x34) {
        assert(value == 1u << master);
        ++w.halts;
        if (w.mode != Window::StuckHalt) irq |= 1u << (25 + master);
    } else if (at >= 0x310 && at <= 0x610 && (at & 255u) == 0x10) {
        if (w.mode != Window::BadCount) ++w.at(at - 12);
    } else if (at == 8) {
        ++w.starts;
        const bool reading = value == (2u << (2 * master));
        assert(reading || value == (1u << (2 * master)));
        const unsigned q = 0x300 + master * 0x200 + (reading ? 0x100 : 0);
        assert(w.at(q) == w.at(q + 4) && w.at(q) == (reading || !rear ? 5u : 6u));
        w.at(q + 4) = 0;
        if (w.mode == Window::Timeout || w.mode == Window::StuckHalt) return;
        if (w.mode == Window::Nack) { irq |= rear ? 0x40000000 : 0x10000000; return; }
        if (reading) {
            w.at(0x11c + master * 0x100) = w.mode == Window::ExtraData ? 2 : 1;
            w.at(0x118 + master * 0x100) = rear ? 0xe50800 : 0x411600;
            irq |= rear ? 0x1000 : 1;
        } else irq |= rear ? 0x10000 : 0x10;
    }
}
static void upd(const Window &w, unsigned a, unsigned mask, unsigned v) {
    wr(w, a, (w.at(a) & ~mask) | (v & mask));
}
"""

CHECKS = r"""
int main() {
    auto &cc = gCam.camcc;
    for (auto p : {kCamPll0, kCamPll2}) {
        wr(cc, p, 0x80000007u);
        wr(cc, p + 4, 1);
        wr(cc, p + 0x10, p ? 0x32 : 0x3e);
    }
    wr(cc, 0x14, 0x8000);
    for (unsigned div : {0u, 0x400u, 0x8000u, 0x8400u}) {
        wr(cc, 0x18, div);
        cc.writes = 0;
        assert(enableCamPll0() == (div == 0x8400u));
        assert(enableCamPll2() && !cc.writes);
    }
    assert(rcgSet(kCamCci0Rcg, 2, 31) && rd(cc, kCamCci0Rcg + 4) == 0x21f);
    auto front = [] { return rcgSet(kCamMclk4Rcg, 3, 19, 1, 4); };
    for (unsigned offset : {4u, 8u, 12u, 16u}) {
        cc = {};
        cc.lost = kCamMclk4Rcg + offset;
        assert(!front() && !rd(cc, kCamMclk4Rcg));
    }
    cc.lost = ~0u;
    assert(front() && rd(cc, kCamMclk4Rcg + 4) == 0x2313);
    assert(rd(cc, kCamMclk4Rcg + 8) == 1 && rd(cc, kCamMclk4Rcg + 12) == 0xfc);
    assert(rd(cc, kCamMclk4Rcg + 16) == 0xfb);
    wr(cc, kCamMclk4Rcg, 2);
    cc.writes = 0;
    assert(front() && !cc.writes);
    wr(cc, kCamMclk4Rcg + 12, 0);
    cc.writes = 0;
    assert(!front() && !cc.writes);
    cc.regs.at(kCamMclk4Rcg / 4) = 1; // UPDATE already in flight on entry
    cc.writes = 0;
    assert(!front() && !cc.writes);
    std::puts("Camera PLL0 post-dividers, CCI root and MCLK4 fractional clock checks passed");
    for (bool rear : {true, false}) {
        const auto &sensor = rear ? kRearSensor : kFrontSensor;
        auto &bus = rear ? gCam.cci0 : gCam.cci1;
        auto &other = rear ? gCam.cci1 : gCam.cci0;
        for (auto mode : {Window::Ok, Window::Timeout, Window::Nack, Window::StuckHalt,
                          Window::BadCount, Window::ExtraData}) {
            gCam = {};
            delays = 0;
            bus.mode = mode;
            assert(cciResetOne(sensor, false));
            assert(bus.at(rear ? 0x210 : 0x110) == 0x63);
            const auto probe = nx769j::probe(sensor, cciRead16);
            if (mode == Window::Ok) {
                assert(!probe.rc && probe.id == sensor.chipId);
                assert(!cciWrite16(sensor, {0x100, 0, 0, uint8_t(rear ? 2 : 1), {}}));
                assert(bus.starts == 2 && !bus.halts && !gCam.fault);
            } else if (mode == Window::BadCount) {
                assert(probe.rc == -EBUSY && !bus.starts && gCam.fault);
            } else if (mode == Window::ExtraData) {
                assert(probe.rc == -ENODATA && gCam.fault);
            } else {
                assert(probe.rc == (mode == Window::Nack ? -EIO : -ETIMEDOUT));
                assert(bus.halts == 1 && bus.resets == (mode == Window::StuckHalt ? 1u : 2u));
                if (mode != Window::StuckHalt) {
                    assert(bus.at(rear ? 0x210 : 0x110) == 0x63);
                    assert(bus.at(rear ? 0x200 : 0x100) == ((38u << 16) | 56));
                    bus.mode = Window::Ok;
                    assert(!nx769j::probe(sensor, cciRead16).rc);
                }
                assert(gCam.fault == (mode == Window::StuckHalt));
                assert(delays == (mode == Window::Nack ? 0u : mode == Window::Timeout ? 5000u : 7000u));
            }
            assert(!other.writes);
        }
        for (unsigned i = 0; i < 5; ++i) {
            gCam = {};
            const unsigned reg = (rear ? 0x200 : 0x100) + i * 4;
            bus.lost = reg;
            assert(!cciResetOne(sensor, false) && !bus.starts && !other.writes);
            gCam = {};
            assert(cciResetOne(sensor, false));
            bus.lost = reg;
            bus.mode = Window::Nack;
            assert(nx769j::probe(sensor, cciRead16).rc == -EIO && gCam.fault);
            assert(nx769j::probe(sensor, cciRead16).rc == -EBUSY && bus.starts == 1);
        }
        for (unsigned at : {0xc0cu, 0xc18u, rear ? 0x504u : 0x304u, rear ? 0x604u : 0x404u}) {
            gCam = {};
            bus.at(at) = 1;
            assert(!cciResetOne(sensor, false));
            assert(nx769j::probe(sensor, cciRead16).rc == -EBUSY);
            assert(!bus.writes && !other.writes);
        }
    }
    std::puts("Camera CCI0 M1 and CCI1 M0 queue, IRQ and recovery checks passed");
}
"""


def main():
    source = (CAMERA / "PadCamera.cpp").read_text()
    # Compile the exact kernel functions. Only the MMIO and delay callbacks
    # come from this model. Fail if the source boundaries change.
    offsets = source[source.index("constexpr uint32_t kCciResetCmd"):source.index("// CSIPHY v2.2.0")]
    picks = ("kCamPll0", "kCamPll2", "kCamCci0Rcg", "kCamMclk4Rcg")
    constants = "\n".join(line for line in source.splitlines()
                          if any(line.startswith("constexpr uint32_t " + name + " ") for name in picks))
    clock = source[source.index("static bool rcgSet("):source.index("static bool mapCameraGpios(")]
    driver = source[source.index("static const Window &cciWindow"):source.index("static void recordProbe")]
    with tempfile.TemporaryDirectory() as work:
        exe = Path(work) / ("cci.exe" if os.name == "nt" else "cci")
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I", str(CAMERA), "-x", "c++", "-", "-o", str(exe)],
                       input=MODEL + constants + "\n" + clock + offsets + driver + CHECKS, text=True, check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    main()
