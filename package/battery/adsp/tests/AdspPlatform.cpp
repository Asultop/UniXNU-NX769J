// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstdio>
#include <vector>
#include "../Nx769jAdspPlatform.h"
#include "../../transport/tests/Smp2pEdge.h"
using namespace nx769j_power;

struct Sink {
    std::vector<uint8_t> dsp = std::vector<uint8_t>(NX_ADSP_SIZE, 0xbb);
    bool *revoke=nullptr;
    unsigned verifies=0;
    template<class Live>
    bool write(uint32_t address, const uint8_t *source, uint32_t count, Live &live) {
        if (address < NX_ADSP_BASE || uint64_t(address - NX_ADSP_BASE) + count > dsp.size()) return false;
        if (!live()) return false;
        std::memcpy(dsp.data()+(address-NX_ADSP_BASE),source,count);
        if (revoke) *revoke=false;
        return true;
    }
    template<class Live>
    bool verify(uint32_t address, const uint8_t *source, uint32_t count, Live &live) {
        ++verifies;
        if (!live()) return false;
        if (address < NX_ADSP_BASE || uint64_t(address - NX_ADSP_BASE) + count > dsp.size()) return false;
        for (uint32_t i=0;i<count;++i) if (dsp[address-NX_ADSP_BASE+i]!=source[i]) return false;
        return true;
    }
};
// The real Smp2pBoot uses this in-memory AP/ADSP edge and mutex.
struct PeerBus : Smp2pEdge {
    uint64_t generation=0, ms=100;
    void (*onSleep)(PeerBus &) = nullptr;
    unsigned token=0, serviceChecks=0;
    bool permitService=true;
    bool *revokeOnSample=nullptr;
    uint32_t words[Aoss::Size/4]={0x4d41494c,1,0,65535,65535,65535,65535,
                                  104,192,65535,65535,65535,65535,728,296};
    uint32_t ipcc[4]{};
    volatile uint32_t *ram=words,*sender=ipcc;
    unsigned kicks=0, waits=0, revokeAt=0;
    bool exclusive=true, late=false, timeout=false, backwards=false, corrupt=false;
    uint64_t *expireSupply=nullptr;
    uint64_t nowMs() const {return ms;}
    uint32_t read(unsigned off) {
        assert(ram==words && off<Aoss::Size && !(off&3));
        if (revokeAt && off==revokeAt && words[off/4]) exclusive=false;
        return words[off/4]^unsigned(corrupt && off==AdspLoadState::Box+8);
    }
    bool open() {
        Aoss d{};
        return d.inspect([&](unsigned offset){return read(offset);})==Aoss::Open && AopLink::idle(d);
    }
    void kick() {
        assert(!held && exclusive && sender==ipcc && words[74]==64 && !words[48]);
        const char on[64]="{class: image, res: load_state, name: adsp, val: on}";
        const char off[64]="{class: image, res: load_state, name: adsp, val: off}";
        assert(kicks<2 && !std::memcmp(words+75,kicks ? off:on,64));
        ++kicks;
    }
    bool wait(unsigned step) {
        assert(!held && step==1 && kicks==waits+1);
        ++waits;
        if (backwards) --ms;
        else ms+=late ? 100:1;
        if (expireSupply) *expireSupply+=AdspSupplyProvider::FreshMs;
        if (!timeout) words[74]=0;
        return !timeout;
    }
    bool mapMutex() const { return true; }
    bool enter() { assert(!held); held=true; return true; }
    void leave() { assert(held && !token); held=false; }
    unsigned lockRead() const { assert(held); return token; }
    void lockWrite(uint32_t value) { assert(held && value==(token^1u)); token=value; }
    void ring(uint32_t value) {
        assert(!held && value==0x30002 && !bells && ap[0]==0x504d5324);
        ++bells;
    }
    static bool allows(void *ctx, uint64_t gen, Action action) {
        auto &b=*static_cast<PeerBus *>(ctx);
        if (gen!=b.generation) return false;
        if (action==Action::Prepare) return true;
        assert(action==Action::Service);
        ++b.serviceChecks;
        if (b.revokeOnSample) {
            *b.revokeOnSample=false;
            return false;
        }
        return b.permitService;
    }
    static uint64_t clock(void *ctx) { return static_cast<PeerBus *>(ctx)->ms; }
    static void sleep(void *ctx, unsigned step) {
        auto &b=*static_cast<PeerBus *>(ctx);
        assert(!b.held && step==1);
        b.ms+=step;
        if (b.onSleep) b.onSleep(b);
    }
};
struct Scm {
    PeerBus &bus;
    unsigned calls=0;
    AdspScmReply reply{0,0};
    bool delayedSlave=false;
    bool *revoke=nullptr;
    AdspScmReply operator()(uint32_t fn,uint32_t types,uint32_t id,uint64_t arg,uint32_t len) {
        assert((fn==0x42000205 || fn==0x42000206) && types==1 && !arg && !len && !bus.held);
        ++calls;
        if (id==AdspBoot::Dtb) return {0,0};
        assert(id==AdspBoot::Dsp && bus.bells==1 && !bus.serviceChecks);
        if (revoke) *revoke=false;
        if (!delayedSlave && !reply.status && !reply.value) bus.addPeer();
        return reply;
    }
};
struct Proof {
    bool live=true, hlos=true, quiesced=true, revokeCold=false;
    static bool L(void *p,uint64_t){return static_cast<Proof*>(p)->live;}
    static bool H(void *p,uint64_t){return static_cast<Proof*>(p)->hlos;}
    static bool Q(void *p,uint64_t){
        auto &proof=*static_cast<Proof*>(p);
        if (proof.revokeCold) proof.live=false;
        return proof.quiesced;
    }
    AdspOwnership::Proof proof(){return {this,L,H,Q};}
};
struct Hardware {
    using Bus=PeerBus;
    using Endpoint=Smp2pBoot<Bus>;
    PeerBus bus;
    Endpoint smp{bus,bus.mem}, other{bus,bus.mem};
    Endpoint *bound=&smp;
    Endpoint &endpoint() { return *bound; }
    Sink sink; AdspMemory<Sink> mem{sink}; Scm scmTransport{bus}; Proof proof; AdspOwnership own;
    AdspOwnership replacement;
    AdspOwnership *current = &own;
    bool bandwidth_=true, rproc_=true, drop_=true, prepare_=true, raise_=true, publish_=true;
    bool release_=true, retire_=true, stop_=true, wrongGeneration=false;
    unsigned services=0;
    bool replaceOnPrepare=false, replaceOnPublish=false, replaceOnService=false;
    bool suppressKick=false, staleOff=false;
    Nx769jAdspPlatform<Hardware> *nested=nullptr;
    AdspOwnership &ownership(){return *current;} AdspMemory<Sink> &memory(){return mem;}
    Scm &scm() { return scmTransport; }
    bool bandwidth(){return bandwidth_;} bool rprocBandwidth(){return rproc_;} bool dropScm(){return drop_;}
    bool prepareQ6(uint64_t gen){
        assert(gen==current->generation());
        bus.generation=gen+unsigned(wrongGeneration);
        const bool prepared=prepare_ && smp.prepare(bus.generation,{&bus,PeerBus::allows,PeerBus::clock,PeerBus::sleep})==
            Endpoint::Result::Ok;
        if (replaceOnPrepare) bound=&other;
        return prepared;
    }
    Bus &aop() {return bus;}
    bool ownsAop(uint64_t gen) {return bus.exclusive && gen==bus.generation;}
    AdspLoadState::Receipt kickAop(AdspLoadState::Receipt request) {
        using Action=AdspLoadState::Action;
        assert(ownsAop(request.generation) && request.action==(bus.kicks ? Action::AdspOff : Action::AdspOn));
        if (nested) {
            assert(!nested->request(true) && !nested->request(false) && !nested->raise());
            assert(!nested->releaseProxies() && !nested->bandwidth() && !nested->dropScm());
            assert(nested->pas(AdspBoot::Shutdown,AdspBoot::Dtb)==AdspBoot::Unknown);
        }
        if (suppressKick) {bus.words[74]=0;return {};}
        bus.kick();
        if (staleOff && request.action==Action::AdspOff) {
            bus.words[74]=0;
            return {request.generation,Action::AdspOn};
        }
        return request;
    }
    bool raise(){return raise_;}
    bool publish(){if (replaceOnPublish) current=&replacement; return publish_;}
    AdspBoot::Peer service(uint64_t gen){
        ++services;
        const auto peer=endpoint().ready(gen);
        if (replaceOnService) current=&replacement;
        return peer;
    }
    bool releaseProxies(){return release_;}
    bool retirePeer(){return retire_;} bool stopPeer(){return stop_;}
};

struct Monitor {
    Hardware &hardware;
    AdspSupplyProvider::Sample sample{9, 5000, 3800, true};
    uint64_t now = 5000;
    unsigned reads = 0;
    bool available = true, revoke = false, replace = false;

    static bool read(void *ctx, AdspSupplyProvider::Sample &out) {
        auto &m = *static_cast<Monitor *>(ctx);
        ++m.reads;
        out = m.sample;
        if (m.revoke) m.hardware.proof.live = false;
        if (m.replace) m.hardware.current = &m.hardware.replacement;
        return m.available;
    }
    static uint64_t clock(void *ctx) { return static_cast<Monitor *>(ctx)->now; }
    AdspSupplyProvider provider() { return {this, read, clock}; }
};

static void checkSupply(Hardware &h, Monitor &m) {
    using Platform = Nx769jAdspPlatform<Hardware>;
    Platform p(h, m.provider());
    assert(!p.supply() && !m.reads);
    assert(h.own.arm(9, h.proof.proof()) && h.replacement.arm(10, h.proof.proof()));
    assert(!p.supply() && p.coldOwner());
    for (auto provider : {AdspSupplyProvider{}, AdspSupplyProvider{&m, Monitor::read, nullptr},
                          AdspSupplyProvider{&m, nullptr, Monitor::clock}}) {
        Platform missing(h,provider);
        assert(missing.coldOwner() && !missing.supply());
    }
    assert(!m.reads);

    m.available = false;
    assert(!p.supply() && p.coldOwner());
    m.available = true;
    const auto good = m.sample;
    for (uint64_t generation : {0u, 8u, 10u}) {
        m.sample.generation = generation;
        assert(!p.supply());
    }
    m.sample = good;
    m.sample.coherent = false;
    assert(!p.supply());
    m.sample = good;
    m.sample.sampledMs = 0;
    assert(!p.supply());
    m.sample = good;
    m.now = 4999;
    assert(!p.supply());
    m.now = 5999;
    assert(p.supply());
    m.now = 6000;
    assert(!p.supply());
    m.sample.sampledMs = m.now;
    for (unsigned mv : {0u, 3600u, 3601u, 4650u, 4651u}) {
        m.sample.cellMv = mv;
        assert(p.supply() == (mv == 3601 || mv == 4650));
    }
    m.sample.cellMv = 3800;
    assert(p.supply());
    m.revoke = true;
    assert(!p.supply());
    const unsigned reads = m.reads;
    assert(!p.supply() && m.reads == reads);
    m.revoke = false;
    h.proof.live = true;
    assert(!p.coldOwner() && !p.supply() && m.reads == reads);
    Platform next(h,m.provider());
    assert(next.coldOwner());
    m.replace = true;
    assert(!next.supply() && h.ownership().live());
    m.replace = false;
    h.current = &h.own;
    assert(!next.supply() && !next.bandwidth() && h.scmTransport.calls == 0);
}

static void checkRevocation(Hardware &h, Monitor &m) {
    using Platform = Nx769jAdspPlatform<Hardware>;
    uint8_t bytes[8]{};
    auto blocked = [&](Platform &p) {
        auto calls=h.scmTransport.calls;
        assert(!p.supply() && !p.bandwidth() && !p.rprocBandwidth() && !p.dropScm());
        assert(!p.prepareQ6() && !p.request(true) && !p.raise() && !p.publish());
        assert(p.service()==AdspBoot::Fault && !p.releaseProxies() && !p.retirePeer() && !p.stopPeer());
        assert(p.pas(AdspBoot::Auth,AdspBoot::Dsp)==AdspBoot::Unknown && calls==h.scmTransport.calls);
        assert(!p.place(AdspBoot::Dsp,NX_ADSP_BASE,bytes,sizeof(bytes)) && h.sink.dsp[0]==0xbb);
    };
    Platform p(h,m.provider());
    blocked(p);
    assert(p.coldOwner() && p.supply());
    // Matching generation numbers alone cannot replace the original object.
    AdspOwnership clone;
    assert(clone.arm(9,h.proof.proof()));
    Platform swapped(h,m.provider());
    assert(swapped.coldOwner());
    h.current=&clone;
    blocked(swapped);
    h.current=&h.own;
    blocked(swapped);
    Platform memory(h,m.provider());
    assert(memory.coldOwner() && memory.supply());
    h.sink.revoke=&h.proof.live;
    const auto verifies=h.sink.verifies;
    assert(!memory.place(AdspBoot::Dsp,NX_ADSP_BASE+32,bytes,sizeof(bytes)));
    assert(!h.proof.live && h.sink.dsp[32]==0 && h.sink.verifies==verifies);
    h.sink.revoke=nullptr;
    h.proof.live=true;
    blocked(memory);
    Platform cold(h,m.provider());
    assert(cold.coldOwner());
    h.proof.revokeCold=true;
    assert(!cold.coldOwner());
    h.proof.revokeCold=false;
    h.proof.live=true;
    blocked(cold);
}

enum class Case {
    Success, LateSlave, WrongGeneration, ChangedMaster, ReplacedOwner, ReplacedEndpoint, LostDuringPrepare, StaleSupply,
    Rejected, Uncertain, LostDuringPas, LostDuringSample, DeniedService, LostDuringService, NoReady
};

static void checkLoadState() {
    using B=AdspBoot;
    for (unsigned mode=0;mode<3;++mode) {
        Hardware h;
        Monitor m{h};
        assert(h.own.arm(m.sample.generation,h.proof.proof()));
        Nx769jAdspPlatform<Hardware> p(h,m.provider());
        h.nested=&p;
        h.suppressKick=mode==1;
        h.staleOff=mode==2;
        assert(p.coldOwner() && p.prepareQ6() && p.request(true)==(mode!=1));
        if (mode==1) {
            assert(!h.bus.kicks && !p.raise() && !p.request(true) && !p.supply());
        } else {
            assert(p.raise() && p.pas(B::Auth,B::Dtb)==B::Accepted &&
                   p.pas(B::Shutdown,B::Dtb)==B::Accepted);
            assert(p.request(false)==(mode==0) && h.bus.kicks==2);
            if (mode==2) assert(!p.request(false) && !p.supply() && !p.releaseProxies());
        }
    }
    enum Mode {Success, NoLease, Stale, Busy, Corrupt, RevokePayload, RevokeLength,
               ReplacedRam, ReplacedSender, LostMaster, Late, Timeout, Backwards,
               StaleAtAck, LostBeforeRaise, LostBeforeOff, Count};
    for (unsigned mode=0; mode<Count; ++mode) {
        Hardware h;
        Monitor m{h};
        auto &bus=h.bus;
        assert(h.own.arm(m.sample.generation,h.proof.proof()));
        Nx769jAdspPlatform<Hardware> p(h,m.provider());
        assert(p.coldOwner() && !p.request(true) && !p.request(false));
        assert(p.prepareQ6() && !p.raise() && !p.publish() && !bus.kicks);
        assert(p.pas(B::Auth,B::Dtb)==B::Unknown && !h.scmTransport.calls);
        bus.words[91]=0xfedcba98;
        if (mode==NoLease) bus.exclusive=false;
        if (mode==Stale) m.now+=AdspSupplyProvider::FreshMs;
        if (mode==Busy) bus.words[74]=4;
        if (mode==Corrupt) bus.corrupt=true;
        if (mode==RevokePayload) bus.revokeAt=AdspLoadState::Box+8;
        if (mode==RevokeLength) bus.revokeAt=AdspLoadState::Box;
        if (mode==ReplacedRam) bus.ram=bus.words+1;
        if (mode==ReplacedSender) bus.sender=bus.ipcc+1;
        if (mode==LostMaster) bus.ap[6]^=1;
        bus.late=mode==Late; bus.timeout=mode==Timeout; bus.backwards=mode==Backwards;
        if (mode==StaleAtAck) bus.expireSupply=&m.now;
        const bool accepted=p.request(true);
        assert(bus.words[91]==0xfedcba98 && !bus.held && !bus.words[48]);
        if (mode==LostBeforeRaise) {
            assert(accepted && bus.kicks==1);
            bus.exclusive=false;
            assert(!p.raise());
            bus.exclusive=true;
            assert(!p.raise() && !p.supply() && !p.request(false));
            continue;
        }
        if (mode==Success || mode==LostBeforeOff) {
            assert(accepted && bus.kicks==1 && bus.waits==1 && !bus.words[74]);
            assert(!p.request(true) && !p.request(false) && p.raise());
            assert(p.pas(B::Auth,B::Dtb)==B::Accepted && !p.request(false));
            assert(p.pas(B::Shutdown,B::Dtb)==B::Accepted);
            if (mode==LostBeforeOff) bus.exclusive=false;
            assert(p.request(false)==(mode==Success));
            assert(!p.request(false) && !p.request(true) && bus.kicks==(mode==Success ? 2u:1u));
            continue;
        }
        assert(!accepted && bus.kicks==unsigned(mode==Late || mode==Timeout ||
                                               mode==Backwards || mode==StaleAtAck));
        if (mode==RevokePayload || mode==Corrupt) assert(bus.words[76] && !bus.words[77]);
        else if (!bus.kicks && mode!=RevokeLength) assert(!bus.words[75]);
        assert(bus.words[74]==(mode==Busy ? 4u:mode==Timeout || mode==RevokeLength ? 64u:0u));
        // No retry, cleanup or PAS on a revoked or ambiguous attempt.
        bus.exclusive=true; bus.ram=bus.words; bus.sender=bus.ipcc; m.now=m.sample.sampledMs;
        assert(!p.request(true) && !p.request(false) && !p.raise() && !p.publish());
        assert(p.pas(B::Auth,B::Dtb)==B::Unknown && !h.scmTransport.calls && !p.releaseProxies());
    }
}

static void checkPeer(Case test) {
    using B=AdspBoot;
    Hardware h;
    Monitor m{h};
    constexpr uint64_t gen=0x100000009ULL;
    m.sample.generation=gen;
    assert(h.own.arm(gen,h.proof.proof()) && h.replacement.arm(gen,h.proof.proof()));
    Nx769jAdspPlatform<Hardware> p(h,m.provider());
    auto auth=[&]{ return p.pas(B::Auth,B::Dsp); };
    auto blocked=[&]{
        const unsigned calls=h.scmTransport.calls, services=h.services, checks=h.bus.serviceChecks;
        assert(p.service()==B::Fault && !p.retirePeer() && !p.stopPeer());
        assert(auth()==B::Unknown && !p.publish() && !p.prepareQ6());
        assert(h.scmTransport.calls==calls && h.services==services && h.bus.serviceChecks==checks);
    };
    assert(p.coldOwner() && p.supply());
    assert(!p.publish() && p.service()==B::Fault && auth()==B::Unknown && !h.scmTransport.calls);
    if (test==Case::LostDuringPrepare) {
        h.replaceOnPrepare=true;
        assert(!p.prepareQ6() && h.bus.bells==1 && !h.scmTransport.calls);
        h.bound=&h.smp;
        assert(!p.supply());
        return blocked();
    }
    h.wrongGeneration=test==Case::WrongGeneration;
    assert(p.prepareQ6() && !p.prepareQ6() && h.bus.bells==1);
    if (h.wrongGeneration) {
        assert(!p.request(true) && !h.bus.kicks && !h.scmTransport.calls);
        return blocked();
    }
    assert(p.request(true) && p.raise() && h.bus.kicks==1);
    assert(p.pas(B::Auth,B::Dtb)==B::Accepted && h.scmTransport.calls==1);
    assert(auth()==B::Unknown && p.service()==B::Fault && !h.bus.serviceChecks && !h.services);

    h.replaceOnPublish=test==Case::ReplacedOwner;
    if (h.replaceOnPublish) {
        assert(!p.publish() && h.current==&h.replacement);
        h.current=&h.own;
        assert(!p.supply());
        return blocked();
    }
    assert(p.publish() && !p.publish() && p.service()==B::Fault && !h.services);
    if (test==Case::ChangedMaster) h.bus.ap[6]^=1;
    if (test==Case::ReplacedEndpoint) h.bound=&h.other;
    if (test==Case::StaleSupply) m.now=m.sample.sampledMs+AdspSupplyProvider::FreshMs;
    if (test==Case::ChangedMaster || test==Case::ReplacedEndpoint ||
        test==Case::StaleSupply) {
        assert(auth()==B::Unknown && h.scmTransport.calls==1 && !h.bus.serviceChecks);
        h.bound=&h.smp;
        m.sample.sampledMs=m.now;
        return blocked();
    }
    if (test==Case::Rejected) h.scmTransport.reply={0,1};
    if (test==Case::Uncertain) h.scmTransport.reply={-1,0};
    if (test==Case::LostDuringPas) h.scmTransport.revoke=&h.proof.live;
    if (test==Case::LostDuringSample) h.bus.revokeOnSample=&h.proof.live;
    h.scmTransport.delayedSlave=test==Case::LateSlave;
    h.bus.permitService=test!=Case::DeniedService;
    const auto reply=auth();
    assert(h.scmTransport.calls==2 && !h.bus.held && !h.services);
    if (test==Case::LostDuringPas || test==Case::LostDuringSample) {
        assert(reply==B::Unknown && !h.proof.live && h.bus.serviceChecks==unsigned(test==Case::LostDuringSample));
        h.proof.live=true;
        assert(!p.supply());
        return blocked();
    }
    if (test==Case::Rejected || test==Case::Uncertain) {
        assert(reply==(test==Case::Rejected ? B::Rejected : B::Unknown));
        assert(h.smp.report().last==Hardware::Endpoint::Result::Denied && !h.bus.serviceChecks);
        assert(!h.smp.begin(gen,B::Accepted));
        return blocked();
    }
    assert(reply==B::Accepted && h.bus.serviceChecks && auth()==B::Unknown && h.scmTransport.calls==2);
    if (test==Case::DeniedService) {
        assert(h.smp.report().last==Hardware::Endpoint::Result::Denied);
        h.bus.permitService=true;
        return blocked();
    }
    if (test==Case::LateSlave) {
        assert(h.smp.report().last==Hardware::Endpoint::Result::Waiting && !h.smp.lifecycle().baseline);
        h.bus.addPeer();
    }
    assert(h.smp.checkGlink(gen,true) && h.smp.lifecycle().baseline && !h.smp.lifecycle().ready);
    if (test==Case::NoReady) {
        assert(p.service()==B::Fault && h.smp.report().timeout);
        return blocked();
    }
    h.bus.in[9]=Smp2p::Ready;
    h.replaceOnService=test==Case::LostDuringService;
    if (h.replaceOnService) {
        assert(p.service()==B::Fault && h.services==1 && h.current==&h.replacement);
        h.current=&h.own;
        assert(!p.supply());
        return blocked();
    }
    assert(p.service()==B::Started && !p.stopPeer());
    h.bus.in[9]|=Smp2p::Handover;
    assert(p.service()==B::HandedOver && h.services==2);
    assert(p.retirePeer() && p.service()==B::Fault && p.stopPeer());
    blocked();
}

enum class GaugeCase {
    Immediate, Late443, InitialHigh, WrongMapping, LostOwner, Deadline, NoRx, NoService,
    PasRejected, PeerFault, NoSignal, LostOnGet, LostOnLast, Retired, StaleSupply, LostOnReady
};

static void checkGauge(GaugeCase test) {
    using B = AdspBoot;
    using R = PeerService::Result;
    using C = GaugeCase;
    constexpr uint64_t gen = 0x100000009ull;
    constexpr uint32_t ap = 1u << 16, dsp = 7u << 16;
    Hardware h;
    Monitor m{h};
    auto &e = h.bus;
    m.sample.generation = gen;
    Nx769jAdspPlatform<Hardware> p(h,m.provider());
    PeerService peer;
    Battmgr::Sample sample{};
    auto poll = [&]() {
        sample.valid = ~0u;
        ++e.ms;
        const auto result = p.pollBattery(sample);
        assert(result == R::Sample || (!sample.valid && !sample.sampledMs));
        return result;
    };
    struct Lease {
        PeerBus &bus;
        GaugeCase test;
        bool live = true;
        unsigned bells = 0;
    } lease{e,test};
    PeerService::Owner owner{e.mem, sizeof(e.mem), &lease,
        [](void *ctx, uint64_t generation) {
            auto &l = *static_cast<Lease *>(ctx);
            assert(!l.bus.held && l.bus.serviceChecks && l.bus.generation == generation);
            return l.live && !(l.test == C::LostOnReady && (l.bus.in[9] & Smp2p::Ready));
        },
        [](void *ctx, uint32_t client, uint32_t signal) {
            auto &l = *static_cast<Lease *>(ctx);
            assert(l.live && !l.bus.held && client == 3 && !signal);
            ++l.bells;
            if ((l.test == C::LostOnGet && l.bells == 4) ||
                (l.test == C::LostOnLast && l.bells == 3 + 2 * Battmgr::Fields)) l.live = false;
            return l.test != C::NoSignal;
        }};
    assert(poll() == R::Denied && !p.armBattery(peer, owner));
    assert(h.own.arm(gen,h.proof.proof()) && p.coldOwner());
    auto missing = owner;
    missing.owns = nullptr;
    assert(!p.armBattery(peer, missing));
    missing = owner;
    missing.doorbell = nullptr;
    assert(!p.armBattery(peer, missing));
    if (test == C::WrongMapping) ++owner.smem;
    assert(p.armBattery(peer, owner) && !p.armBattery(peer, owner));
    assert(p.prepareQ6() && p.request(true) && p.raise());
    assert(p.pas(B::Auth,B::Dtb) == B::Accepted && p.publish());
    assert(poll() == R::Denied && !peer.bound() && !e.serviceChecks);
    h.scmTransport.delayedSlave = test == C::Late443 || test == C::Deadline;
    e.permitService = test != C::NoService;
    if (test == C::PasRejected) h.scmTransport.reply = {0,1};
    assert(p.pas(B::Auth,B::Dsp) == (test == C::PasRejected ? B::Rejected : B::Accepted));
    assert(!peer.bound() && !lease.bells && !e.d[1]);
    if (test == C::InitialHigh) e.in[9] = Smp2p::Ready;
    if (test == C::LostOwner) lease.live = false;
    if (test == C::Deadline) e.ms += Hardware::Endpoint::TimeoutMs - 2;
    e.onSleep = [](PeerBus &b) {
        if (b.part[3] == b.Free + 360) b.addPeer();
        else b.in[9] = Smp2p::Ready;
    };
    const auto ready = p.service();
    if (test == C::InitialHigh || test == C::WrongMapping || test == C::LostOwner ||
        test == C::Deadline || test == C::NoService || test == C::PasRejected || test == C::LostOnReady) {
        assert(ready == B::Fault && !peer.bound() && !lease.bells && !e.d[1]);
        if (test == C::Deadline) assert(h.smp.report().timeout);
        assert(poll() == R::Denied && p.service() == B::Fault);
        return;
    }
    assert(ready == B::Started && peer.bound() && !lease.bells);
    assert(poll() == R::Waiting && peer.report().peer.ready && !peer.report().fifo && !e.d[1]);
    if (test == C::NoRx) {
        e.ms += PeerService::QueryMs;
        assert(poll() == R::Timeout && !peer.bound() && !lease.bells);
        return;
    }
    e.in[9] |= Smp2p::Handover;
    assert(p.service() == B::HandedOver && p.releaseProxies());
    e.addRx();
    if (test == C::Retired) {
        assert(p.retirePeer() && !peer.bound() && poll() == R::Denied && !lease.bells);
        return;
    }
    if (test == C::PeerFault || test == C::StaleSupply) {
        if (test == C::PeerFault) e.in[9] |= Smp2p::Fatal;
        else m.now += AdspSupplyProvider::FreshMs;
        assert(poll() == R::Denied && !peer.bound() && !lease.bells);
        return;
    }
    if (test == C::NoSignal) {
        assert(poll() == R::LinkLost && !peer.bound() && poll() == R::Stale);
        assert(lease.bells == 1 && e.d[1] == 8);
        return;
    }
    assert(poll() == R::Waiting && e.d[1] == 8 && lease.bells == 1 && !peer.report().queriesStarted);
    auto push = [&](std::initializer_list<uint32_t> words) {
        for (auto word : words) {
            e.rx[e.d[3]/4] = word;
            e.d[3] = (e.d[3] + 4) % e.RxSize;
            assert(e.d[2] != e.d[3]);
        }
    };
    push({ap | glink::VersionAck, glink::Reuse, dsp | glink::Open, 19, 0,0,0,0,0,0});
    std::memcpy(e.rx+4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
    push({ap | glink::OpenAck, 0, dsp | glink::Intent, 1, 256, 73});
    if (test == C::LostOnGet) {
        assert(poll() == R::LinkLost && !peer.report().queriesStarted && !peer.bound());
        assert(lease.bells == 4 && e.d[1] == 160 && poll() == R::Stale);
        return;
    }
    assert(poll() == R::Waiting && peer.report().up && peer.report().queriesStarted);
    assert(e.d[1] == 160 && e.tx[36] == 0x30 && e.tx[38] == 4);
    constexpr int32_t answers[] = {
        6825,1,2,1,8075000,-125,-644000,31000,4400000,4500000,99,2,9000000,1,7200,0,
        9000000,1500000,9000000,3000000,2000000,6,6,3100,8,1,0,1,1
    };
    static_assert(sizeof(answers)/sizeof(*answers) == Battmgr::Fields);
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        const auto *get = e.tx + (e.d[1] - 40) / 4;
        assert(get[0] == (ap | glink::Data) && get[1] == 73 && get[2] == 24 &&
               get[4] == 0x800a && get[5] == 1 && (get[6] == 0x30 || get[6] == 0x32));
        e.d[0] = e.d[1];
        push({dsp | glink::DoneReuse, 73, dsp | glink::Data, 1, 24, 0,
              0x800a, 1, get[6], get[8], uint32_t(answers[i]), 0});
        const auto expected = test == C::LostOnLast ? R::LinkLost : R::Sample;
        assert(poll() == (i + 1 == Battmgr::Fields ? expected : R::Waiting));
    }
    if (test != C::LostOnLast) assert(sample.valid && sample.value[Battmgr::Capacity] == 6825);
    assert(!peer.bound() && poll() == R::Stale && lease.bells == 61 && e.kicks == 1 && e.bells == 1);
    assert(p.retirePeer() && !p.armBattery(peer, owner));
}

int main(){
    Hardware h;
    Monitor m{h};
    checkSupply(h, m);
    Nx769jAdspPlatform<Hardware> p(h, m.provider());
    assert(p.coldOwner() && p.supply() && p.bandwidth() && p.rprocBandwidth());
    assert(p.dropScm() && !p.request(true) && !p.raise() && p.releaseProxies());
    const uint8_t bytes[8]={1,2,3,4,5,6,7,8};
    assert(p.place(AdspBoot::Dsp,NX_ADSP_BASE+8,bytes,8));
    assert(h.sink.dsp[7]==0xbb && h.sink.dsp[16]==0xbb);
    h.proof.hlos=false; assert(p.supply() && !p.coldOwner());
    h.proof.live=false; assert(!p.supply() && !p.coldOwner());
    h.proof.live=true; h.proof.hlos=true;
    assert(!p.supply() && !p.coldOwner());
    checkRevocation(h,m);
    checkLoadState();
    for (auto test : {Case::Success, Case::LateSlave, Case::WrongGeneration, Case::ChangedMaster,
                      Case::ReplacedOwner, Case::ReplacedEndpoint, Case::LostDuringPrepare, Case::StaleSupply,
                      Case::Rejected, Case::Uncertain,
                      Case::LostDuringPas, Case::LostDuringSample, Case::DeniedService,
                      Case::LostDuringService, Case::NoReady}) checkPeer(test);
    std::puts("PASS ADSP platform ownership, supply, 19 AOP cases and 15 PAS-to-SMP2P cases");
    for (auto test : {GaugeCase::Immediate, GaugeCase::Late443, GaugeCase::InitialHigh,
                      GaugeCase::WrongMapping, GaugeCase::LostOwner, GaugeCase::Deadline,
                      GaugeCase::NoRx, GaugeCase::NoService, GaugeCase::PasRejected, GaugeCase::PeerFault,
                      GaugeCase::NoSignal, GaugeCase::LostOnGet, GaugeCase::LostOnLast,
                      GaugeCase::Retired, GaugeCase::StaleSupply, GaugeCase::LostOnReady}) checkGauge(test);
    std::puts("PASS 16 cold GLINK cases including two 29-GET cycles");
    return 0;
}
