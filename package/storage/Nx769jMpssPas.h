// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pineapple qcom_q6v5_pas.c and mdt_loader.c. The two signatures are
// checked by PAS. The stage hashes and the final EFI map cannot replace it.
#pragma once
#include "Nx769jMpssHandoff.h"
#include "Nx769jMpssPlan.h"
#include "../../firmware/charger/owner/NxMpssRecord.h"

namespace nx_mpss {
enum class Command : unsigned { Init = 1, Setup = 2, Auth = 5, Shutdown = 6, Supported = 7 };
enum class Reply { Accepted, Rejected, Unknown };

// One serialized owner. A completed launch may discard its private source.
// Both low metadata slots and hardware votes stay pinned through shutdown.
class Session {
    bool attempted = false, uncertain = false, active = false;
    uint32_t contexts = 0;
    uint64_t low = 0;

    template<class Target>
    bool submit(Target &p, Command op, uint32_t id, uint64_t arg = 0, uint32_t length = 0) {
        if (uncertain || !p.owned()) return false;
        const auto result = p.call(op, id, arg, length);
        if (result == Reply::Unknown) uncertain = true;
        if (result != Reply::Accepted) return false;
        const unsigned bit = id == 38 ? 1u : 2u;
        if (op == Command::Init) contexts |= bit;
        if (op == Command::Shutdown) contexts &= ~bit;
        return true;
    }

    template<class Target>
    bool load(Target &p, const ImagePlan &image, const uint8_t *source, uint64_t metadata) {
        if (!submit(p, Command::Init, image.id, metadata) ||
            !submit(p, Command::Setup, image.id, image.base, image.span)) return false;
        // Only PT_LOAD ranges. Do not copy reserved padding, IPA or a DSM
        // region. The private stage already expanded BSS into zeroes.
        for (unsigned i = 0; i < image.count; ++i) {
            const Segment &s = image.loads[i];
            if (!p.owned() || !p.copy(image.base + s.offset, source + s.offset, s.size)) return false;
        }
        return true;
    }

public:
    bool pinned() const { return uncertain || contexts; }

    template<class Target>
    bool launch(Target &p, const volatile NX_MPSS_RECORD &record, const nx769j_mpss_workspace &w,
                const uint8_t *source, size_t bytes, Plan &plan) {
        if (attempted) return false;
        attempted = true;
        if (!source || !NxMpssUsable(&record) || p.generation() != record.Generation ||
            w.family != p.family() || !plan.prepare(w, bytes) || !p.owned()) return false;
        low = record.Metadata;
        if (!p.request(Request::Reserve, low) || !p.owned() || !p.supported() ||
            !p.owned() || !p.metadata(low, w.mdt[NxMpssDtb], plan.dtb.metadataBytes) ||
            !p.owned() || !p.metadata(low + 8192, w.mdt[NxMpssModem], plan.modem.metadataBytes))
            return false;
        if (!load(p, plan.dtb, source + (plan.dtb.base - plan.modem.base), low) ||
            !p.owned() || !p.request(Request::Power, low) ||
            !submit(p, Command::Auth, plan.dtb.id) ||
            !load(p, plan.modem, source, low + 8192) ||
            !submit(p, Command::Auth, plan.modem.id)) return false;
        active = true;
        return true;
    }

    template<class Target>
    bool stop(Target &p) {
        if (uncertain) return false;
        if (active && (!p.owned() || !p.request(Request::Stop, low))) {
            uncertain = true;
            return false;
        }
        active = false;
        if (((contexts & 2) && !submit(p, Command::Shutdown, 4)) ||
            ((contexts & 1) && !submit(p, Command::Shutdown, 38))) {
            uncertain = true;
            return false;
        }
        return true;
    }
};
} // namespace nx_mpss
