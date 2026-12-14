// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP read-only inventory. See docs/official-adsp.md for provenance.
#pragma once
#include "HoujiSmemSurvey.h"

namespace nx769j_power {
constexpr uint64_t SmemBase = 0x81d00000;
constexpr uint32_t SmemSize = 0x200000;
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
    uint32_t sizes[5], present, valid, slave;
    bool hasSlave;

    int inbound(HoujiSmemReader &r, uint32_t at) {
        // Only query the ADSP-owned SMP2P header and slave-kernel state.
        uint32_t head[4];
        for (unsigned i = 0; i < 4; ++i)
            if (!houji_smem_read(&r, at + 4 * i, &head[i])) return r.error;
        unsigned total = head[3] & 0xffff, used = head[3] >> 16;
        if (head[0] != 0x504d5324 || (head[1] & 255) != 1 || head[2] != 2 ||
            !total || total > 16 || used > total) return HoujiSmemInvalid;
        for (unsigned i = 0; i < used; ++i) {
            constexpr char name[16] = "slave-kernel";
            uint32_t off = at + 20 + i * 20;
            bool match = true;
            for (unsigned j = 0; j < 4; ++j) {
                uint32_t word;
                if (!houji_smem_read(&r, off + j * 4, &word)) return r.error;
                for (unsigned k = 0; k < 4 && j * 4 + k < 13; ++k)
                    if (uint8_t(word >> (8 * k)) != name[j * 4 + k]) match = false;
            }
            if (match) {
                if (hasSlave) return HoujiSmemInvalid;
                if (!houji_smem_read(&r, off + 16, &slave)) return r.error;
                hasSlave = true;
            }
        }
        for (unsigned i = 0; i < 4; ++i) {
            uint32_t again;
            if (!houji_smem_read(&r, at + 4 * i, &again)) return r.error;
            if (again != head[i]) return HoujiSmemChanged;
        }
        return HoujiSmemOk;
    }

    int scan(HoujiSmemReader &r) {
        *this = {};
        HoujiSmemPart part = {};
        int rc = houji_smem_partition_ro(&r, 0, 2, &part);
        if (rc) return rc;
        constexpr uint16_t ids[] = {443, 429, 478, 479, 480};
        constexpr uint32_t minimum[] = {340, 340, 32, 0x4000, 0x4000};
        Survey result = {};
        for (unsigned i = 0; i < 5; ++i) {
            uint32_t off = 0;
            rc = houji_smem_item_ro(&r, &part, ids[i], &off, &result.sizes[i]);
            if (rc == HoujiSmemMissing) continue;
            if (rc) return rc;
            result.present |= 1u << i;
            if (result.sizes[i] < minimum[i]) continue;
            if (!i && (rc = result.inbound(r, off))) {
                if (rc != HoujiSmemInvalid) return rc;
                result.hasSlave = false;
                result.slave = 0;
                continue;
            }
            result.valid |= 1u << i;
        }
        rc = houji_smem_same_header(&r, &part);
        if (!rc) *this = result;
        return rc;
    }
};
} // namespace nx769j_power
