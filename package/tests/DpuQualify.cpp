// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fixture for package/display/dpu/DpuQualify.h. No device and no XNU.
//
//   c++ -std=c++17 -Wall -Wextra -Werror package/tests/DpuQualify.cpp
//       -o out/DpuQualify && out/DpuQualify
//
// The only channel into the unit is a register reader. This fixture models the
// inherited NX769J state as a fixed register list, counts every read, and fails
// if the unit asks for an address it did not declare. The interface has no write
// callback at all, so "nothing written" is a property of the header; what this
// file proves is the read set, the declared windows, and one refusal per verdict.
#include "../display/dpu/DpuQualify.h"

#include <cassert>
#include <cstdio>
#include <initializer_list>

namespace dpu = nx769j_dpu;

namespace {

// NX769J panel values. These are fixture inputs, not defaults: the header has
// none, and every one of them is a Panel field.
//   1116 x 2480, row 4464          docs/official-panel-transport.md:68
//   hTotal 1708 = 1116 + 248 + 336 + 8   docs/official-panel-transport.md:37
//   vTotal 2552 = 2480 + 56 + 8 + 8      docs/official-panel-transport.md:33
//   scanout 0xe3940000, 43 MiB     docs/official-panel-transport.md:64
constexpr dpu::Panel kNx769j{1116, 2480, 1708, 2552, 4464, 0xe3940000ull, 1, 1, 0};

// 50 ms carrying three frames is exactly 60.000 Hz.
constexpr uint32_t kWindowNs = 50000000u;
constexpr uint32_t kFrameDelta = 3u;
constexpr uint32_t kFrame0 = 0x1000u;
constexpr uint32_t kLine = 1200u;

// Registers the gate reports but does not judge. A marker value cannot be
// mistaken for a hardware claim, and the assertions below prove the word reaches
// Counters unmodified from the offset the layout names.
constexpr uint32_t kMarker = 0xa5a5a5a5u;

constexpr unsigned kRegisters = 32;
constexpr unsigned kVerdicts = unsigned(dpu::Verdict::FrameStuck) + 1u;

bool gSeen[kVerdicts];
unsigned gRefusals;

struct Register {
    uint64_t address;
    uint32_t value;
};

// A fixed register list with a read counter. A read of an address that is not in
// the list is a fixture error, not an inherited value.
struct Model {
    Register regs[kRegisters];
    unsigned count;
    unsigned reads;
    unsigned missing;

    Model() : regs{}, count(0), reads(0), missing(0) {}

    void set(uint64_t address, uint32_t value)
    {
        assert(count < kRegisters);
        regs[count].address = address;
        regs[count].value = value;
        ++count;
    }

    uint32_t get(uint64_t address) const
    {
        for (unsigned i = 0; i < count; ++i)
            if (regs[i].address == address) return regs[i].value;
        assert(false && "read of an undeclared register");
        return 0;
    }

    void patch(uint64_t address, uint32_t value)
    {
        for (unsigned i = 0; i < count; ++i)
            if (regs[i].address == address) {
                regs[i].value = value;
                return;
            }
        assert(false && "patch of an undeclared register");
    }

    // The reader the unit receives. It can only read.
    uint32_t operator()(uint64_t address)
    {
        ++reads;
        for (unsigned i = 0; i < count; ++i)
            if (regs[i].address == address) return regs[i].value;
        ++missing;
        return 0xffffffffu;
    }
};

uint64_t block(const dpu::Layout &layout, uint32_t base, uint32_t stride, uint32_t index, uint32_t offset)
{
    return layout.mdssBase + base + uint64_t(stride) * index + offset;
}

uint64_t interface(const dpu::Layout &layout, uint32_t index, uint32_t offset)
{
    return block(layout, layout.intf, layout.intfStride, index, offset);
}

// The inherited state a correct single-link command-mode scanout leaves behind.
Model state(const dpu::Layout &layout, const dpu::Panel &panel)
{
    const dpu::Expect want = dpu::expect(layout, panel);
    Model model;
    model.set(layout.gccBase + layout.gccDispAhbOff, 1u);
    model.set(layout.dispCcBase + layout.mdssGdscrOff, 1u << 16);
    model.set(block(layout, 0, 0, 0, layout.mdpId), layout.hwVersion);
    model.set(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff), 0);
    model.set(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlIntfOff), want.intfMask);
    model.set(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFetchOff), want.fetchPipes);
    model.set(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlDscOff), kMarker);
    for (uint32_t i = 0; i < panel.pipes; ++i) {
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigSzOff), want.vigSz);
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigSxyOff), i * want.sliceWidth);
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigAdrOff), uint32_t(panel.scanoutBase));
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigStrOff), panel.stride);
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigFmtOff), kMarker);
        model.set(block(layout, layout.vig, layout.vigStride, i, layout.vigPatOff), kMarker);
    }
    model.set(block(layout, layout.lm, layout.lmStride, 0, layout.lmOpOff), kMarker);
    model.set(layout.dsiBase + layout.dsiCtrlOff, layout.dsiCtrlMask);
    for (uint32_t i = 0; i < dpu::kInterfaces; ++i) {
        const uint32_t wired = i >= panel.firstIntf && i < panel.firstIntf + panel.links;
        model.set(interface(layout, i, layout.intfEnableOff), wired ? layout.intfEnabled : 0u);
    }
    model.set(interface(layout, panel.firstIntf, layout.intfTotalOff), want.intfTotal);
    model.set(interface(layout, panel.firstIntf, layout.intfCountOff), 1);
    model.set(interface(layout, panel.firstIntf, layout.intfFrameOff), kFrame0);
    model.set(interface(layout, panel.firstIntf, layout.intfLineOff), kLine);
    return model;
}

// The settle callback is the only thing that advances the frame counter, which is
// what a real wait would do on hardware.
dpu::Verdict run(const dpu::Layout &layout, const dpu::Panel &panel, Model &model, uint32_t delta,
                 dpu::Counters &counters, bool detectPair = false)
{
    const uint64_t frame = interface(layout, panel.firstIntf, layout.intfFrameOff);
    auto settle = [&](uint32_t) {
        if (delta) model.patch(frame, model.get(frame) + delta);
    };
    return dpu::qualify(model, settle, layout, panel, kWindowNs, counters, detectPair);
}

void line(const char *label, dpu::Verdict verdict, const dpu::Counters &counters)
{
    const unsigned index = unsigned(verdict);
    assert(index < kVerdicts && "verdict outside the enumeration");
    gSeen[index] = true;
    if (verdict != dpu::Verdict::Ok) ++gRefusals;
    std::printf("  %-24s %-16s reads=%2u frames=%u rate=%u mHz\n", label, dpu::name(verdict), counters.reads,
                counters.frames, counters.milliHz);
}

} // namespace

int main()
{
    const dpu::Layout layout = dpu::sm8650();
    const dpu::Panel &panel = kNx769j;

    // The derived words, checked against the sources they come from.
    const dpu::Expect want = dpu::expect(layout, panel);
    assert(want.sliceWidth == 1116 && want.vigSz == 0x09b0045cu);
    assert(want.fetchPipes == 0x00010000u && want.flushPipes == 0x00000001u &&
           want.intfMask == 0x2u);
    assert(want.intfTotal == 0x004282a0u); // 1708 * 2552

    // Reference reproduction: the same arithmetic applied to the tablet the gate
    // came from has to give the constants that gate compares against.
    const dpu::Panel tablet{3000, 2120, 738, 2356, 12000, 0xd5100000ull, 4, 2, 0};
    const dpu::Expect ref = dpu::expect(layout, tablet);
    assert(ref.sliceWidth == 750 && ref.vigSz == 0x084802eeu); // PadDpuScanout.inc:930
    assert(ref.fetchPipes == 0x000f0000u);                     // PadDpuScanout.inc:921
    assert(ref.flushPipes == 0x00040007u);                     // PadDpuScanout.inc:7, 1485
    assert(ref.intfMask == 6u);                                // PadDpuScanout.inc:920, named at 1003
    assert(ref.intfTotal == 2356u * 738u);                     // PadDpuScanout.inc:1048
    dpu::Panel slow = tablet;
    slow.vTotal = 4712;
    assert(dpu::expect(layout, slow).intfTotal == 4712u * 738u); // PadDpuScanout.inc:1018
    std::printf("PASS derived words reproduce the reference gate constants\n");

    assert(dpu::milliHz(3, 50000000u) == 60000u && dpu::milliHz(0, 50000000u) == 0u);
    assert(dpu::milliHz(1, 0) == 0u);
    assert(sm8650_mdss_ahb_live(1u));
    assert(sm8650_mdss_ahb_live(1u | (1u << 31) | (1u << 1)));
    assert(sm8650_mdss_ahb_live(0x80000003u));
    assert(!sm8650_mdss_ahb_live(0u));
    assert(!sm8650_mdss_ahb_live(1u << 31));
    assert(!sm8650_mdss_ahb_live(1u | (1u << 31)));
    assert(sm8650_mdss_core_live(1u << 16));
    assert(!sm8650_mdss_core_live(1u << 15));
    assert(!sm8650_mdss_core_live((1u << 15) | (1u << 16)));

    // 1. A matching inherited state is accepted, and the report carries it.
    {
        Model model = state(layout, panel);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::Ok);
        assert(model.missing == 0 && model.reads == 24 && counters.reads == 24);
        assert(counters.displayAhb == 1 && counters.displayCore == 1u << 16);
        assert(counters.mdssId == layout.hwVersion && counters.ctlFlush == 0 && counters.ctlFlush2 == 0);
        assert(counters.ctlIntf == 0x2u && counters.ctlFetch == 0x10000);
        assert(counters.ctlDsc == kMarker && counters.lmOp == kMarker);
        assert(counters.vigSz == 0x09b0045cu && counters.vigSxy == 0 && counters.vigStr == 4464);
        assert(counters.vigAdr == 0xe3940000u && counters.vigFmt == kMarker && counters.vigPat == kMarker);
        assert(counters.dsiCtrl == layout.dsiCtrlMask && counters.intfEnable == 1);
        assert(counters.intfTotal == 0x004282a0u && counters.intfCount == 1);
        assert(counters.frame[0] == kFrame0 && counters.frame[1] == kFrame0 + kFrameDelta);
        assert(counters.frames == kFrameDelta && counters.milliHz == 60000 && counters.windowNs == kWindowNs);
        line("matching", dpu::Verdict::Ok, counters);
    }

    // The boot probe starts with a single-link descriptor and discovers
    // the actual VIG count after the power and CTL checks.
    {
        dpu::Panel split = panel;
        split.pipes = 2;
        dpu::Counters counters;
        Model model = state(layout, panel);
        assert(run(layout, panel, model, 3, counters, true) == dpu::Verdict::Ok);
        assert(counters.pipeMask == 1 && model.missing == 0);
        model = state(layout, split);
        model.patch(layout.gccBase + layout.gccDispAhbOff, 0x80000003u);
        model.patch(layout.dispCcBase + layout.mdssGdscrOff, 0x04070000u);
        assert(run(layout, panel, model, 6, counters, true) == dpu::Verdict::Ok);
        assert(model.reads == 31 && model.missing == 0 && counters.milliHz == 120000);
        assert(counters.ctlFetch == 0x30000 && counters.ctlFetch2 == 0x30000 && counters.pipeMask == 3);
        assert(counters.vigSz == 0x09b0022eu && counters.vig1Sz == counters.vigSz);
        assert(counters.vigSxy == 0 && counters.vig1Sxy == 558);
        assert(counters.vigAdr == 0xe3940000 && counters.vig1Adr == counters.vigAdr);
        assert(counters.vigStr == 4464 && counters.vig1Str == counters.vigStr);
        line("dual VIG 558+558", dpu::Verdict::Ok, counters);

        struct Change { uint32_t offset, value; dpu::Verdict verdict; };
        const Change changes[] = {
            {layout.vigSzOff, want.vigSz, dpu::Verdict::VigGeometry},
            {layout.vigSxyOff, 123u, dpu::Verdict::VigOrigin},
            {layout.vigAdrOff, 0xe3940000u + 558u * 4u, dpu::Verdict::VigBase},
            {layout.vigStrOff, 4480u, dpu::Verdict::VigStride},
            {layout.vigFmtOff, 0, dpu::Verdict::VigFormat},
            {layout.vigPatOff, 0, dpu::Verdict::VigFormat},
        };
        for (unsigned pipe = 0; pipe < 2; ++pipe) {
            for (const Change &change : changes) {
                model = state(layout, split);
                model.patch(block(layout, layout.vig, layout.vigStride, pipe, change.offset), change.value);
                assert(run(layout, panel, model, 6, counters, true) == change.verdict);
                assert(counters.pipeMask == 0 && counters.vig1Sz && model.missing == 0);
            }
        }
        line("slice format mismatch", dpu::Verdict::VigFormat, counters);
        const uint64_t frame = interface(layout, 0, layout.intfFrameOff);
        const uint64_t fetch = block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFetchOff);
        model = state(layout, split);
        auto changePipes = [&](uint32_t) {
            model.patch(frame, kFrame0 + 3);
            model.patch(fetch, 0x10000);
        };
        assert(dpu::qualify(model, changePipes, layout, panel, kWindowNs, counters, true) ==
               dpu::Verdict::CtlFetchPipes);
        assert(counters.pipeMask == 0);
        model = state(layout, split);
        assert(run(layout, panel, model, UINT32_MAX, counters, true) == dpu::Verdict::FrameStuck);
        assert(!counters.pipeMask);
        model.patch(frame, UINT32_MAX - 1);
        assert(run(layout, panel, model, 3, counters, true) == dpu::Verdict::Ok);
        assert(counters.frames == 3 && counters.pipeMask == 3);
        model.patch(fetch, 0x20000);
        assert(run(layout, panel, model, 3, counters, true) == dpu::Verdict::CtlFetchPipes);
        assert(!counters.pipeMask);
    }

    // R44b reported the two VIG slices, DSC and DSI control below.
    // The TE words and frame advances are simulated fixtures.
    {
        dpu::Panel split = panel;
        split.pipes = 2;
        Model command = state(layout, split);
        const auto intf = [&](uint32_t offset) { return interface(layout, 0, offset); };
        command.patch(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlDscOff), 3);
        command.patch(layout.dsiBase + layout.dsiCtrlOff, 0x1f5);
        for (unsigned i = 0; i < 2; ++i) {
            command.patch(block(layout, layout.vig, layout.vigStride, i, layout.vigFmtOff), 0x237ff);
            command.patch(block(layout, layout.vig, layout.vigStride, i, layout.vigPatOff), 0x3020001);
        }
        command.patch(intf(layout.intfEnableOff), 0);
        command.patch(intf(layout.intfTotalOff), UINT32_MAX);
        command.patch(intf(layout.intfLineOff), UINT32_MAX);
        command.set(intf(0x284), 9);
        command.set(intf(0x288), 0x180064);
        command.set(intf(0x2b4), 0x80000001);
        command.set(intf(0xa4), 200);
        command.set(intf(0x2b0), 0xffff);
        dpu::Counters counters;
        Model model = command;
        auto advance = [&](uint32_t) { model.patch(intf(0xa4), 203); };
        auto check = [&]() {
            return dpu::qualify(model, advance, layout, panel, kWindowNs, counters, true);
        };
        assert(check() == dpu::Verdict::Ok);
        assert(counters.commandMode && counters.pipeMask == 3 && counters.frames == 3);
        assert(counters.intfFrame[0] == counters.intfFrame[1] && !model.missing);
        line("R44b command TE", dpu::Verdict::Ok, counters);
        model = command;
        assert(run(layout, panel, model, 3, counters, true) == dpu::Verdict::FrameStuck);
        assert(!counters.pipeMask);
        for (unsigned offset : {0x284u, 0x288u, 0x2b4u}) {
            model = command;
            model.patch(intf(offset), 0);
            assert(check() == dpu::Verdict::TearSync && !counters.pipeMask);
        }
        model = command;
        auto change = [&](uint32_t ns) {
            advance(ns);
            model.patch(intf(0x2b4), 0x80000002);
        };
        assert(dpu::qualify(model, change, layout, panel, kWindowNs, counters, true) ==
               dpu::Verdict::TearSync);
        assert(!counters.pipeMask);
        line("TE changed", dpu::Verdict::TearSync, counters);
        model = command;
        model.patch(layout.dsiBase + layout.dsiCtrlOff, 0x5);
        assert(check() == dpu::Verdict::IntfDisabled && !counters.pipeMask);
    }

    // 2. The display AHB branch is off. PadDpuScanout.inc:896-903 refuses it
    //    before the qualifier reads MDSS.
    {
        Model model = state(layout, panel);
        model.patch(layout.gccBase + layout.gccDispAhbOff, 0u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::DisplayAhb);
        assert(counters.displayAhb == 0 && counters.reads == 1);
        line("display AHB off", dpu::Verdict::DisplayAhb, counters);
    }

    // 3. The MDSS core domain did not finish powering up. CFG_GDSCR bit 16 is
    //    the status Linux polls (gdsc.c); PadDpuScanout.inc:904-907 gates it.
    {
        Model model = state(layout, panel);
        model.patch(layout.dispCcBase + layout.mdssGdscrOff, 1u << 15);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::DisplayCore);
        assert(counters.displayCore == 1u << 15 && counters.reads == 2);
        line("display core off", dpu::Verdict::DisplayCore, counters);
    }

    // 4. A wrong MDSS id. PadDpuScanout.inc:920 refuses anything else; the same
    //    comparison appears in .cache/caihong-archive/.../PadProbeResetDxe.c:666.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, 0, 0, 0, layout.mdpId), 0xa0000001u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::MdssId);
        assert(model.missing == 0 && counters.reads == 3);
        line("wrong mdss id", dpu::Verdict::MdssId, counters);
    }

    // 5. A dead window reads all ones, which PadDpuScanout.inc:901 treats the same
    //    way for the clock window.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, 0, 0, 0, layout.mdpId), 0xffffffffu);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::Unmapped);
        line("dead mdss window", dpu::Verdict::Unmapped, counters);
    }

    // 6. A wrong interface enable. PadDpuScanout.inc:922 requires 1.
    {
        Model model = state(layout, panel);
        model.patch(interface(layout, 0, layout.intfEnableOff), 0u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::IntfDisabled);
        assert(counters.intfEnable == 0);
        line("interface disabled", dpu::Verdict::IntfDisabled, counters);
    }

    // 5. A second enabled interface: this panel is one link on DSI0
    //    (docs/official-panel-transport.md:3, 33), so interface 1 stays idle.
    {
        Model model = state(layout, panel);
        model.patch(interface(layout, 1, layout.intfEnableOff), layout.intfEnabled);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::IntfExtra);
        line("second interface live", dpu::Verdict::IntfExtra, counters);
    }

    // 6. A stuck frame counter. PadDpuScanout.inc:1719-1722 and 2061 refuse a latch
    //    whose counters did not move.
    {
        Model model = state(layout, panel);
        dpu::Counters counters;
        assert(run(layout, panel, model, 0u, counters) == dpu::Verdict::FrameStuck);
        assert(counters.frame[0] == counters.frame[1] && counters.frames == 0 && counters.milliHz == 0);
        line("stuck frame counter", dpu::Verdict::FrameStuck, counters);
    }

    // 7. A fetch bitmap bit in CTL_FLUSH is not a pipe latch bit. The words have
    //    different encodings and must not be conflated.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff), want.fetchPipes);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::CtlFlushOther);
        assert(counters.ctlFlush == want.fetchPipes && (counters.ctlFlush & want.flushPipes) == 0);
        line("fetch bit in flush", dpu::Verdict::CtlFlushOther, counters);
    }

    // 8. The active VIG latch bit is a different refusal: the commit has not
    //    completed yet (PadDpuScanout.inc:922, 1042).
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff), want.flushPipes);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::CtlFlushPipe);
        assert(counters.ctlFlush == want.flushPipes);
        line("ctl flush pipe bit", dpu::Verdict::CtlFlushPipe, counters);
    }

    // 9. A flush word that only appears after the window.
    {
        Model model = state(layout, panel);
        dpu::Counters counters;
        const uint64_t flush = block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFlushOff);
        auto settle = [&](uint32_t) { model.patch(flush, want.flushPipes); };
        assert(dpu::qualify(model, settle, layout, panel, kWindowNs, counters) == dpu::Verdict::CtlFlushPipe);
        assert(counters.ctlFlush == 0 && counters.ctlFlush2 == want.flushPipes);
        line("late ctl flush bit", dpu::Verdict::CtlFlushPipe, counters);
    }

    // 10. A CTL interface bitmap that names a different interface set. The
    //     reference expects 6 for its two windows (PadDpuScanout.inc:920, 1003).
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlIntfOff), ref.intfMask);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::CtlIntfMask);
        assert(counters.ctlIntf == 6u);
        line("ctl interface bitmap", dpu::Verdict::CtlIntfMask, counters);
    }

    // 11. A CTL fetch bitmap that still has the tablet's four pipes enabled
    //     (PadDpuScanout.inc:921, per-pipe bit at 1512).
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.ctl, layout.ctlStride, 0, layout.ctlFetchOff), ref.fetchPipes);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::CtlFetchPipes);
        assert(counters.ctlFetch == 0xf0000u);
        line("ctl fetch bitmap", dpu::Verdict::CtlFetchPipes, counters);
    }

    // 12. The tablet's four-way 750-pixel split is refused here.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.vig, layout.vigStride, 0, layout.vigSzOff), ref.vigSz);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::VigGeometry);
        assert(counters.vigSz == 0x084802eeu);
        line("tablet slice geometry", dpu::Verdict::VigGeometry, counters);
    }

    // 13. A pipe that starts at an offset column.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.vig, layout.vigStride, 0, layout.vigSxyOff), 750u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::VigOrigin);
        line("pipe origin", dpu::Verdict::VigOrigin, counters);
    }

    // 14. A pipe reading a different buffer.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.vig, layout.vigStride, 0, layout.vigAdrOff), 0xe3941000u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::VigBase);
        line("pipe base", dpu::Verdict::VigBase, counters);
    }

    // 15. A pipe with the wrong row stride.
    {
        Model model = state(layout, panel);
        model.patch(block(layout, layout.vig, layout.vigStride, 0, layout.vigStrOff), 4480u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::VigStride);
        line("pipe stride", dpu::Verdict::VigStride, counters);
    }

    // 16. DSI0 that is enabled but not in command mode
    //     (docs/official-panel-transport.md:57).
    {
        Model model = state(layout, panel);
        model.patch(layout.dsiBase + layout.dsiCtrlOff, 0x1u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::DsiCommandMode);
        line("dsi not command mode", dpu::Verdict::DsiCommandMode, counters);
    }

    // 17. A frame total that is not this mode (PadDpuScanout.inc:1000, 1048).
    {
        Model model = state(layout, panel);
        model.patch(interface(layout, panel.firstIntf, layout.intfTotalOff), 1708u * 2556u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::IntfTotal);
        line("frame total", dpu::Verdict::IntfTotal, counters);
    }

    // 18. A line counter outside the programmed frame
    //     (PadDpuScanout.inc:2068-2074, docs/official-panel-transport.md:80).
    {
        Model model = state(layout, panel);
        model.patch(interface(layout, panel.firstIntf, layout.intfLineOff), 2560u);
        dpu::Counters counters;
        assert(run(layout, panel, model, kFrameDelta, counters) == dpu::Verdict::LineCount);
        line("line counter", dpu::Verdict::LineCount, counters);
    }

    // 19. A window that does not cover the gate: the unit refuses before it reads
    //     anything past the identity word.
    {
        dpu::Layout shortWindow = layout;
        shortWindow.mdssLength = 0x1000u;
        Model model = state(shortWindow, panel);
        dpu::Counters counters;
        assert(run(shortWindow, panel, model, kFrameDelta, counters) == dpu::Verdict::NoWindow);
        assert(counters.reads == 3 && model.reads == 3 && model.missing == 0);
        line("window too small", dpu::Verdict::NoWindow, counters);
    }

    // 20. A description that cannot describe a scanout reads no register at all.
    {
        dpu::Panel broken = panel;
        broken.pipes = 5;
        Model model = state(layout, panel);
        dpu::Counters counters;
        assert(run(layout, broken, model, kFrameDelta, counters) == dpu::Verdict::Spec);
        assert(counters.reads == 0 && model.reads == 0);
        line("bad panel spec", dpu::Verdict::Spec, counters);
    }

    // Every refusal verdict has a case above, so a new verdict cannot be added
    // without a demonstration here.
    for (unsigned i = 1; i < kVerdicts; ++i) assert(gSeen[i] && "uncovered verdict");
    assert(gRefusals == 23u); // one logged run per refusal verdict, plus the late flush above
    std::printf("PASS NX769J DPU qualification accepts the matching state and refuses %u deviations, "
                "one per verdict, with nothing written\n",
                gRefusals);
    return 0;
}
