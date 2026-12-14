// SPDX-License-Identifier: BSD-2-Clause-Patent
// A750 stage-1 handoff for a stopped GMU. See docs/official-gmu-handoff.md.
#pragma once
#include "CxPrepare.h"
#include "GmuOwnership.h"
#include "GmuRuntime.h"

namespace nx_gpu { namespace gmu {

// Issued under the platform owner's lock. A scan cannot issue a lease.
struct Lease {
    uint64_t generation;
    unsigned sid, mask, slot, bank, asid;
};

// The owner serializes all accesses, including revocation, through retirement.
// exclusive covers the SID (including aliases), slot, bank, shared ASID and
// the wired, clean image. ready rechecks supervision, OPP and live CX/GR0.
// Offsets are relative to the GPU SMMU. TTBR accesses must be single 64-bit
// transfers. A failed store may have landed. Barrier orders MMIO to completion.
struct ContextIo {
    void *cookie;
    bool (*exclusive)(void *, const Lease &, const PrivateImage &);
    bool (*ready)(void *, ggp_report &);
    bool (*stopped)(void *);
    bool (*read32)(void *, uint32_t, uint32_t &);
    bool (*read64)(void *, uint32_t, uint64_t &);
    bool (*write32)(void *, uint32_t, uint32_t);
    bool (*write64)(void *, uint32_t, uint64_t);
    void (*barrier)(void *);
    void (*delay)(void *, unsigned);
};

enum class HandoffResult { Refused, Installed, Retired, RolledBack, Retained };

// One worker owns the allocation. Only takePrivate() transfers it back to
// the allocator. A failed fence after a store quarantines the entire image.
class Handoff {
    using Result = HandoffResult;
    enum class State { Empty, Private, Working, Installed, Retained };
    State state = State::Empty;
    PrivateImage *image = nullptr;
    ContextIo io = {};
    Lease lease = {};

    // Only these fields can change. Keep SCTLR zero throughout. Publish the
    // root last and clear it first. Never restore uninitialized CBAR bits.
    enum Index : unsigned { Actlr, Cba2r, Cbar, Tcr2, Tcr, Mair0, Mair1, Ttbr1, Ttbr0, Count };
    uint64_t expected[Count] = {};
    uint32_t cb() const { return ownership::Context + lease.bank * ownership::Stride; }
    uint32_t offset(unsigned i) const {
        if (i == Cba2r) return 0x1800 + 4 * lease.bank;
        if (i == Cbar) return 0x1000 + 4 * lease.bank;
        constexpr uint32_t relative[] = {4, 0, 0, 0x10, 0x30, 0x38, 0x3c, 0x28, 0x20};
        return cb() + relative[i];
    }
    bool read(unsigned i, uint64_t &value) const {
        if (i >= Ttbr1) return io.read64(io.cookie, offset(i), value);
        uint32_t v;
        if (!io.read32(io.cookie, offset(i), v)) return false;
        value = v;
        return true;
    }
    bool ready(ggp_report &s) const {
        s = {};
        return io.exclusive(io.cookie, lease, *image) && io.ready(io.cookie, s) &&
               ownership::supported(s) && fabric(s) && (s.cx_hw & On) && (s.cx & On) &&
               (s.cx & 0xffffff) == (Cold & ~1u) && !(s.ahb & ~1u) && s.smmu_clock == 1 &&
               io.stopped(io.cookie);
    }
    bool ready() const { ggp_report s; return ready(s); }

    // A software reservation can skip earlier empty slots and banks. Require
    // the whole cold snapshot, never substitute the first visible candidate.
    bool cold() const {
        ggp_report s;
        if (!ready(s)) return false;
        auto idle = [&](uint32_t off, uint32_t &v) {
            if (!io.read32(io.cookie, off, v)) return false;
            return v == (off >= ownership::Route && off < ownership::Context ? ownership::FaultRoute : 0);
        };
        ownership::Report report;
        uint32_t fsr, status;
        return ownership::inspect(s, idle, [&]() { return ready(); }, report) == ownership::Status::Idle &&
               io.read32(io.cookie, cb() + 0x58, fsr) && !fsr &&
               io.read32(io.cookie, cb() + 0x7f4, status) && !status;
    }
    bool matches() const {
        if (!cold()) return false;
        for (unsigned i = 0; i < Count; ++i) {
            uint64_t v;
            if (!read(i, v) || v != expected[i]) return false;
        }
        return ready();
    }
    // Invalidate the leased ASID only. The staged leaves are non-global.
    // An incomplete sync forbids further stores, including speculative cleanup.
    bool sync() const {
        if (!matches()) return false;
        const bool invalidated = io.write32(io.cookie, cb() + 0x610, lease.asid);
        io.barrier(io.cookie);
        if (!invalidated || !matches()) return false;
        const bool issued = io.write32(io.cookie, cb() + 0x7f0, UINT32_MAX);
        io.barrier(io.cookie);
        if (!issued) return false;
        for (unsigned i = 0; i < 100; ++i) {
            uint32_t v;
            if (!ready() || !io.read32(io.cookie, cb() + 0x7f4, v) || v > 1) return false;
            if (!v) {
                io.barrier(io.cookie);
                return matches();
            }
            if (i != 99) io.delay(io.cookie, 10);
        }
        return false;
    }
    Result retain() {
        state = State::Retained;
        return Result::Retained;
    }
    Result withdraw(Result success) {
        // An early config error can leave CBAR uninitialized. Do not issue
        // a stage-1 invalidate until the bank has received a tagged TTBR.
        const bool tagged = expected[Ttbr0] || expected[Ttbr1];
        for (unsigned i = Ttbr0; i >= Ttbr1; --i) {
            if (!expected[i]) continue;
            if (!matches()) return retain();
            const bool cleared = io.write64(io.cookie, offset(i), 0);
            io.barrier(io.cookie);
            if (!cleared) return retain();
            expected[i] = 0;
        }
        if (!(tagged ? sync() : matches())) return retain();
        state = State::Private;
        return success;
    }

public:
    constexpr Handoff() = default;
    Handoff(const Handoff &) = delete;
    Handoff &operator=(const Handoff &) = delete;
    bool empty() const { return state == State::Empty; }
    bool hold(PrivateImage &p) {
        if (!empty()) return false;
        image = &p;
        state = State::Private;
        return true;
    }
    PrivateImage *takePrivate() {
        if (state != State::Private) return nullptr;
        PrivateImage *p = image;
        image = nullptr;
        state = State::Empty;
        return p;
    }
    template<class Translate>
    bool verify(Firmware fw, Translate translate) {
        if (state != State::Private) return false;
        state = State::Working;
        const bool valid = verifyRuntime(fw, *image, translate);
        state = State::Private;
        return valid;
    }

    template<class Translate>
    Result install(Firmware fw, Translate translate, Lease l, ContextIo bus) {
        if (state == State::Retained) return Result::Retained;
        if (state != State::Private || !l.generation || l.sid != 5 || l.mask ||
            l.slot >= ownership::Streams || l.bank < 2 || l.bank >= ownership::Banks || l.asid != l.bank ||
            !bus.exclusive || !bus.ready || !bus.stopped || !bus.read32 || !bus.read64 ||
            !bus.write32 || !bus.write64 || !bus.barrier || !bus.delay) return Result::Refused;
        state = State::Working;
        io = bus;
        lease = l;
        auto refuse = [&]() { state = State::Private; return Result::Refused; };
        if (!ready() || !verifyRuntime(fw, *image, translate) || !cold()) return refuse();
        const Runtime &r = image->runtime;
        const uint64_t tag = uint64_t(l.asid) << 48;
        const uint64_t wanted[Count] = {0x32b, 1, 0x1f300, r.tcr2, r.tcr, r.mair0, 0, tag, tag | r.ttbr0Base};
        // Accept zeros or the exact disabled profile from an earlier retirement.
        for (unsigned i = 0; i < Count; ++i) {
            if (!read(i, expected[i]) || (expected[i] && (i >= Ttbr1 || expected[i] != wanted[i])))
                return refuse();
        }
        bool attempted = false;
        for (unsigned i = 0; i < Count; ++i) {
            if (expected[i] == wanted[i]) continue;
            if (!matches()) return attempted ? retain() : refuse();
            attempted = true;
            const bool ok = i >= Ttbr1 ? io.write64(io.cookie, offset(i), wanted[i]) :
                                         io.write32(io.cookie, offset(i), uint32_t(wanted[i]));
            io.barrier(io.cookie);
            uint64_t observed;
            if (!ready() || !read(i, observed)) return retain();
            // Roll back only a confirmed prefix. Never overwrite a third value.
            if (observed != wanted[i] && observed != expected[i]) return retain();
            expected[i] = observed;
            if (!ok || observed != wanted[i]) return withdraw(Result::RolledBack);
        }
        if (!sync()) return retain();
        state = State::Installed;
        return Result::Installed;
    }
    Result retire() {
        if (state == State::Retained) return Result::Retained;
        if (state != State::Installed) return Result::Refused;
        state = State::Working;
        return withdraw(Result::Retired);
    }
};

}} // namespace nx_gpu::gmu
