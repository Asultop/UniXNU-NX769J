// SPDX-License-Identifier: BSD-2-Clause-Patent
// Attach the active BCM owner to the board's signed ADSP launch sequence.
#pragma once
#include "AdspBoot.h"
#include "AdspBcmOwner.h"

namespace nx769j_power {
// Hardware owns the proxy rails and the peer. The reservation supplied by
// Port survives the gap between PAS 36 load and Q6 preparation. It also
// survives a successful handover, so a later shutdown can reuse the same
// confirmed baseline. Never release a grant in a destructor.
template<class Hardware, class Port>
class AdspBusPlatform {
    using Owner = AdspBcmOwner<Port>;
    using Result = AdspBcm::Result;
    using Boot = AdspBoot;
    using A = AdspBandwidth;
    Hardware &hw;
    CmdDb &resources;
    Owner owner;
    AdspBandwidthTransaction<Owner> bus;
    Boot engine{};
    bool attempted = false, failed = false, prepared = false, proxies = false;
    bool scm = false, lpass = false;

    friend Boot;
    bool coldOwner() { return hw.coldOwner(); }
    bool supply() { return !failed && (!bus.held() || owner.confirmed()) && hw.supply(); }
    bool ok(Result result) {
        if (result != Result::Ok) failed = true;
        return !failed;
    }
    bool bandwidth() {
        if (scm || !supply()) return false;
        if (!bus.held() && (!coldOwner() || !ok(bus.begin(resources)))) return false;
        if (!ok(bus.request(A::Crypto))) return false;
        scm = true;
        return true;
    }
    bool prepareQ6() {
        if (!supply() || scm || prepared || !bus.held() || !hw.prepareQ6()) return false;
        prepared = true;
        return true;
    }
    bool rprocBandwidth() {
        if (!prepared || !supply() || scm || lpass || !ok(bus.request(A::Lpass))) return false;
        lpass = true;
        return true;
    }
    bool dropScm() {
        if (!scm || !ok(bus.withdraw(A::Crypto))) return false;
        scm = false;
        return true;
    }
    bool request(bool on) {
        return !scm && (!on || (prepared && lpass && supply())) && hw.request(on);
    }
    bool raise() {
        if (scm || !lpass || !supply()) return false;
        // An unsuccessful raise can still have acquired a prefix of the
        // proxy rails. Keep it eligible for the normal ordered unwind.
        proxies = true;
        return hw.raise();
    }
    bool releaseProxies() {
        if (failed || scm || !owner.confirmed() || (proxies && !hw.releaseProxies())) return false;
        proxies = false;
        if (lpass && !ok(bus.withdraw(A::Lpass))) return false;
        lpass = false;
        return true;
    }
    Boot::Reply pas(Boot::Op op, unsigned id, uint64_t a, uint64_t b) {
        if (failed || !scm || !owner.confirmed() || bus.pending() || !(bus.paths() & A::Crypto))
            return Boot::Unknown;
        return hw.pas(op,id,a,b);
    }
    bool place(unsigned id, uint32_t addr, const uint8_t *src, uint32_t count) {
        return scm && !bus.pending() && owner.confirmed() && hw.place(id,addr,src,count);
    }
    bool publish() { return scm && lpass && proxies && owner.confirmed() && hw.publish(); }
    Boot::Peer service() { return !failed && lpass && owner.confirmed() ? hw.service() : Boot::Fault; }
    bool retirePeer() { return !failed && owner.confirmed() && hw.retirePeer(); }
    bool stopPeer() { return !failed && owner.confirmed() && hw.stopPeer(); }
    Boot::Result close(Boot::Result rc) {
        if (!bus.held()) return rc;
        if (engine.running || engine.pinned || scm || lpass || proxies || bus.pending() || failed)
            return Boot::Uncertain;
        return ok(bus.rollback()) ? rc : Boot::ReleaseFailed;
    }
public:
    explicit constexpr AdspBusPlatform(Hardware &h, Port &port, CmdDb &db)
        : hw(h), resources(db), owner(port), bus(owner) {}
    bool held() const { return bus.held() || owner.held(); }
    bool pending() const { return bus.pending(); }
    unsigned paths() const { return bus.paths(); }
    const Boot &boot() const { return engine; }
    Boot::Result start(const FirmwarePair &pair, uint64_t base, uint64_t bytes) {
        if (attempted) return Boot::Refused;
        attempted = true;
        auto result = engine.start(*this,pair,base,bytes);
        if (result == Boot::Ready || result == Boot::NoReady || result == Boot::Uncertain ||
            result == Boot::ReleaseFailed) return result;
        return close(result);
    }
    Boot::Result handover() { return engine.handover(*this); }
    Boot::Result stop() {
        auto result = engine.stop(*this);
        return result == Boot::Stopped ? close(result) : result;
    }
};
} // namespace nx769j_power
