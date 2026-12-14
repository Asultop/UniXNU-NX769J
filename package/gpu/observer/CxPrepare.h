// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP: one bounded CX request. No PLL, GX, GMU, SMMU or GCC writes.
#pragma once
#include "GpuPowerObserve.h"

namespace nx_gpu {
constexpr uint32_t Cx = 0x9108, Hw = 0x9168, Ahb = 0x911c, Vote = 0x7000;
constexpr uint32_t On = 1u << 31, Cold = 0x0022f801;

// The three retention bits are already set in the NX769J handoff. Preserve
// them and all other firmware settings. Only an observed bit 0 may change.
inline bool permitted(uint32_t offset, uint32_t before, uint32_t after) {
    if (offset == Cx) return before == Cold && after == (Cold & ~1u);
    return (offset == Ahb || offset == Vote) && !(before & ~On) && after == (before | 1u);
}
struct CxIo {
    ggp_io io;
    int (*change)(void *, uint32_t, uint32_t, uint32_t);
    void (*delay)(unsigned);
};
enum Result : unsigned {
    Ready, WrongState, Changed, ReadError, WriteError, DomainTimeout, DomainLost,
    BranchState, VoteTimeout, ClockMismatch, GlobalRead, GlobalMismatch
};
struct Progress {
    unsigned writes, waited;
    uint32_t offset, value;
};

inline bool fabric(const ggp_report &s) {
    // The same handset reached GR0 on 20F66 with these enabled but idle
    // GCC branches. Do not treat CLK_OFF as permission to enable a branch.
    return (s.cfg & ~On) == 3 && (s.memnoc & ~On) == 3 && (s.dvm & ~On) == 1;
}
inline bool cold(const ggp_report &s) {
    return s.stage == GGP_CX_OFF && s.valid_fields == 0x1f && !s.io_error &&
           s.cx == Cold && s.cx_hw == 0x2800010a && fabric(s);
}

// Use only the five global registers from the read policy. No context or
// stream is taken over. Stop on any changed prerequisite, including a failed
// read, and leave issued votes alone until reboot (ownership is not a lease).
inline Result prepare(const CxIo &bus, const ggp_report &initial, ggp_report &s, Progress &p) {
    s = {};
    p = {};
    if (!cold(initial) || !bus.io.read || !bus.change || !bus.delay) return WrongState;
    auto read = [&](uint32_t off, uint32_t &value) {
        p.offset = off;
        if (bus.io.read(bus.io.cookie, GGP_GPUCC, off, &value) || value == UINT32_MAX) return false;
        p.value = value;
        return true;
    };
    auto update = [&](uint32_t off, uint32_t v) {
        p.offset = off;
        if (!permitted(off, v, v ^ 1) || bus.change(bus.io.cookie, off, v, v ^ 1)) return false;
        ++p.writes;
        return true;
    };
    auto delay = [&](unsigned us) { p.waited += us; bus.delay(us); };
    uint32_t value = 0;
    if (!read(Hw, value)) return ReadError;
    if (value != initial.cx_hw) return Changed;
    if (!update(Cx, initial.cx)) return WriteError;
    delay(1);
    for (unsigned i = 0;; ++i) {
        if (!read(Hw, value)) return ReadError;
        if (value & On) break;
        if (i == 200) return DomainTimeout;
        delay(10);
    }
    if (!read(Cx, value)) return ReadError;
    if (!(value & On) || (value & 0x00ffffff) != (Cold & ~1u)) return DomainLost;
    constexpr uint32_t branches[] = {Ahb, Vote};
    for (uint32_t off : branches) {
        if (!read(off, value)) return ReadError;
        if (value & ~(On | 1u)) return BranchState;
        if (!(value & 1) && !update(off, value)) return WriteError;
        delay(1);
        if (off == Ahb) {
            if (!read(Ahb, value)) return ReadError;
            if (value & ~1u) return BranchState; // BRANCH_HALT_DELAY may read 0
        }
    }
    for (unsigned i = 0;; ++i) {
        if (!read(Vote, value)) return ReadError;
        if (value == 1) break;
        if (i == 50) return VoteTimeout;
        delay(10);
    }
    // Recheck the whole path before the first SMMU access. The ordinary
    // inherited observer remains stricter on idle NoC branches.
    const auto *io = &bus.io;
    if (!ggp_read(io, &s, GGP_GCC, 4, &s.cfg) || !ggp_read(io, &s, GGP_GCC, 0x10, &s.memnoc) ||
        !ggp_read(io, &s, GGP_GCC, 0x18, &s.dvm)) return ReadError;
    if (!fabric(s)) return ClockMismatch;
    if (!ggp_read(io, &s, GGP_GPUCC, Cx, &s.cx) || !ggp_read(io, &s, GGP_GPUCC, Hw, &s.cx_hw)) return ReadError;
    if (!(s.cx_hw & On) || !(s.cx & On) || (s.cx & 0xffffff) != (Cold & ~1u)) return DomainLost;
    if (!ggp_read(io, &s, GGP_GPUCC, Ahb, &s.ahb) || !ggp_read(io, &s, GGP_GPUCC, Vote, &s.smmu_clock)) return ReadError;
    if ((s.ahb & ~1u) || s.smmu_clock != 1) return ClockMismatch;
    if (!ggp_read(io, &s, GGP_SMMU, 0, &s.scr0) || !ggp_read(io, &s, GGP_SMMU, 0x20, &s.id0) ||
        !ggp_read(io, &s, GGP_SMMU, 0x24, &s.id1) || !ggp_read(io, &s, GGP_SMMU, 0x28, &s.id2) ||
        !ggp_read(io, &s, GGP_SMMU, 0x48, &s.fault)) return GlobalRead;
    s.stage = GGP_OBSERVED;
    return s.id0 == 0x4c017e18 && s.id1 == 0x40000016 && s.id2 == 0x5511 && !s.fault ? Ready : GlobalMismatch;
}
} // namespace nx_gpu
