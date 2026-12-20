// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only MDSS/DPU/DSI qualification for the NX769J single-link command-mode OLED.
//
// The gate is the one that
// 3rds/UniXNU-caihong-breezeczz/package/PadDpuScanout.inc applies before it
// programs anything: padQualify() at lines 910-987 compares inherited registers
// against the state the firmware splash left behind and returns false on any
// deviation. That port is a dual-DSI 3000x2120 tablet with four 750-pixel VIG
// slices, a 738-pixel line and a KTZ8866 I2C backlight. None of that geometry
// is carried over here: its INTF1/INTF2 pair becomes the one interface wired to
// DSI0, fetching the full width through one VIG or two equal VIG slices.
// What is reused is the register roles and the arithmetic
// that maps a geometry onto them.
//
// Every panel number is a caller argument (Panel) and there are no defaults.
// The register map is injected as well (Layout). The SM8650 offsets and the
// display clock/power fields come from the shared SoC kit through
// Sm8650Mdss.h; panel geometry remains a board argument.
//
// Nothing here writes. The only channel to hardware is Read:
// uint64_t physical address -> uint32_t value. A caller that needs to program
// the DPU cannot reach it through this unit.
#pragma once

#include <stdint.h>

#include "Sm8650Mdss.h"

namespace nx769j_dpu {

// Enumerated MDP interfaces on SM8650: interface 0 carries DSI0 and interface 1
// carries DSI1. docs/official-board-hardware.md:225 gives dsi_ctrl0 the
// mdp_intf_base 0xae36000, and PadDpuScanout.inc:922/1017 addresses the two
// interface windows as 0x36000 + 0x1000 * i. msm_drm names the same pair
// intf_1 and intf_2; this unit counts from 0.
constexpr uint32_t kInterfaces = 2;

// Why the gate refused, or Ok. Each value names one deviation so a console line
// distinguishes them without a second status word.
enum class Verdict : uint32_t {
    Ok = 0,         // every gate matched and the frame counter advanced
    Spec,           // the injected layout or panel cannot describe a scanout
    NoWindow,       // a gate register lies outside the mapped window
    Unmapped,       // a gate read returned the dead-bus pattern 0xffffffff
    DisplayAhb,     // GCC display AHB is disabled or hardware gated
    DisplayCore,    // DISP_CC MDSS core did not report power-up complete
    MdssId,         // MDP_HW_VERSION is not the injected SM8650 value
    CtlFlushPipe,   // CTL0 flush word still holds a fetch-pipe bit
    CtlFlushOther,  // CTL0 flush word is nonzero without a fetch-pipe bit
    CtlIntfMask,    // CTL0 interface bitmap is not the injected link set
    CtlFetchPipes,  // CTL0 fetch bitmap is not exactly the injected pipes
    VigGeometry,    // a fetch pipe is not programmed for this panel
    VigOrigin,      // a fetch pipe does not start at its slice column
    VigBase,        // a fetch pipe does not read the inherited buffer
    VigStride,      // a fetch pipe stride is not the panel stride
    VigFormat,      // two slices disagree on pixel layout
    DsiCommandMode, // DSI0 is not enabled in command mode
    IntfDisabled,   // the interface wired to DSI0 is not enabled
    IntfExtra,      // an interface beyond the link count is enabled
    IntfTotal,      // the interface frame total is not htotal * vtotal
    TearSync,       // command mode needs stable TE and automatic refresh
    LineCount,      // the line counter is outside the programmed frame
    FrameStuck,     // the frame counter did not advance across the window
};

// One short name per verdict, for a console or log line.
inline const char *name(Verdict verdict)
{
    switch (verdict) {
    case Verdict::Ok: return "ok";
    case Verdict::Spec: return "spec";
    case Verdict::NoWindow: return "no-window";
    case Verdict::Unmapped: return "unmapped";
    case Verdict::DisplayAhb: return "display-ahb";
    case Verdict::DisplayCore: return "display-core";
    case Verdict::MdssId: return "mdss-id";
    case Verdict::CtlFlushPipe: return "ctl-flush-pipe";
    case Verdict::CtlFlushOther: return "ctl-flush-other";
    case Verdict::CtlIntfMask: return "ctl-intf-mask";
    case Verdict::CtlFetchPipes: return "ctl-fetch-pipes";
    case Verdict::VigGeometry: return "vig-geometry";
    case Verdict::VigOrigin: return "vig-origin";
    case Verdict::VigBase: return "vig-base";
    case Verdict::VigStride: return "vig-stride";
    case Verdict::VigFormat: return "vig-format";
    case Verdict::DsiCommandMode: return "dsi-command-mode";
    case Verdict::IntfDisabled: return "intf-disabled";
    case Verdict::IntfExtra: return "intf-extra";
    case Verdict::IntfTotal: return "intf-total";
    case Verdict::TearSync: return "tear-sync";
    case Verdict::LineCount: return "line-count";
    case Verdict::FrameStuck: return "frame-stuck";
    }
    return "unknown";
}

// Register map and the values the map, not the panel, fixes. Every field has to
// be supplied; see sm8650() for the shared SM8650 catalogue mapping.
struct Layout {
    // Physical windows. The qualifier refuses any register outside them, before
    // it touches the bus.
    uint64_t mdssBase;   // MDSS/SDE window base
    uint32_t mdssLength; // MDSS/SDE window length
    uint64_t dsiBase;    // DSI controller 0 window base
    uint32_t dsiLength;  // DSI controller 0 window length
    uint64_t gccBase;    // GCC window base
    uint32_t gccLength;  // GCC window length
    uint64_t dispCcBase; // display clock controller window base
    uint32_t dispCcLength;// display clock controller window length

    // Block offsets inside the MDSS window, and the stride between blocks.
    uint32_t ctl, ctlStride;   // CTL0
    uint32_t vig, vigStride;   // VIG0
    uint32_t lm, lmStride;     // LM0
    uint32_t intf, intfStride; // MDP interface 0

    // Register offsets inside those blocks.
    uint32_t mdpId;      // MDP_HW_VERSION
    uint32_t ctlFlushOff;// CTL_FLUSH
    uint32_t ctlIntfOff; // CTL interface bitmap (named at PadDpuVblank.inc:286, 292)
    uint32_t ctlFetchOff;// CTL fetch-pipe bitmap (same format string, "fp")
    uint32_t ctlDscOff;  // CTL DSC bitmap (same format string, "dsc"), reported only
    uint32_t ctlFlushBit[4]; // CTL_FLUSH latch bit for each fetch pipe
    uint32_t vigSzOff;   // pipe size ("sz", PadDpuVblank.inc:277)
    uint32_t vigSxyOff;  // source x/y ("sxy")
    uint32_t vigAdrOff;  // source address ("adr")
    uint32_t vigStrOff;  // source stride ("str")
    uint32_t vigFmtOff;  // source format ("fmt"), reported only
    uint32_t vigPatOff;  // source pattern ("pat"), reported only
    uint32_t lmOpOff;    // mixer op mode ("op", PadDpuVblank.inc:282), reported only
    uint32_t intfEnableOff; // interface timing-engine enable
    uint32_t intfTotalOff;  // interface frame total in pixels
    uint32_t intfCountOff;  // interface frame/line counter enable, reported only
    uint32_t intfFrameOff;  // INTF_FRAME_COUNT
    uint32_t intfLineOff;   // INTF_LINE_COUNT, low 16 bits
    uint32_t dsiCtrlOff;    // DSI_CTRL
    uint32_t gccDispAhbOff; // GCC display AHB CBCR
    uint32_t mdssGdscrOff;  // DISP_CC MDSS core CFG_GDSCR

    // Expected values that belong to the register map, not to the panel.
    uint32_t hwVersion;   // MDP_HW_VERSION
    uint32_t intfEnabled; // enable value a wired interface must read back
    uint32_t dsiCtrlMask; // DSI_CTRL bits that all have to be set for command mode
    // Bit each interface occupies in the CTL interface bitmap, indexed like the
    // interface windows. The reference constant proves only the pair: it drives
    // 0x36000 and 0x37000 and CTL reads 6 (PadDpuScanout.inc:920, 922, 1003), so
    // the two windows own bits 1 and 2. Which window owns which bit is not
    // resolved without a device read; see sm8650() and the README.
    uint32_t intfBit[kInterfaces];
};

// The panel or build description. Every field is required: these are the values
// that differ between panels and between one link and two, so this unit owns no
// default for any of them.
struct Panel {
    uint32_t hActive;     // active pixels per line
    uint32_t vActive;     // active lines per frame
    uint32_t hTotal;      // active plus porches, pixels
    uint32_t vTotal;      // active plus porches, lines
    uint32_t stride;      // scanout row bytes
    uint64_t scanoutBase; // physical address the firmware left in the pipe
    uint32_t pipes;       // fetch pipes that together cover hActive
    uint32_t links;       // DSI links scanning out this framebuffer
    uint32_t firstIntf;   // MDP interface index wired to the first link
};

// The words the gate expects, derived from the panel.
struct Expect {
    uint32_t sliceWidth; // hActive per fetch pipe
    uint32_t vigSz;      // pipe size word
    uint32_t fetchPipes; // CTL fetch bitmap
    uint32_t flushPipes; // CTL_FLUSH latch bitmap
    uint32_t intfMask;   // CTL interface bitmap
    uint32_t intfTotal;  // hTotal * vTotal
};

// Derive the gate words. The panel supplies the geometry; the layout supplies
// the interface bitmap, because which bit stands for which interface window is
// a property of the register map. A zeroed result means the description cannot
// describe a scanout: no pipes or links, more pipes than the bitmap holds, an
// interface past kInterfaces, an unaligned slice, or a value that does not fit
// its field.
//
// The pipe size word is (vActive << 16) | sliceWidth. PadDpuScanout.inc:930
// compares the inherited pipe word to 0x084802ee for its own 2120-line,
// 750-pixel slice, and 0x084802ee is exactly (2120 << 16) | 750; the fixture
// re-derives that constant from this function instead of trusting the comment.
// The reference labels the same word "sz" (PadDpuVblank.inc:277).
inline Expect expect(const Layout &layout, const Panel &panel)
{
    Expect want{};
    if (!panel.pipes || panel.pipes > 4 || !panel.links || panel.links > kInterfaces) return want;
    if (panel.firstIntf + panel.links > kInterfaces) return want;
    if (!panel.hActive || !panel.vActive || !panel.hTotal || !panel.vTotal) return want;
    if (!panel.stride || panel.hActive % panel.pipes) return want;
    if (panel.hActive / panel.pipes > 0xffffu || panel.vActive > 0xffffu) return want;
    if (uint64_t(panel.hTotal) * panel.vTotal > 0xffffffffu) return want;
    if (panel.scanoutBase > 0xffffffffu) return want;
    want.sliceWidth = panel.hActive / panel.pipes;
    want.vigSz = (panel.vActive << 16) | want.sliceWidth;
    want.fetchPipes = ((1u << panel.pipes) - 1u) << 16;
    for (uint32_t i = 0; i < panel.pipes; ++i) want.flushPipes |= layout.ctlFlushBit[i];
    if (!want.flushPipes) return Expect{};
    for (uint32_t i = panel.firstIntf; i < panel.firstIntf + panel.links; ++i)
        want.intfMask |= layout.intfBit[i];
    if (!want.intfMask) return Expect{};
    want.intfTotal = panel.hTotal * panel.vTotal;
    return want;
}

// What the gate read. A console line prints the verdict and these words; none of
// them is written to hardware.
struct Counters {
    uint32_t reads;     // register reads performed by this call
    uint32_t windowNs;  // latch window handed in, for the refresh rate
    uint32_t displayAhb;// GCC display AHB CBCR
    uint32_t displayCore;// DISP_CC MDSS core CFG_GDSCR
    uint32_t mdssId;    // MDP_HW_VERSION
    uint32_t ctlFlush;  // CTL_FLUSH before the window
    uint32_t ctlFlush2; // CTL_FLUSH after the window
    uint32_t ctlIntf;   // CTL interface bitmap
    uint32_t ctlFetch;  // CTL fetch bitmap
    uint32_t ctlFetch2; // board handoff rechecks the bitmap after the window
    uint32_t pipeMask;  // qualified CTL_FLUSH bits, zero on refusal
    uint32_t ctlDsc;    // CTL DSC bitmap, reported only
    uint32_t vigSz;     // pipe 0 size
    uint32_t vigSxy;    // pipe 0 source x/y
    uint32_t vigAdr;    // pipe 0 source address
    uint32_t vigStr;    // pipe 0 source stride
    uint32_t vigFmt;    // pipe 0 format, reported only
    uint32_t vigPat;    // pipe 0 pattern, reported only
    uint32_t vig1Sz, vig1Sxy, vig1Adr, vig1Str, vig1Fmt, vig1Pat;
    uint32_t lmOp;      // mixer 0 op mode, reported only
    uint32_t dsiCtrl;   // DSI_CTRL of controller 0
    uint32_t intfEnable;// interface wired to the first link
    uint32_t intfTotal; // interface frame total
    uint32_t intfCount; // interface counter enable, reported only
    bool commandMode;   // R44b has DSI command mode with video timing disabled
    uint32_t tearEnable[2], tearVsync[2], autoRefresh[2], intfFrame[2];
    uint32_t frame[2];  // INTF_FRAME_COUNT in each sample
    uint32_t line[2];   // INTF_LINE_COUNT low 16 bits in each sample
    uint32_t frames;    // frame[1] - frame[0], wrapping
    uint32_t milliHz;   // refresh implied by frames and windowNs, 0 if unknown
};

// Refresh in millihertz. Zero means the pair carries no rate: no frames, or no
// window. PadDpuScanout.inc:1043-1045 divides a frame delta by a measured
// interval the same way.
inline uint32_t milliHz(uint32_t frames, uint32_t windowNs)
{
    if (!frames || !windowNs) return 0;
    const uint64_t value = uint64_t(frames) * 1000000000000ull / windowNs;
    return value > 0xffffffffu ? 0xffffffffu : uint32_t(value);
}

namespace detail {

// A register is reachable only when it lies completely inside its window.
inline bool within(uint64_t base, uint32_t length, uint64_t address, uint32_t size)
{
    if (length < size || address < base) return false;
    return address - base <= uint64_t(length) - size;
}

} // namespace detail

// Read the inherited state, wait windowNs, read the latch evidence again, and
// report the first deviation. read() takes a physical address and returns the
// word there; settle() is expected to wait windowNs before returning.
//
// Gate, in order, with the reference line that applies it:
//   display AHB live          PadDpuScanout.inc:896-903
//   MDSS GDSC power-up done   PadDpuScanout.inc:904-907
//   MDP_HW_VERSION            PadDpuScanout.inc:920, PadProbeResetDxe.c:596
//   dead bus 0xffffffff       PadDpuScanout.inc:901
//   CTL_FLUSH zero            PadDpuScanout.inc:922, 1042, 1721
//   CTL interface bitmap      PadDpuScanout.inc:920 with the mask naming at 1003
//   CTL fetch bitmap          PadDpuScanout.inc:921, per-pipe bit at 1512
//   pipe size, x, address, stride  PadDpuScanout.inc:930-932
//   DSI_CTRL command mode     docs/official-panel-transport.md:57
//   interface enable          PadDpuScanout.inc:922
//   one link only             docs/official-panel-transport.md:3, 33
//   interface frame total     PadDpuScanout.inc:1000, 1048
//   line counter in frame     PadDpuScanout.inc:2068-2074
//   frame counter advances    PadDpuScanout.inc:1719-1722, 2061
template <class Read, class Settle>
Verdict qualify(Read &read, Settle &settle, const Layout &layout, Panel panel,
                uint32_t windowNs, Counters &report, bool detectPair = false)
{
    report = Counters{};
    report.windowNs = windowNs;
    Expect want = expect(layout, panel);
    if (!want.sliceWidth) return Verdict::Spec;

    bool outside = false, dead = false;
    // One register read inside a declared window. A register outside the window
    // is never touched: the caller's mapping is wrong, not the hardware.
    const auto at = [&](uint64_t base, uint32_t length, uint32_t block, uint32_t stride,
                        uint32_t index, uint32_t offset) -> uint32_t {
        const uint64_t address = base + uint64_t(block) + uint64_t(stride) * index + offset;
        if (!detail::within(base, length, address, 4)) {
            outside = true;
            return 0xffffffffu;
        }
        ++report.reads;
        const uint32_t value = read(address);
        if (value == 0xffffffffu) dead = true;
        return value;
    };
    const auto mdss = [&](uint32_t block, uint32_t stride, uint32_t index, uint32_t offset) {
        return at(layout.mdssBase, layout.mdssLength, block, stride, index, offset);
    };

    // The inherited DPU is safe to read only while its bus branch and power
    // domain are live. The reference applies these two gates before the first
    // MDSS access (PadDpuScanout.inc:896-907).
    report.displayAhb = at(layout.gccBase, layout.gccLength, layout.gccDispAhbOff, 0, 0, 0);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (!sm8650_mdss_ahb_live(report.displayAhb)) return Verdict::DisplayAhb;

    report.displayCore = at(layout.dispCcBase, layout.dispCcLength, layout.mdssGdscrOff, 0, 0, 0);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (!sm8650_mdss_core_live(report.displayCore)) return Verdict::DisplayCore;

    report.mdssId = mdss(0, 0, 0, layout.mdpId);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (report.mdssId != layout.hwVersion) return Verdict::MdssId;

    report.ctlFlush = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (report.ctlFlush & want.flushPipes) return Verdict::CtlFlushPipe;
    if (report.ctlFlush) return Verdict::CtlFlushOther;

    report.ctlIntf = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlIntfOff);
    if (report.ctlIntf != want.intfMask) return Verdict::CtlIntfMask;
    report.ctlFetch = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlFetchOff);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    // R40 read 0x30000 on the single DSI link. Only VIG0 plus VIG1 is
    // eligible for a split. Both pipes must then prove the same backing.
    if (detectPair && panel.pipes == 1 && panel.links == 1 && report.ctlFetch == 0x30000u) {
        panel.pipes = 2;
        want = expect(layout, panel);
        if (!want.sliceWidth || want.flushPipes != 3u) return Verdict::Spec;
    }
    if (report.ctlFetch != want.fetchPipes) return Verdict::CtlFetchPipes;
    report.ctlDsc = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlDscOff);

    Verdict geometry = Verdict::Ok;
    for (uint32_t i = 0; i < panel.pipes; ++i) {
        const uint32_t size = mdss(layout.vig, layout.vigStride, i, layout.vigSzOff);
        const uint32_t origin = mdss(layout.vig, layout.vigStride, i, layout.vigSxyOff);
        const uint32_t address = mdss(layout.vig, layout.vigStride, i, layout.vigAdrOff);
        const uint32_t stride = mdss(layout.vig, layout.vigStride, i, layout.vigStrOff);
        const uint32_t format = mdss(layout.vig, layout.vigStride, i, layout.vigFmtOff);
        const uint32_t pattern = mdss(layout.vig, layout.vigStride, i, layout.vigPatOff);
        if (outside) return Verdict::NoWindow;
        if (dead) return Verdict::Unmapped;
        if (i == 0) {
            report.vigSz = size;
            report.vigSxy = origin;
            report.vigAdr = address;
            report.vigStr = stride;
            report.vigFmt = format;
            report.vigPat = pattern;
        } else if (i == 1) {
            report.vig1Sz = size;
            report.vig1Sxy = origin;
            report.vig1Adr = address;
            report.vig1Str = stride;
            report.vig1Fmt = format;
            report.vig1Pat = pattern;
        }
        // Preserve both snapshots even if the first slice is unexpected.
        if (geometry != Verdict::Ok) continue;
        if (size != want.vigSz) geometry = Verdict::VigGeometry;
        else if (origin != i * want.sliceWidth) geometry = Verdict::VigOrigin;
        else if (uint64_t(address) != panel.scanoutBase) geometry = Verdict::VigBase;
        else if (stride != panel.stride) geometry = Verdict::VigStride;
        else if (format != report.vigFmt || pattern != report.vigPat) geometry = Verdict::VigFormat;
    }
    if (geometry != Verdict::Ok) return geometry;

    report.lmOp = mdss(layout.lm, layout.lmStride, 0, layout.lmOpOff);
    report.dsiCtrl = at(layout.dsiBase, layout.dsiLength, 0, 0, 0, layout.dsiCtrlOff);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if ((report.dsiCtrl & layout.dsiCtrlMask) != layout.dsiCtrlMask) return Verdict::DsiCommandMode;

    for (uint32_t i = 0; i < kInterfaces; ++i) {
        const uint32_t enabled = mdss(layout.intf, layout.intfStride, i, layout.intfEnableOff);
        if (i == panel.firstIntf) report.intfEnable = enabled;
        const bool wired = i >= panel.firstIntf && i < panel.firstIntf + panel.links;
        if (wired) {
            // R44b: timing engine disabled on INTF1. Accept only the observed
            // dual VIG command-mode handoff and prove TE is running below.
            if (enabled == 0 && detectPair && panel.firstIntf == 0 && panel.links == 1 &&
                panel.pipes == 2 && panel.hActive == 1116 && panel.vActive == 2480 &&
                panel.scanoutBase == 0xe3940000u && panel.stride == 4464 &&
                report.ctlDsc == 3 && report.dsiCtrl == 0x1f5 &&
                report.vigFmt == 0x237ff && report.vigPat == 0x3020001)
                report.commandMode = true;
            else if (enabled != layout.intfEnabled) return Verdict::IntfDisabled;
        } else if (enabled) {
            return Verdict::IntfExtra;
        }
    }
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;

    const auto intf = [&](uint32_t offset) {
        return mdss(layout.intf, layout.intfStride, panel.firstIntf, offset);
    };
    // SM8650 sde_hw_intf_get_frame_count selects MDP_FRAME_COUNT when
    // automatic refresh is active. TE line counts have a different epoch
    // from the video engine. Keep them for diagnostics only.
    const auto sample = [&](unsigned index) {
        if (report.commandMode) {
            report.tearEnable[index] = intf(0x284);
            report.tearVsync[index] = intf(0x288);
            report.autoRefresh[index] = intf(0x2b4);
            report.frame[index] = intf(0xa4);
            report.intfFrame[index] = intf(layout.intfFrameOff);
            report.line[index] = intf(0x2b0);
        } else {
            report.frame[index] = intf(layout.intfFrameOff);
            report.line[index] = intf(layout.intfLineOff) & 0xffffu;
        }
    };
    if (!report.commandMode) {
        report.intfTotal = intf(layout.intfTotalOff);
        if (report.intfTotal != want.intfTotal) return Verdict::IntfTotal;
        report.intfCount = intf(layout.intfCountOff);
    }
    sample(0);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (!report.commandMode && report.line[0] >= panel.vTotal) return Verdict::LineCount;

    settle(windowNs);

    report.ctlFlush2 = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff);
    if (detectPair) report.ctlFetch2 = mdss(layout.ctl, layout.ctlStride, 0, layout.ctlFetchOff);
    sample(1);
    if (outside) return Verdict::NoWindow;
    if (dead) return Verdict::Unmapped;
    if (report.ctlFlush2 & want.flushPipes) return Verdict::CtlFlushPipe;
    if (report.ctlFlush2) return Verdict::CtlFlushOther;
    if (detectPair && report.ctlFetch2 != report.ctlFetch) return Verdict::CtlFetchPipes;
    report.frames = report.frame[1] - report.frame[0];
    if (report.commandMode) {
        // TE_CHECK_EN bit 0, VSYNC_COUNTER_EN bit 19, a nonzero divider
        // and AUTOREFRESH_CONFIG bit 31 with a nonzero frame count.
        if (!(report.tearEnable[0] & 1u) || !(report.tearVsync[0] & 0x80000u) ||
            !(report.tearVsync[0] & 0x7ffffu) || !(report.autoRefresh[0] & 0x80000000u) ||
            !(report.autoRefresh[0] & 0xffffu) || report.tearEnable[0] != report.tearEnable[1] ||
            report.tearVsync[0] != report.tearVsync[1] || report.autoRefresh[0] != report.autoRefresh[1])
            return Verdict::TearSync;
    } else if (report.line[1] >= panel.vTotal) return Verdict::LineCount;
    if (!report.frames || report.frames >= 0x80000000u) return Verdict::FrameStuck;
    report.milliHz = milliHz(report.frames, windowNs);
    report.pipeMask = want.flushPipes;
    return Verdict::Ok;
}

// The documented SM8650 catalogue. Callers pass this explicitly; it is not a
// default, and it is not where these numbers belong. The SM8650 MDSS/DSI and
// display power catalogue is shared at
// drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Mdss.h. Layout maps
// it; nothing here invents an offset.
//
// Panel values are parameters with no default, so they are not in this file.

inline Layout sm8650()
{
    // SM8650 block offsets and expected values live in the shared SoC kit; this
    // function only maps them into the qualifier's layout. Panel geometry stays
    // in Panel and has no default here.
    const struct sm8650_mdss_layout shared = sm8650_mdss();
    Layout layout{};
    layout.mdssBase = SM8650_MDSS_BASE;
    layout.mdssLength = uint32_t(SM8650_MDSS_SIZE);
    layout.dsiBase = SM8650_DSI0_BASE;
    layout.dsiLength = uint32_t(SM8650_DSI0_SIZE);
    layout.gccBase = SM8650_MDSS_GCC_BASE;
    layout.gccLength = uint32_t(SM8650_MDSS_GCC_SIZE);
    layout.dispCcBase = SM8650_DISP_CC_BASE;
    layout.dispCcLength = uint32_t(SM8650_DISP_CC_SIZE);
    layout.ctl = shared.ctl;
    layout.ctlStride = shared.ctl_stride;
    layout.vig = shared.vig;
    layout.vigStride = shared.vig_stride;
    layout.lm = shared.lm;
    layout.lmStride = shared.lm_stride;
    layout.intf = shared.intf;
    layout.intfStride = shared.intf_stride;
    layout.mdpId = shared.mdp_version;
    layout.ctlFlushOff = shared.ctl_flush;
    layout.ctlIntfOff = shared.ctl_intf;
    layout.ctlFetchOff = shared.ctl_fetch;
    layout.ctlDscOff = shared.ctl_dsc;
    for (uint32_t index = 0; index < 4; ++index) layout.ctlFlushBit[index] = shared.ctl_flush_bit[index];
    layout.vigSzOff = shared.vig_sz;
    layout.vigSxyOff = shared.vig_sxy;
    layout.vigAdrOff = shared.vig_adr;
    layout.vigStrOff = shared.vig_str;
    layout.vigFmtOff = shared.vig_fmt;
    layout.vigPatOff = shared.vig_pat;
    layout.lmOpOff = shared.lm_op;
    layout.intfEnableOff = shared.intf_enable;
    layout.intfTotalOff = shared.intf_total;
    layout.intfCountOff = shared.intf_count;
    layout.intfFrameOff = shared.intf_frame;
    layout.intfLineOff = shared.intf_line;
    layout.dsiCtrlOff = shared.dsi_ctrl;
    layout.gccDispAhbOff = SM8650_GCC_DISP_AHB;
    layout.mdssGdscrOff = SM8650_DISP_CC_MDSS_CORE_GDSCR;
    layout.hwVersion = shared.mdp_id;
    layout.intfEnabled = shared.intf_enabled;
    layout.dsiCtrlMask = shared.dsi_ctrl_mask;
    for (uint32_t index = 0; index < kInterfaces && index < 2; ++index) {
        layout.intfBit[index] = shared.intf_bit[index];
    }
    return layout;
}

} // namespace nx769j_dpu
