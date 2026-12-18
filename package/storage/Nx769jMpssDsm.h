// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J cold MPSS start. See msm-kernel qcom_q6v5_pas.c,
// qcom_scm.c and qcom_scm-smc.c. This is independent of PAS authentication.
#pragma once
#include "../baseband/Nx769jBaseband.h"
#include "../../firmware/charger/owner/NxMpssRecord.h"
#if defined(KERNEL)
#include <IOKit/IOLib.h>
#endif

namespace nx_mpss {
// One serialized worker. The owner pins the record, grant and mappings.
// owns attests exclusive SCM, metadata and all three VMID transitions. It
// must validate the exact 4 KiB physical/virtual mapping, coherence and
// secure visibility, including any required QTEE shared-memory bridge.
// initialHlos must independently attest sole HLOS ownership of all three
// ranges. quiesced excludes MPSS access during transitions and recovery.
// A positive check covers the following store or call. No check may be
// derived solely from EFI reservations, the kernel map or a boot flag.
struct DsmGrant {
    void *context;
    uint64_t generation, metadata, physical;
    volatile uint32_t *page;
    bool (*owns)(void *, uint64_t);
    bool (*initialHlos)(void *, uint64_t);
    bool (*quiesced)(void *, uint64_t);
};

class Dsm {
    enum class Result { Accepted, Rejected, Unknown };
    enum : uint32_t {
        Info = 0x42000601, Assign = 0x42000c16, Query = 0x02000c16,
        // QCOM_SCM_ARGS(7, RO, VAL, RO, VAL, RO, VAL, VAL).
        Types = 0x1117, Hlos = 3, Msa = 15, ReadWrite = 6,
        Map = 64, Destination = 128, Extended = 192, Words = 256 / 4
    };

    DsmGrant grant{};
    const volatile NX_MPSS_RECORD *record = nullptr;
    unsigned assigned = 0;
    bool attempted = false, ambiguous = false, frozen = false;

    static void barrier() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb sy" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    bool sameBoot() const {
        return NxMpssUsable(record) && record->Generation == grant.generation &&
               record->Metadata == grant.metadata;
    }
    bool live() const {
        return sameBoot() && grant.owns(grant.context, grant.generation) &&
               grant.quiesced(grant.context, grant.generation) && sameBoot();
    }

    bool matches(const uint32_t *words) const {
        for (unsigned i = 0; i < Words; ++i)
            if (grant.page[i] != words[i]) return false;
        return true;
    }

    // A query uses no shared memory. For assignment, x2..x4 hold the
    // first three arguments. x5 points at args 3..9, seven LE64 entries.
    Result invoke(const uint32_t *words) {
#if defined(KERNEL) && (defined(__aarch64__) || defined(__arm64__))
        const uint64_t fn = words ? Assign : Info;
        const uint64_t pa = grant.physical;
        uint64_t first = fn, cookie = 0;
        unsigned busy = 0;
        for (unsigned i = 0; i < 128; ++i) {
            if (!live() || (words && !matches(words))) return Result::Unknown;
            barrier();
            register uint64_t x0 asm("x0") = first, x1 asm("x1") = words ? uint64_t(Types) : 1ull;
            register uint64_t x2 asm("x2") = words ? pa + Map : uint64_t(Query);
            register uint64_t x3 asm("x3") = words ? 16 : 0, x4 asm("x4") = words ? pa : 0;
            register uint64_t x5 asm("x5") = words ? pa + Extended : 0;
            register uint64_t x6 asm("x6") = cookie, x7 asm("x7") = 0;
            __asm__ volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3),
                             "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
                             :: "x8","x9","x10","x11","x12","x13","x14","x15","x16","x17","memory","cc");
            barrier();
            if (x0 == 1) {
                first = 1;
                cookie = x6;
                continue;
            }
            if (int64_t(x0) == -12 && busy++ < 3) {
                first = fn;
                cookie = 0;
                IOSleep(30);
                continue;
            }
            // Unhandled wait queues, interrupted exchanges and transport
            // errors cannot establish ownership. Never infer partial success.
            if (x0 || !live() || (words && !matches(words))) return Result::Unknown;
            return x1 == (words ? 0u : 1u) ? Result::Accepted : Result::Rejected;
        }
#else
        (void)words;
#endif
        return Result::Unknown;
    }

    bool transfer(unsigned index, bool toModem) {
        const auto &c = nx769j_baseband_sm8650;
        const auto &range = index == 0 ? c.dsm1 : index == 1 ? c.dsm2 : c.qlink_log;
        // The contract pins DSM1, DSM2 and QLink. The public API accepts
        // neither caller-selected address ranges nor arbitrary VMIDs.
        if (index >= 3 || !nx769j_baseband_contract_valid(&c) || !live()) {
            if (assigned) frozen = true;
            return false;
        }
        uint32_t words[Words]{};
        words[0] = toModem ? Hlos : Msa; // One LE32 VMID, not a bitmask.
        words[Map / 4] = uint32_t(range.base);
        words[Map / 4 + 2] = uint32_t(range.size);
        words[Destination / 4] = toModem ? Msa : Hlos;
        words[Destination / 4 + 1] = ReadWrite;
        words[Extended / 4] = 4; // sizeof(source VMID)
        words[Extended / 4 + 2] = uint32_t(grant.physical + Destination);
        words[Extended / 4 + 4] = 24; // sizeof(qcom_scm_current_perm_info)
        for (unsigned i = 0; i < Words; ++i) {
            if (!live()) {
                if (assigned) frozen = true;
                return false;
            }
            grant.page[i] = words[i];
        }
        barrier();
        const Result reply = invoke(words);
        if (reply == Result::Unknown) ambiguous = true;
        if (reply != Result::Accepted) return false;
        if (toModem) assigned |= 1u << index;
        else assigned &= ~(1u << index);
        return true;
    }

public:
    Dsm() = default;
    Dsm(const Dsm &) = delete;
    Dsm &operator=(const Dsm &) = delete;

    // mask counts confirmed grants only. On an uncertain reply the last
    // operation may also have taken effect. Keep every resource pinned.
    bool pinned() const { return ambiguous || assigned != 0; }
    bool uncertain() const { return ambiguous; }
    unsigned mask() const { return assigned; }

    bool assign(const DsmGrant &g, const volatile NX_MPSS_RECORD &box) {
        if (attempted) return false;
        attempted = true;
        if (NX_MPSS_SCRATCH != 0x5000 || !g.generation || !g.owns || !g.initialHlos ||
            !g.quiesced || !g.page || (reinterpret_cast<uintptr_t>(g.page) & 4095) ||
            !NxMpssLowPages(g.metadata) || g.physical != g.metadata + 0x4000 ||
            !nx769j_baseband_contract_valid(&nx769j_baseband_sm8650)) return false;
        grant = g;
        record = &box;
        if (!live() || !g.initialHlos(g.context, g.generation) || !live()) return false;
        const Result support = invoke(nullptr);
        if (support == Result::Unknown) ambiguous = true;
        if (support != Result::Accepted) return false;
        for (unsigned i = 0; i < 3; ++i) {
            if (transfer(i, true)) continue;
            if (!ambiguous) (void)reclaim();
            return false;
        }
        return true;
    }

    // Only after PAS shutdown, or during a known failed cold assignment.
    // Stop at the first failed reverse transfer. No replay on uncertain state.
    bool reclaim() {
        if (ambiguous || frozen) return false;
        for (unsigned i = 3; i-- > 0;) {
            if ((assigned & (1u << i)) && !transfer(i, false)) {
                frozen = true;
                return false;
            }
        }
        return true;
    }
};
} // namespace nx_mpss
