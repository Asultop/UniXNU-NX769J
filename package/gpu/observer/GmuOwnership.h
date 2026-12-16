// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8650 geometry from NX769J RAM26 and houji-lonzzi GpuBusProbe.h.
// A stable snapshot does not grant a lease. Never write a route or context.
#pragma once
#include "GpuPowerObserve.h"

namespace nx_gpu { namespace ownership {
constexpr unsigned Streams = 24, Banks = 22;
constexpr uint32_t Smr = 0x800, Route = 0xc00, Context = 0x20000, Stride = 0x1000;
constexpr uint32_t FaultRoute = 2u << 16;
constexpr unsigned None = 0xff;
static_assert(Context + Banks * Stride <= 0x40000, "KGSL SMMU window");

inline bool allowed(uint32_t off) {
    if (off & 3) return false;
    return (off >= Smr && off < Smr + Streams * 4) ||
           (off >= Route && off < Route + Streams * 4) ||
           (off >= Context && off < Context + Banks * Stride && !(off & (Stride - 1)));
}

struct Snapshot {
    uint32_t smr[Streams], route[Streams], control[Banks];
};
struct Report {
    uint32_t reads, last, valid, nonfault, matches, active;
    unsigned slot, bank;
    uint32_t controls[Banks - 2]; // Stable, inactive GMU candidates only.
    uint32_t retainedSmr, smrAll, smrAny, retainedCb, cbAll, cbAny;
};
enum class Status : unsigned { Idle, Geometry, Read, Changed, Busy, Unavailable };

// Only the non-EXIDS configuration observed on this board is understood.
// Use the reported stream width. A masked match can already cover SID 5.
inline bool supported(const ggp_report &s) {
    return s.stage == GGP_OBSERVED && (s.valid_fields & 0x1f7f) == 0x1f7f && !s.io_error &&
           s.scr0 == 0x2f0406 && s.id0 == 0x4c017e18 && s.id1 == 0x40000016 &&
           s.id2 == 0x5511 && !s.fault;
}

template<class Read, class Ready>
Status inspect(const ggp_report &s, Read read, Ready ready, Report &out) {
    out = {};
    out.slot = out.bank = None;
    if (!supported(s)) return Status::Geometry;
    Snapshot first = {};
    for (unsigned pass = 0; pass < 2; ++pass) {
        Status error = Status::Read;
        auto verify = [&](uint32_t off, uint32_t &saved) {
            uint32_t value;
            out.last = off;
            ++out.reads;
            if (!read(off, value) || value == UINT32_MAX) return false;
            if (pass && value != saved) { error = Status::Changed; return false; }
            saved = value;
            return true;
        };
        if (!ready()) return Status::Unavailable;
        for (unsigned i = 0; i < Streams; ++i) {
            if (!verify(Smr + 4 * i, first.smr[i]) || !verify(Route + 4 * i, first.route[i])) return error;
        }
        if (!ready()) return Status::Unavailable;
        for (unsigned i = 0; i < Banks; ++i)
            if (!verify(Context + Stride * i, first.control[i])) return error;
    }
    if (!ready()) return Status::Unavailable;
    const uint32_t sidMask = (1u << ((s.id0 >> 9) & 15)) - 1;
    for (unsigned i = 0; i < Streams; ++i) {
        const uint32_t m = first.smr[i];
        if (m & (1u << 31)) {
            out.valid |= 1u << i;
            if (!((m ^ 5u) & ~(m >> 16) & sidMask)) out.matches |= 1u << i;
        }
        // Even an invalid stream with retained non-default attributes blocks
        // the cold path. A fault route alone does not imply an unused slot.
        if (first.route[i] != FaultRoute) out.nonfault |= 1u << i;
    }
    for (unsigned i = 0; i < Banks; ++i)
        if (first.control[i] & 1) out.active |= 1u << i;
    if (out.valid || out.nonfault || out.active) return Status::Busy;
    // Only summarize a stable, inactive snapshot. Common bits distinguish
    // a uniform nonzero reset value from unrelated retained state. Neither
    // means the controls may be overwritten. CB0/1 are graphics-only.
    out.smrAll = out.cbAll = UINT32_MAX;
    for (unsigned i = 0; i < Streams; ++i) {
        if (first.smr[i]) out.retainedSmr |= 1u << i;
        out.smrAll &= first.smr[i];
        out.smrAny |= first.smr[i];
    }
    for (unsigned i = 2; i < Banks; ++i) {
        out.controls[i - 2] = first.control[i];
        if (first.control[i]) out.retainedCb |= 1u << i;
        out.cbAll &= first.control[i];
        out.cbAny |= first.control[i];
    }
    // Match KGSL's allocation order. CB0 and CB1 belong to graphics. Do
    // not nominate a disabled context with retained control bits.
    unsigned slot = 0, bank = 2;
    while (slot < Streams && (out.retainedSmr & (1u << slot))) ++slot;
    while (bank < Banks && (out.retainedCb & (1u << bank))) ++bank;
    if (slot == Streams || bank == Banks) return Status::Busy;
    out.slot = slot;
    out.bank = bank;
    return Status::Idle;
}
}} // namespace nx_gpu::ownership
