// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pineapple MPSS cold boot. qcom_q6v5_pas.c and the NX769J resource table.
#pragma once
#include "Nx769jMpssHandoff.h"
#include "Nx769jMpssDsm.h"
#include "Nx769jMpssTcs.h"
#include "../battery/adsp/AdspLoadState.h"
#include "../battery/adsp/AdspBandwidth.h"

namespace nx_mpss {
// Platform evidence for one boot. Pin AP/MPSS, DRV2 IRQ routing, the active
// HLOS requests, AOSS and both PAS contexts until release. The dsm.owns
// predicate must remain valid while MPSS is running. Only quiesced changes.
struct PowerGrant {
    DsmGrant dsm;
    unsigned family;
    nx769j_power::AdspBcm::State bcm;
    // Ordered xo.lvl, cx.lvl and mss.lvl. Source must be the exclusive
    // AP writer's active history, never a DRV2 READ or regulator minimum.
    nx769j_power::AdspBcm::Record arc[3];
    bool (*supply)(void *, uint64_t);
    bool (*release)(void *, uint64_t);
};
bool install(const PowerGrant &grant);

struct ModemResources {
    using A = nx769j_power::AdspBandwidth;
    using B = nx769j_power::AdspBcm;
    static constexpr unsigned order[] = {A::MC0, A::SH1, A::SH0, A::SN3, A::SN0, A::CE0, A::ACV};
    static constexpr uint32_t addr[] = {0x300d0, 0x30000, 0x30060};
    static constexpr unsigned highest[] = {3, 9, 6}, requested[] = {3, 7, 6};
    static bool history(const PowerGrant &g) {
        for (unsigned i : order) if (!g.bcm.rows[i].supported(i)) return false;
        for (unsigned i = 0; i < 3; ++i)
            if (g.arc[i].address != addr[i] || g.arc[i].source != B::Source::OwnedActive ||
                g.arc[i].data > highest[i]) return false;
        return true;
    }
    // Verify all on-wire geometry against both ARC layouts in the Official
    // and HyperOS4 AOP images. The regulator called mx in remoteproc is MSS.
    static bool identify(const volatile uint32_t *words) {
        constexpr char names[3][9] = {"xo.lvl", "cx.lvl", "mss.lvl"};
        constexpr uint16_t levels[3][10] = {
            {0, 32, 80, 128}, {0, 16, 64, 128, 192, 256, 320, 384, 416, 480},
            {0, 56, 64, 128, 192, 256, 320}
        };
        for (unsigned i = 0; i < 3; ++i) {
            nx769j_power::CmdDb db{words, 0};
            nx769j_power::Resource r{};
            if (!db.find(names[i], 3, r) || r.address != addr[i] || r.count != highest[i] + 1) return false;
            for (unsigned j = 0; j < r.count; ++j) if (r.levels[j] != levels[i][j]) return false;
        }
        for (unsigned id : order) {
            const auto &e = A::entries[id];
            nx769j_power::CmdDb db{words, 0};
            nx769j_power::Resource r{};
            nx769j_power::BcmAux aux{};
            if (!db.find(e.name, 5, r, &aux) || r.address != e.address || aux.unit != e.unit ||
                aux.width != e.width || aux.vcd != e.vcd) return false;
        }
        return true;
    }
};

// The worker serializes all actions. No shared DRV2 mutex is held across
// an SMC, an AOP wait or a sleep. A failed trigger retains ownership.
template<class Io, class Memory = Dsm>
class Power : private ModemResources {
    enum class Phase { Idle, Reserved, Powered, Ready, Handed, Stopping, Retired };
    Phase phase = Phase::Idle;
    PowerGrant grant{};
    const volatile NX_MPSS_RECORD *box = nullptr;
    Memory memory{};
    nx769j_power::AdspLoadState load{};
    unsigned working = 0;
    Io bus{};
    bool locked = false, crypto = false, rproc = false, aop = false, uncertain = false;
    unsigned raised = 0;

    bool submit(const TcsWord *words, unsigned count) {
        if (!count) return live();
        if (!live()) return false;
        const auto reply = bus.submit(words, count);
        if (reply == TcsResult::Unknown || !live()) uncertain = true;
        return !uncertain && reply == TcsResult::Done;
    }
    // The MPSS rproc path starts at llcc_mc, unlike ADSP's LPASS path.
    // Its MC0 and ACV requests survive withdrawal of the crypto path.
    uint32_t vote(unsigned id, bool scm, bool modem) const {
        const uint32_t prior = grant.bcm.rows[id].data & ~B::Commit;
        if (!scm && !(modem && (id == A::MC0 || id == A::ACV))) return prior;
        if (id == A::SH1 || id == A::ACV) return prior | B::Valid | 1;
        return B::Valid | B::Payload;
    }
    bool bandwidth(bool scm, bool modem) {
        TcsWord words[7]{};
        unsigned count = 0, last = ~0u;
        for (unsigned id : order) {
            const auto &e = A::entries[id];
            const uint32_t next = vote(id, scm, modem);
            if (next == vote(id, crypto, rproc)) continue;
            if (count && last == e.vcd) {
                words[count - 1].data &= ~B::Commit;
                words[count - 1].wait = 0;
            }
            words[count++] = {e.address, next | B::Commit, 1};
            last = e.vcd;
        }
        if (!submit(words, count)) return false;
        crypto = scm;
        rproc = modem;
        return true;
    }
    bool rail(unsigned i, bool take) {
        const auto prior = grant.arc[i].data;
        if (prior >= requested[i]) return true;
        const TcsWord one{addr[i], take ? requested[i] : prior, 1};
        return submit(&one, 1);
    }
    bool drop() {
        while (raised) {
            if (!rail(raised - 1, false)) return false;
            --raised;
        }
        return !rproc || bandwidth(crypto, false);
    }
    bool signal(bool on) {
        if (!live() || load.sendModem(bus, on) != nx769j_power::AdspLoadState::Ack || !live()) {
            uncertain = true;
            return false;
        }
        aop = on;
        return true;
    }
    bool supply() const {
        return live() && grant.supply(grant.dsm.context, grant.dsm.generation) && live();
    }
    bool activate() {
        if (!supply() || !bandwidth(false, false)) return false;
        if (!memory.assign(grant.dsm, *box)) {
            if (memory.pinned()) uncertain = true;
            return false;
        }
        if (!supply() || !bandwidth(false, true) || !signal(true)) return false;
        while (raised < 3) {
            if (!supply() || !rail(raised, true)) return false;
            ++raised;
        }
        if (!supply() || !bandwidth(true, true)) return false;
        phase = Phase::Powered;
        return true;
    }
public:
    bool live() const {
        const auto &g = grant.dsm;
        return locked && !uncertain && phase != Phase::Retired && NxMpssUsable(box) &&
            box->Generation == g.generation && box->Metadata == g.metadata &&
            g.owns(g.context, g.generation);
    }
    bool attach(const PowerGrant &g, const volatile NX_MPSS_RECORD &record) {
        const auto &m = g.dsm;
        if (locked || phase != Phase::Idle || !g.supply || !g.release ||
            (g.family != 1 && g.family != 2) || !m.owns || !m.initialHlos || !m.quiesced ||
            !m.page || (reinterpret_cast<uintptr_t>(m.page) & 4095) ||
            !NxMpssUsable(&record) || m.generation != record.Generation || m.metadata != record.Metadata ||
            m.physical != m.metadata + 0x4000 || !history(g) || !m.owns(m.context, m.generation) ||
            !m.quiesced(m.context, m.generation) || !m.initialHlos(m.context, m.generation) ||
            !g.supply(m.context, m.generation) || !m.owns(m.context, m.generation)) return false;
        grant = g;
        box = &record;
        locked = true;
        return true;
    }
    bool request(Request step) {
        nx769j_power::AdspLoadState::Guard guard(working);
        if (!guard.entered || !live()) return false;
        switch (step) {
        case Request::Reserve:
            if (phase != Phase::Idle || !supply() || !bus.bind(grant.dsm) ||
                !bandwidth(true, false)) return false;
            phase = Phase::Reserved;
            return true;
        case Request::Power:
            if (phase != Phase::Reserved) return false;
            if (activate()) return true;
            // PAS 38 was already initialized. A clean refusal still needs
            // crypto bandwidth for its authenticated shutdown.
            if (!uncertain && !crypto && !bandwidth(true, rproc)) uncertain = true;
            return false;
        case Request::Ready:
            if (phase != Phase::Powered || !bandwidth(false, true)) return false;
            phase = Phase::Ready;
            return true;
        case Request::Handover:
            if (phase != Phase::Ready || !drop()) return false;
            phase = Phase::Handed;
            return true;
        case Request::Stop:
            if (phase != Phase::Powered && phase != Phase::Ready && phase != Phase::Handed) return false;
            if (!bandwidth(true, rproc)) return false;
            phase = Phase::Stopping;
            return true;
        }
        return false;
    }
    // Called only after both PAS contexts have been retired, or on a
    // pre-launch abort. Keep all grants when shutdown cannot be verified.
    bool finish() {
        nx769j_power::AdspLoadState::Guard guard(working);
        if (!guard.entered || !live() || phase == Phase::Powered || phase == Phase::Ready || phase == Phase::Handed ||
            !grant.dsm.quiesced(grant.dsm.context, grant.dsm.generation)) return false;
        if ((crypto && !bandwidth(false, rproc)) || (aop && !signal(false)) || !drop() ||
            (memory.pinned() && !memory.reclaim()) || memory.pinned() || !live()) {
            uncertain = true;
            return false;
        }
        // A failed handback cannot be retried by a different owner.
        // Preserve the original mappings for recovery in that case.
        if (!grant.release(grant.dsm.context, grant.dsm.generation)) {
            uncertain = true;
            return false;
        }
        phase = Phase::Retired;
        bus.close();
        return true;
    }
};
} // namespace nx_mpss
