// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP read-only inventory. See docs/official-adsp.md for provenance.
#pragma once
#include "HoujiSmemSurvey.h"
#include "../transport/Smp2p.h"
#include "../transport/Glink.h"

namespace nx769j_power {
constexpr uint64_t SmemBase = 0x81d00000;
constexpr uint32_t SmemSize = 0x200000;

// Borrow only the board window. The sparse reader checks each word and its
// budget before calling read(). A cursor load precedes any FIFO access.
struct SmemWindow {
    const volatile uint32_t *base;
    size_t bytes;

    bool valid() const {
        return base && !(reinterpret_cast<uintptr_t>(base) & 3) && bytes == SmemSize;
    }

    static int read(void *ctx, uint32_t off, uint32_t *value) {
        *value = static_cast<SmemWindow *>(ctx)->base[off / 4];
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dmb oshld" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
#endif
        return 1;
    }

    HoujiSmemReader reader(uint32_t limit = 8192) {
        return {valid() ? read : nullptr, this, SmemSize, 0, limit, 0, 0};
    }
};

// QcomChargerDxeLA can publish a 32-byte global record. A snapshot
// cannot establish present charging state or authorize a frequency change.
struct BootBattery {
    static constexpr uint32_t MaxReads = 2048;
    int mv[3], soc[3];
    uint32_t globalOffset;
    HoujiSmemWalk headers;
    const char *reason;

    int fail(int rc, const char *detail) {
        reason = detail;
        return rc;
    }

    int smemError(int rc, const char *invalid) {
        switch (rc) {
        case HoujiSmemNoTable: return fail(rc, "toc-invalid");
        case HoujiSmemReadFailed: return fail(rc, "read-failed");
        case HoujiSmemChanged: return fail(rc, "smem-changed");
        case HoujiSmemBudget: return fail(rc, "read-budget");
        default: return fail(rc, invalid);
        }
    }

    int scan(HoujiSmemReader &r) {
        *this = {};
        if (r.size > SmemSize) return fail(HoujiSmemInvalid, "smem-size");
        if (r.limit > MaxReads) r.limit = MaxReads;
        HoujiSmemPart part = {};
        constexpr uint16_t global = 0xfffe; // QCOM_SMEM_HOST_GLOBAL in sheng
        int rc = houji_smem_partition_ro(&r, global, global, &part);
        if (rc == HoujiSmemMissing) return fail(rc, "global-missing");
        if (rc) return smemError(rc, "global-invalid");
        globalOffset = part.offset;
        uint32_t off, size;
        rc = houji_smem_walk_ro(&r, &part, 81, &off, &size, &headers);
        if (rc == HoujiSmemMissing) {
            // A concurrent allocation must not look like a missing boot record.
            rc = houji_smem_same_header(&r, &part);
            if (rc) return smemError(rc, "global-invalid");
            return fail(HoujiSmemMissing, "item81-missing");
        }
        if (rc) return smemError(rc, "items-invalid");
        if (size != 32) return fail(HoujiSmemInvalid, "item81-size");
        uint32_t words[7]; // Leave the firmware flag at +0x1c unread.
        for (unsigned pass = 0; pass < 2; ++pass) {
            for (unsigned i = 0; i < 7; ++i) {
                uint32_t word;
                if (!houji_smem_read(&r, off + 4 * i, &word)) return smemError(r.error, "item81-read");
                if (pass && word != words[i]) return fail(HoujiSmemChanged, "item81-changed");
                if (!i && word != 1) return fail(HoujiSmemInvalid, "item81-version");
                words[i] = word;
            }
        }
        rc = houji_smem_same_header(&r, &part);
        if (rc) return smemError(rc, "global-invalid");
        const auto validMv = [](uint32_t v) { return v > 0 && v <= 12000; };
        if (!validMv(words[1]) && !validMv(words[3]) && !validMv(words[5]))
            return fail(HoujiSmemMissing, "item81-no-voltage");
        for (unsigned i = 0; i < 3; ++i) {
            uint32_t v = words[1 + 2 * i], q = words[2 + 2 * i];
            mv[i] = validMv(v) ? int(v) : -1;
            soc[i] = q <= 100 && mv[i] > 0 ? int(q) : -1;
        }
        return HoujiSmemOk;
    }
};

struct Survey {
    enum Item : unsigned { In, Out, Desc, Tx, Rx, Count };
    uint32_t offsets[Count], sizes[Count], present, valid, slave;
    HoujiSmemPart part;
    bool hasSlave;
    GlinkCursors cursors;
    uint32_t inbound[Smp2p::ItemBytes / 4];

    // AP and DSP share these words. Never combine changing cursors or
    // slave flags with data from another observation.
    static int stable(HoujiSmemReader &r, uint32_t at, uint32_t *words, unsigned count) {
        for (unsigned pass = 0; pass < 2; ++pass) {
            for (unsigned i = 0; i < count; ++i) {
                uint32_t word;
                if (!houji_smem_read(&r, at + 4 * i, &word)) return r.error;
                if (pass && words[i] != word) return HoujiSmemChanged;
                words[i] = word;
            }
        }
        return HoujiSmemOk;
    }

    const uint8_t *incoming() const {
        return (valid & 1) ? reinterpret_cast<const uint8_t *>(inbound) : nullptr;
    }

    Smp2p::Event observe(Smp2p &link) const {
        return link.observe(incoming(), sizeof(inbound));
    }

    // Metadata only. Cached items remain visible to diagnostics. The FIFO
    // adapter has no cache maintenance contract for them.
    bool uncached(Item item) const {
        return (valid & (1u << item)) && !(offsets[item] & 7) &&
               offsets[item] >= part.offset + 32 && offsets[item] < part.offset + part.uncached &&
               sizes[item] <= part.offset + part.uncached - offsets[item];
    }

    bool txLayout() const {
        return uncached(Desc) && sizes[Desc] == 32 && uncached(Tx) && sizes[Tx] == 0x4000 &&
               cursors.txValid(sizes[Tx]);
    }

    // A pre-start sample has no DSP item or RX FIFO. An empty ring with
    // nonzero cursors still proves traffic outside this AP generation.
    bool coldTx(bool published) const {
        const unsigned expected = (1u << Desc) | (1u << Tx) | (published ? 1u << Out : 0);
        return present == expected && valid == expected && !hasSlave && txLayout() &&
               !cursors.txHead && !cursors.txTail && !cursors.rxHead && !cursors.rxTail &&
               (!published || (uncached(Out) && sizes[Out] == Smp2p::ItemBytes));
    }

    bool fifoLayout() const {
        return txLayout() && uncached(Rx) && cursors.rxValid(sizes[Rx]);
    }

    int scan(HoujiSmemReader &r) {
        *this = {};
        if (r.size > SmemSize) return HoujiSmemInvalid;
        Survey result = {};
        int rc = houji_smem_partition_ro(&r, 0, 2, &result.part);
        if (rc) return rc;
        constexpr uint16_t ids[] = {443, 429, 478, 479, 480};
        constexpr uint32_t minimum[] = {Smp2p::ItemBytes, Smp2p::ItemBytes, 32, 0x4000, 32};
        for (unsigned i = 0; i < Count; ++i) {
            auto &off = result.offsets[i];
            rc = houji_smem_item_ro(&r, &result.part, ids[i], &off, &result.sizes[i]);
            if (rc == HoujiSmemMissing) continue;
            if (rc) return rc;
            result.present |= 1u << i;
            if (result.sizes[i] < minimum[i]) continue;
            if (i == In) {
                rc = stable(r, off, result.inbound, Smp2p::ItemBytes / 4);
                if (rc) return rc;
                Smp2p check;
                const auto event = check.observe(reinterpret_cast<const uint8_t *>(result.inbound), sizeof(result.inbound));
                if (!event.valid) continue;
                result.hasSlave = event.hasSlave;
                result.slave = event.value;
            } else if (i == Desc) {
                uint32_t words[4];
                rc = stable(r, off, words, 4);
                if (rc) return rc;
                result.cursors = {words[0], words[1], words[2], words[3]};
            }
            result.valid |= 1u << i;
        }
        rc = houji_smem_same_header(&r, &result.part);
        if (!rc) *this = result;
        return rc;
    }
};
} // namespace nx769j_power
