// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pineapple HLOS active votes. See docs/official-adsp-bandwidth.md.
#pragma once
#include "AdspBandwidth.h"

namespace nx769j_power {
// One serialized caller. The owner must exclude other HLOS clients and DRV2
// IRQ consumers continuously under one nonzero generation. It supplies the
// known active command history and owns transport, completion and recovery.
// No production backend currently satisfies this contract.
template<class Owner>
class AdspBandwidthTransaction {
    using A = AdspBandwidth;
    using B = AdspBcm;
    using Result = B::Result;
    using Reply = B::Reply;
public:
    constexpr explicit AdspBandwidthTransaction(Owner &o) : owner(o) {}
    AdspBandwidthTransaction(const AdspBandwidthTransaction &) = delete;
    AdspBandwidthTransaction &operator=(const AdspBandwidthTransaction &) = delete;

    bool held() const { return lease != 0; }
    bool pending() const { return outstanding; }
    unsigned paths() const { return active.paths(); } // Last confirmed state only.

    Result begin(CmdDb &db) {
        if (running || held()) return Result::Busy;
        Guard guard(running);
        A resources{};
        if (!resources.identify(db)) return Result::Invalid;
        lease = owner.acquire();
        if (!held()) return Result::Busy;
        if (!owned()) return Result::Lost;
        if (!snapshot({}, true)) return release(Result::Unknown);
        return Result::Ok;
    }

    Result request(unsigned path) { return change(path, true); }
    Result withdraw(unsigned path) { return change(path, false); }

    // A late completion retires the same batch. Never replay it on timeout.
    Result resume() {
        if (running) return Result::Busy;
        if (!outstanding) return Result::Invalid;
        Guard guard(running);
        if (!owned()) return Result::Lost;
        return finish(owner.retire(lease, batch));
    }

    // Only at a confirmed handover or safe abort. Keep the grant between
    // path changes, even across the gap between DTB loading and Q6 prepare.
    Result rollback() {
        if (running) return Result::Busy;
        if (!held()) return Result::Ok;
        Guard guard(running);
        if (!owned()) return Result::Lost;
        if (outstanding) return Result::Pending;
        return apply({}, true);
    }

private:
    struct Guard {
        bool &flag;
        explicit Guard(bool &f) : flag(f) { flag = true; }
        ~Guard() { flag = false; }
    };
    struct Demand {
        bool lpass = false;
        unsigned crypto = 0;
        unsigned paths() const {
            return (lpass ? unsigned(A::Lpass) : 0u) | (crypto ? unsigned(A::Crypto) : 0u);
        }
    };
    Owner &owner;
    uint64_t lease = 0;
    uint32_t prior[A::Count]{};
    Demand active{}, next{};
    B::Batch batch{};
    bool running = false, lost = false, outstanding = false, closing = false;

    bool owned() {
        if (!lost && !owner.owned(lease)) lost = true;
        return !lost;
    }
    // A changed command history invalidates the entire grant. A later owner
    // cannot safely repair an earlier transaction, even at the same values.
    Result quarantine() {
        lost = true;
        return Result::Lost;
    }
    Result release(Result result) {
        if (!owned() || !owner.release(lease)) return quarantine();
        lease = 0;
        return result;
    }
    uint32_t vote(unsigned id, Demand demand) const {
        const uint32_t base = prior[id];
        if (!(demand.paths() & A::entries[id].paths)) return base;
        // Both named paths use untagged maximum average and peak. Preserve
        // the inherited AP memory and performance bits across both paths.
        if (id == A::ACV) return base | B::Valid | B::AcvEnable;
        if (id == A::SH1) return base | B::Valid | 1u;
        return B::Valid | B::Payload;
    }
    bool snapshot(Demand expected, bool initial = false) {
        B::State state{};
        const bool ok = owner.snapshot(lease, state);
        if (!owned() || !ok) return false;
        for (unsigned i = 0; i < A::Count; ++i) {
            const auto &r = state.rows[i];
            if (!r.supported(i)) return false;
            const uint32_t data = r.data & ~B::Commit;
            if (initial) prior[i] = data;
            else if (data != vote(i, expected)) return false;
        }
        return true;
    }
    Result change(unsigned path, bool add) {
        if (running) return Result::Busy;
        if (!held()) return Result::Invalid;
        Guard guard(running);
        if (!owned()) return Result::Lost;
        if (outstanding) return Result::Pending;
        Demand d = active;
        if (path == A::Lpass) {
            if (d.lpass == add) return Result::Invalid;
            d.lpass = add;
        } else if (path == A::Crypto) {
            if (add ? d.crypto == ~0u : !d.crypto) return Result::Invalid;
            if (add) ++d.crypto;
            else --d.crypto;
        } else return Result::Invalid;
        return apply(d, false);
    }
    Result apply(Demand d, bool close) {
        if (!snapshot(active)) return quarantine();
        next = d;
        closing = close;
        batch = {};
        // Stable VCD order from icc-bcm-voter.ko. Keep path order within
        // each VCD. The final changed entry alone carries commit and wait.
        constexpr unsigned order[] = {A::MC0, A::SH1, A::SH0, A::SN3, A::SN0, A::CE0, A::LP0, A::ACV};
        static_assert(sizeof(order) / sizeof(*order) == A::Count, "Pineapple BCM order");
        unsigned last = ~0u;
        for (unsigned id : order) {
            const auto &entry = A::entries[id];
            const uint32_t data = vote(id, next);
            if (data == vote(id, active)) continue;
            if (batch.count && entry.vcd == last) {
                auto &previous = batch.commands[batch.count - 1];
                previous.data &= ~B::Commit;
                previous.wait = 0;
            }
            batch.commands[batch.count++] = {entry.address, data | B::Commit, 1};
            last = entry.vcd;
        }
        if (!batch.count) {
            active = next;
            return closing ? release(Result::Ok) : Result::Ok;
        }
        if (!owned()) return Result::Lost;
        outstanding = true;
        return finish(owner.submit(lease, batch));
    }
    Result finish(Reply reply) {
        if (!owned()) return Result::Lost;
        if (reply != Reply::Complete && reply != Reply::NotIssued) return Result::Pending;
        const Demand confirmed = reply == Reply::Complete ? next : active;
        if (!snapshot(confirmed)) return quarantine();
        active = confirmed;
        outstanding = false;
        if (reply == Reply::NotIssued) return Result::NotIssued;
        return closing ? release(Result::Ok) : Result::Ok;
    }
};
} // namespace nx769j_power
