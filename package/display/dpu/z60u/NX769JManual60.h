// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026 zorn port contributors. All rights reserved.
// Adapted from Z60U RAM32 NX721JCadence29.h, native_handoff29.py and
// K80 87a1a27 ZornK80AutorefreshPeriod347.h / ZornDpuCommandTransfer339.h.
// See LICENSE.k80 and LICENSE.z60u. Offsets are NX769J MDSS or DSI0 relative.
#pragma once
#include <stdint.h>

namespace NxManual60 {
constexpr uint32_t Enable = 1u << 31, Live = Enable | 2u, OneTe = Enable | 1u;
constexpr uint32_t Inherited = Enable | 60u, Manual = 60u;
constexpr bool known(uint32_t v) { return v == Live || v == OneTe || v == Inherited; }
constexpr uint32_t CtlTop = 0x16014, Flush = 0x16018, Start = 0x1601c;
constexpr uint32_t CtlEnable = 0x1008, CtlStatus = 0x100c, CtlClear = 0x102c, CtlDone = 1;
constexpr uint32_t TearIrq = 0x36800, Tear = 0x36284, Vsync = 0x36288;
constexpr uint32_t Config = 0x362b4, Busy = 0x362c0, Line = 0x362b0;
constexpr uint32_t Frames = 0x360ac, Underrun = 0x36268;
constexpr uint32_t External = 1u << 20, PanelVsync = 0x18007d;
constexpr uint32_t DsiControl = 4, DsiStatus = 8, DsiClock = 0xa8, DsiIrq = 0x110;
constexpr uint32_t DsiBusy = 4, Done = 1u << 8, DoneEnable = 1u << 9;
constexpr uint32_t Error = 1u << 24, Masks = 0xa222aa02;

enum class Phase { Idle, Detached, Disabled, Drained, Reattached, Applied };
enum class Completion { Wait, Fault, Confirmed };
struct Owner {
    uint32_t inherited = 0, masks = 0, underruns = 0, baseline = 0;
    uint32_t polls = 0, busy = 0, line = 0, counter = 0;
    Phase phase = Phase::Idle;
    bool active = false, live = false, uncertain = false;
    unsigned armStage = 0, armReads = 0;
    uint32_t ctlBefore = 0, irqBefore = 0, ctlAfter = 0, irqAfter = 0;

    uint32_t expected() const { return active ? Manual : live || !inherited ? OneTe : inherited; }
    template<class Port>
    bool qualified(Port &p, uint32_t mode) const {
        const auto top = p.read(CtlTop), clk = p.dsi(DsiClock);
        return p.read(Config) == mode && top != UINT32_MAX && (top & (1u << 17)) &&
            p.read(Tear) == 9 && p.read(Vsync) == PanelVsync && !(p.read(TearIrq) & 3u) &&
            !p.read(Start) && !p.read(Flush) && !(p.read(CtlEnable) & CtlDone) &&
            p.dsi(0) == 0x20080000 && p.dsi(DsiControl) == 0x1f5 &&
            clk != UINT32_MAX && (clk & 0x1f1f) == 0x1f1f &&
            !(p.dsi(DsiIrq) & (DoneEnable | Error)) && p.read(Config) == mode;
    }

    // The first manual command moves both VIGs together. Only its checked
    // completion may resume OneTe. During park restore the captured divisor.
    // A failed write may be reversed only at one of our exact write pairs.
    template<class Port>
    bool change(Port &p, bool enter, bool resume) {
        if (!known(inherited) || active == enter || uncertain || (resume && enter)) return false;
        const uint32_t from = expected(), to = enter ? Manual : resume ? OneTe : inherited;
        const uint32_t detached = PanelVsync & ~External, disabled = from & ~Enable;
        polls = busy = line = counter = 0;
        phase = Phase::Idle;
        if (!p.lease() || !qualified(p, from) || !p.lease()) return false;
        auto set = [&](uint32_t reg, uint32_t value) {
            if (!p.lease()) return false;
            p.write(reg, value);
            return p.read(reg) == value;
        };
        uncertain = true;
        auto rollback = [&]() {
            if (!p.lease()) return false;
            const auto te = p.read(Vsync), ar = p.read(Config);
            if ((te != detached && te != PanelVsync) || (ar != from && ar != disabled) ||
                (p.dsi(DsiIrq) & (DoneEnable | Error)) || (p.read(TearIrq) & 3u)) return false;
            if (te == detached && !set(Vsync, PanelVsync)) return false;
            if (ar != from && !set(Config, from)) return false;
            uncertain = !qualified(p, from) || !p.lease();
            return false;
        };
        if (!set(Vsync, detached)) return rollback();
        phase = Phase::Detached;
        if (!set(Config, disabled)) return rollback();
        phase = Phase::Disabled;
        const auto start = p.nowUs();
        auto last = start;
        bool previousQuiet = false;
        while (polls < 25) {
            p.delayMs(2);
            ++polls;
            const auto now = p.nowUs();
            const auto previous = counter;
            if (now <= last || now - start > 50000 || !p.lease() ||
                p.read(Vsync) != detached || p.read(Config) != disabled ||
                (p.dsi(DsiIrq) & (DoneEnable | Error))) return rollback();
            last = now;
            busy = p.read(Busy);
            line = p.read(Line);
            counter = p.read(Frames);
            const auto status = p.dsi(DsiStatus);
            if (busy == UINT32_MAX || line == UINT32_MAX || counter == UINT32_MAX ||
                status == UINT32_MAX) return rollback();
            const bool quiet = !busy && !(status & DsiBusy) && (!line || line >= 2480);
            if (quiet && previousQuiet && counter == previous) {
                phase = Phase::Drained;
                break;
            }
            previousQuiet = quiet;
        }
        if (phase != Phase::Drained || !set(Vsync, PanelVsync)) return rollback();
        phase = Phase::Reattached;
        if (!set(Config, to)) return rollback();
        active = enter;
        live = resume;
        phase = Phase::Applied;
        uncertain = !qualified(p, to) || !p.lease();
        return !uncertain;
    }

    template<class Port>
    bool arm(Port &p) {
        armStage = 1;
        armReads = ctlBefore = irqBefore = ctlAfter = irqAfter = 0;
        if (!active || uncertain || !qualified(p, Manual) || p.read(Busy)) return false;
        armStage = 2;
        ctlBefore = p.read(CtlStatus);
        irqBefore = p.dsi(DsiIrq);
        underruns = p.read(Underrun);
        baseline = p.read(Frames);
        masks = irqBefore & Masks;
        // As in ZornDpuCommandTransfer339, this word is a change detector.
        // NX769J can report all ones here with valid CTL, DSI and INTF.
        // Require stability before the ACK, after it and during completion.
        if (ctlBefore == UINT32_MAX || (irqBefore & (DoneEnable | Error)) ||
            p.read(Underrun) != underruns || baseline == UINT32_MAX || !p.lease()) return false;
        // ZornDpuCommandTransfer339: acknowledge the previous transfer once,
        // then order the two interrupt-bank reads around the INTF sample.
        if (ctlBefore & CtlDone) p.write(CtlClear, CtlDone);
        if (irqBefore & Done) p.ack(masks | Done);
        const auto begin = p.nowUs();
        do {
            armStage = 3;
            ++armReads;
            ctlAfter = p.read(CtlStatus);
            if (ctlAfter == UINT32_MAX || p.read(Start) || p.read(Flush) ||
                p.read(Frames) != baseline || p.read(Underrun) != underruns) return false;
            armStage = 4;
            irqAfter = p.dsi(DsiIrq);
            if ((irqAfter & (Masks | Error)) != masks || p.read(Busy) || p.read(Config) != Manual)
                return false;
            armStage = 5;
            if (!(ctlAfter & CtlDone) && !(irqAfter & Done) && !(p.dsi(DsiStatus) & DsiBusy)) {
                armStage = 6;
                if (!p.lease() || !qualified(p, Manual) || p.read(Frames) != baseline) return false;
                armStage = 7;
                return true;
            }
        } while (armReads < 64 && p.nowUs() - begin < 250);
        return false;
    }

    // The work loop polls asynchronously. An interrupt alone cannot retire
    // the pair, and an auto-refresh frame is never a manual completion.
    template<class Port>
    Completion check(Port &p, uint32_t frame) const {
        const auto irq = p.dsi(DsiIrq), ctl = p.read(CtlStatus), status = p.dsi(DsiStatus);
        if (ctl == UINT32_MAX || status == UINT32_MAX || (irq & (Error | Masks)) != masks ||
            p.read(Underrun) != underruns || p.read(Config) != Manual || p.read(Busy) ||
            (p.read(CtlEnable) & CtlDone) || uint32_t(frame - baseline) > 1)
            return Completion::Fault;
        if (!(irq & Done) || !(ctl & CtlDone) || (status & DsiBusy) ||
            p.read(Flush) || p.read(Start) || frame == baseline) return Completion::Wait;
        return Completion::Confirmed;
    }
    template<class Port>
    bool acknowledge(Port &p) const {
        p.write(CtlClear, CtlDone);
        p.ack(masks | Done);
        return !(p.read(CtlStatus) & CtlDone) &&
            (p.dsi(DsiIrq) & (Masks | Done | Error)) == masks &&
            p.read(Frames) == baseline + 1u && p.read(Config) == Manual;
    }
};
} // namespace NxManual60
