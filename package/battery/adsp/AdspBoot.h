// SPDX-License-Identifier: BSD-2-Clause-Patent
// Cold launch order from both NX769J vendor_boot images, not the attach path.
#pragma once
#include "FirmwarePair.h"
#include "AdspLoadState.h"

namespace nx769j_power {
// One serialized owner. PAS is the platform's signed peripheral loader.
// Require capability, bandwidth and cold ownership before changing DSP RAM.
class AdspBoot {
public:
    enum Result : unsigned { Ready, Refused, DtbLoad, Request, Proxy, DtbAuth, DspLoad,
                             DspAuth, NoReady, Uncertain, ReleaseFailed };
    enum Op : unsigned { Init = 1, Setup = 2, Auth = 5, Shutdown = 6 };
    enum Reply : unsigned { Accepted, Rejected, Unknown };
    enum Peer : unsigned { Waiting, Started, HandedOver, Fault };
    static constexpr unsigned Dtb = 36, Dsp = 1, ConfigSpan = 0xe000;
    unsigned pinned = 0;
    bool running = false, handedOver = false;

    // Keep the work space off the kernel stack. Parse both pinned MDTs
    // before requesting either reservation. No writes into alignment gaps.
    bool inspect(const FirmwarePair &pair, uint64_t base, uint64_t bytes) {
        return pair.valid(base, bytes) &&
               nx_adsp_parse("adsp_dtb", pair.dtb.bytes, NxAdspDtbHeaderBytes, &config) == NxAdspOk &&
               nx_adsp_matches_family(&config, pair.family) &&
               nx_adsp_parse("adsp", pair.dsp.bytes, NxAdspHeaderBytes, &firmware) == NxAdspOk &&
               nx_adsp_matches_family(&firmware, pair.family) &&
               eligible(config, NX_ADSP_DTB_BASE, ConfigSpan) && eligible(firmware, NX_ADSP_BASE, NX_ADSP_SIZE);
    }

    template<class Platform>
    Result start(Platform &p, const FirmwarePair &pair, uint64_t base, uint64_t bytes) {
        if (attempted) return Refused;
        attempted = true;
        if (!inspect(pair, base, bytes) || !p.coldOwner() || !p.supply() || !p.bandwidth()) return Refused;
        if (!load(p, Dtb, config, pair.dtb, pair)) return abort(p, DtbLoad);
        if (!p.prepareQ6() || !p.supply() || !p.request(true)) return abort(p, Request);
        requested = true;
        if (!p.supply() || !p.raise()) return abort(p, Proxy);
        if (!p.supply() || !submit(p, Auth, Dtb)) return abort(p, DtbAuth);
        if (!load(p, Dsp, firmware, pair.dsp, pair)) return abort(p, DspLoad);
        if (!p.supply() || !p.publish() || !submit(p, Auth, Dsp)) return abort(p, DspAuth);
        running = true;
        // No forced shutdown of a possibly running peer. A timeout retains
        // metadata and proxies until a verified stop or a hardware reset.
        const auto peer = p.service();
        if (peer != Started && peer != HandedOver) return NoReady;
        pinned = 0;
        p.dropScm();
        handedOver = peer == HandedOver;
        if (handedOver && !p.releaseProxies()) return ReleaseFailed;
        return Ready;
    }
private:
    NxAdspPlan config{}, firmware{};
    bool attempted = false, uncertain = false, requested = false;
    static constexpr unsigned bit(unsigned pas) { return pas == Dtb ? 1u : 2u; }
    static bool eligible(const NxAdspPlan &plan, unsigned base, unsigned span) {
        if (plan.items[1].address != base || ((plan.image_end - base + 4095u) & ~4095u) != span) return false;
        for (unsigned i = 1; i <= plan.last_load_program; ++i)
            if (!(plan.items[i].flags & (1u << 27))) return false;
        return true;
    }
    template<class Platform>
    bool submit(Platform &p, Op op, unsigned id, uint64_t a = 0, uint64_t b = 0) {
        const auto result = p.pas(op, id, a, b);
        uncertain = result == Unknown;
        if (op == Init && result != Rejected) pinned |= bit(id);
        if (op == Shutdown && result == Accepted) pinned &= ~bit(id);
        return result == Accepted;
    }
    template<class Platform>
    bool load(Platform &p, unsigned id, const NxAdspPlan &plan,
              FirmwarePair::Metadata mdt, const FirmwarePair &pair) {
        if (!p.supply() || !submit(p, Init, id, mdt.physical) ||
            !submit(p, Setup, id, plan.base, id == Dtb ? ConfigSpan : NX_ADSP_SIZE)) return false;
        for (unsigned i = 1; i <= plan.last_load_program; ++i) {
            const auto &item = plan.items[i];
            if (!p.supply() || !p.place(id, item.address, pair.image + (item.address - NX_ADSP_DTB_BASE),
                                        item.memory_size)) return false;
        }
        return true;
    }
    template<class Platform>
    Result abort(Platform &p, Result reason) {
        if (uncertain || ((pinned & 2) && !submit(p, Shutdown, Dsp)) ||
            ((pinned & 1) && !submit(p, Shutdown, Dtb))) return Uncertain;
        p.dropScm();
        if (!p.releaseProxies()) return ReleaseFailed;
        if (requested && !p.request(false)) return ReleaseFailed;
        return reason;
    }
};
} // namespace nx769j_power
