// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstdio>
#include "../battery/transport/tests/Smp2pEdge.h"
#include "../drivers/Nx769jQ6Session.h"
using namespace nx769j_power;
static_assert(sizeof(Drv2) == 2 * sizeof(unsigned) && Drv2::Monitor == 6 && Drv2::ResidentQ6 == 7);
struct Bus : Smp2pEdge {
    Drv2 drv{};
    uint32_t qmp[256] = {0x4d41494c,1,0,65535,65535,65535,65535,104,192,65535,65535,
                         AopLink::Down,AopLink::Down,728,296};
    uint32_t ipcc[8]{};
    volatile uint32_t *ram=qmp, *sender=ipcc;
    unsigned kicks=0, flips=0, rings=0, locks=0, token=0;
    bool valid=true, ack=true, occupied=false, lost=false, allowMap=true;
    bool notified=false, skipKick=false, skipRing=false;
    unsigned interruptAt=0;
    Bus() { assert(drv.acquire(Drv2::Touch) && drv.finishTouch(0x41600)); }
    bool live() const {return valid && drv.owned(Drv2::ResidentQ6);}
    uint32_t read(unsigned off) const {
        assert(!(off&3) && (off<60 || off==192 || off==296));
        return qmp[off/4];
    }
    template<class Ready> bool openChannel(Ready ready) {
        assert(live() && !flips && !held);
        if (!ready()) return false;
        ++flips;
        qmp[11]=Aoss::Up;
        return true;
    }
    bool open() const {
        Aoss state{};
        return live() && state.inspect([this](unsigned at){return read(at);})==Aoss::Open && AopLink::idle(state);
    }
    bool mapSender() {if(occupied) qmp[74]=8;return allowMap;}
    bool mapMutex() const {return valid;}
    template<class Ready> bool kick(Ready ready) {
        assert(flips==1 && !kicks && live());
        if (!ready()) return false;
        if (!skipKick) ++kicks;
        if (ack) qmp[12]=Aoss::Up;
        return !skipKick;
    }
    bool wait(unsigned n) const {return n<16;}
    bool enter() {assert(!held);held=true;return true;}
    void leave() {assert(held);held=false;}
    void lockWrite(unsigned v) {assert(held);token=(lost && !v)?1:v;++locks;}
    unsigned lockRead() const {assert(held);return token;}
    void ring(unsigned msg) {
        assert(!held && !token && msg==0x30002 && !rings && live());
        if (!skipRing) {++rings; notified=true;}
    }
    uint64_t nowMs() {
        // Simulate losing the ACK after recheck's final bus.open().
        if (interruptAt && locks==interruptAt) qmp[12]=AopLink::Down;
        return 9999;
    }
    void sleepMs(unsigned) {assert(false);}
};
static void scenario(unsigned mode) {
    using namespace nx_q6;
    auto *b=new Bus();
    Session<Bus> session(*b,b->drv);
    switch(mode) {
        case 1:b->valid=false;break;
        case 2:b->qmp[11]=b->qmp[12]=Aoss::Up;break;
        case 3:b->d[0]=4;break;
        case 4:b->occupied=true;break;
        case 5:b->allowMap=false;break;
        case 6:b->ack=false;break;
        case 7:b->token=1;break;
        case 8:b->lost=true;break;
        case 9:b->qmp[48]=4;break;
        case 10:b->drv.touchAddress=0;break;
        case 11:b->skipKick=true;break;
        case 12:b->skipRing=true;break;
    }
    const auto status=session.prepare(39,b->mem);
    assert(session.link.kicks==b->kicks);
    assert((status==Status::Prepared)==(mode==0));
    assert(!b->held && b->kicks<=1 && b->flips<=1 && !b->grants);
    if(!mode) {
        assert(b->rings==1 && b->locks==4 && session.verify());
        assert(b->ap[0]==0x504d5324 && b->ap[3]==0x10010 && b->ap[9]==0);
        b->valid=false;
        assert(!session.verify() && !session.verify());
    } else {
        assert(!b->rings && !session.verify());
        if(mode<6 || mode==9 || mode==10)assert(!b->flips && !b->kicks && !b->locks);
        if(mode==11)assert(status==Status::Link && !b->locks);
        if(mode==12)assert(status==Status::Binding && !b->notified);
    }
    assert(session.close(39,false)==Close::Unverified && b->drv.owned(Drv2::Free));
    assert(session.prepare(40,b->mem)==Status::Retired);
    delete b;
}

// Simulate peer changes at the boundary between publication and IPCC.
// Normal ACKs can arrive in kick() itself or after a poll.
struct ChannelBus : Bus {
    enum Fault { Delayed, ExternalUp, EarlyAck, ApBusy, PeerBusy, RemapSender,
                 RemapRam, RemapBeforeOpen, RemapBeforeKick, RemapAfterKick,
                 Alias, Reused, WaitLoss } fault;
    explicit ChannelBus(Fault f) : fault(f) {
        if (fault==Alias) sender=ram+1;
        if (fault==Reused) notified=true;
        if (fault==Delayed || fault==WaitLoss) ack=false;
    }
    bool mapSender() {
        if (fault==RemapRam) ram=mem;
        return true;
    }
    template<class Ready> bool openChannel(Ready ready) {
        if (fault==ExternalUp) {qmp[11]=Aoss::Up;return false;}
        if (fault==RemapBeforeOpen) ram=mem;
        if (!Bus::openChannel(ready)) return false;
        if (fault==ApBusy) qmp[74]=64;
        if (fault==PeerBusy) qmp[48]=8;
        if (fault==RemapSender) sender=ipcc+4;
        return true;
    }
    template<class Ready> bool kick(Ready ready) {
        if (fault==RemapBeforeKick) sender=ipcc+4;
        if (fault==EarlyAck) qmp[12]=Aoss::Up;
        const bool sent=Bus::kick(ready);
        if (fault==RemapAfterKick) sender=ipcc+4;
        return sent;
    }
    bool wait(unsigned step) {
        assert(step==1);
        if (fault==WaitLoss) sender=ipcc+4;
        qmp[12]=Aoss::Up;
        return true;
    }
};

static void channel() {
    using namespace nx_q6;
    using C=ChannelBus;
    for (unsigned i=0;i<=C::WaitLoss;++i) {
        C b{C::Fault(i)};
        Session<C> session(b,b.drv);
        const bool ok=i==C::Delayed;
        assert((session.prepare(40,b.mem)==Status::Prepared)==ok);
        assert(session.link.kicks==b.kicks && b.kicks==unsigned(ok || i==C::RemapAfterKick || i==C::WaitLoss));
        assert(b.flips==unsigned(i!=C::ExternalUp && i!=C::RemapRam && i!=C::RemapBeforeOpen &&
                                 i!=C::Alias && i!=C::Reused));
        assert(b.rings==unsigned(ok) && (ok || (!b.locks && !b.ap[0])));
        b.sender=b.ipcc;
        b.ram=b.qmp;
        b.qmp[12]=Aoss::Up;
        assert(session.close(40,false)==(ok ? Close::Verified : Close::Unverified));
        assert(session.finalObserved==ok && b.drv.owned(Drv2::Free));
        assert(session.prepare(41,b.mem)==Status::Retired);
    }
}

static void closing(unsigned mode) {
    using namespace nx_q6;
    auto *b=new Bus();
    Session<Bus> session(*b,b->drv);
    assert(!session.observationStamp());
    assert(session.prepare(39,b->mem)==Status::Prepared && session.verify());
    assert(session.observationStamp()==39);
    assert(!b->drv.owned(Drv2::Adsp) && !b->drv.release(Drv2::Adsp));
    assert(!b->drv.release(Drv2::ResidentQ6) && !b->drv.acquire(Drv2::Monitor));
    assert(session.close(40,false)==Close::Stale && b->live());
    const unsigned locks=b->locks;
    switch(mode) {
        case 1:b->qmp[12]=AopLink::Down;break;
        case 2:b->qmp[74]=64;break;
        case 3:b->qmp[48]=8;break;
        case 4:b->ap[9]=1;break;
        case 5:b->token=2;break;
        case 6:b->valid=false;break;
        case 7:b->interruptAt=locks+2;break;
        case 8:b->drv.owner=Drv2::Adsp;break;
        case 9:break; // outstanding TCS transaction
        case 10:b->sender=b->ipcc+4;break;
        case 11:
            b->ram=b->mem;
            assert(!session.observationStamp());
            b->ram=b->qmp; // Restoring a revoked pointer cannot revive the binding.
            break;
    }
    const auto rc=session.close(39,mode==9);
    assert(rc==(mode==0 ? Close::Verified : mode==8 ? Close::Lost :
                mode==9 ? Close::Retained : Close::Unverified));
    assert(session.finalObserved==(mode!=6 && mode<8));
    if (mode>=10) assert(b->locks==locks);
    if (mode==1) assert(session.finalState==Aoss::Closed && session.finalMail.ack==AopLink::Down);
    if (mode==2) assert(session.finalState==Aoss::Busy && session.finalMail.pending==64);
    if (mode==3) assert(session.finalState==Aoss::Busy && session.finalMail.peerPending==8);
    if (!mode || mode==7) {
        assert(session.checked==Smp2pEndpoint::Result::Ok && b->locks==locks+2);
        assert(session.finalState==(!mode ? Aoss::Open : Aoss::Closed));
        assert(session.finalMail.ack==(!mode ? Aoss::Up : AopLink::Down));
    }
    assert(session.status==Status::Retired && !session.observationStamp() && !session.verify() && !b->held);
    assert(session.close(39,false)==Close::Stale && session.prepare(40,b->mem)==Status::Retired);
    assert(b->flips==1 && b->kicks==1 && b->rings==1 && b->ap[0]==0x504d5324);
    if (mode==8) assert(b->drv.owned(Drv2::Adsp) && b->locks==locks);
    else if (mode==9) assert(b->drv.owned(Drv2::ResidentQ6) && b->locks==locks);
    else {
        assert(b->drv.owned(Drv2::Free) && !b->drv.acquire(Drv2::ResidentQ6));
        Drv2::Preparation next(b->drv);
        assert(next.acquire() && !next.acquire());
        assert(!session.observationStamp());
        b->valid=true;
        b->qmp[12]=Aoss::Up;
        assert(!session.verify() && session.close(39,false)==Close::Stale && next.owned());
        assert(next.release() && !next.acquire() && !next.release());
    }
    delete b;
}

static void collision() {
    using namespace nx_q6;
    auto *b=new Bus();
    assert(b->drv.acquire(Drv2::Adsp));
    Session<Bus> session(*b,b->drv);
    assert(session.prepare(39,b->mem)==Status::Busy && !b->flips && !b->locks);
    assert(session.close(39,false)==Close::Stale && b->drv.release(Drv2::Adsp));
    assert(session.prepare(40,b->mem)==Status::Retired);

    Session<Bus> first(*b,b->drv);
    assert(first.prepare(41,b->mem)==Status::Prepared);
    b->drv.owner=Drv2::Free; // Inject a revoked local reservation.
    assert(!first.verify());
    Drv2::Preparation replacement(b->drv);
    assert(replacement.acquire() && first.close(41,false)==Close::Lost);
    assert(!first.finalObserved && !first.verify() && replacement.owned() && replacement.release());
    delete b;
}
static uint64_t nowMs;
static bool granted, revokeOnRead;
static void cpu0Handoff() {
    using namespace nx_resident_smp;
    static nx_resident_page p{};
    for (unsigned fault=0;fault<18;++fault) {
        p.online=2; p.cpu0_release_requested=1; p.cpu0_off_failed=0;
        p.stop=0; p.display_ack=1; p.request=p.answer=0;
        p.magic=NX_SERVICE_MAGIC; p.version=1; p.size=sizeof(p);
        p.base=0x880000000ull; p.span=0x380000000ull;
        Snapshot s{};
        s.count=s.available=cores;
        s.boot=0x81000200;
        for (unsigned i=0;i<cores;++i) {
            s.target[i]=physical[i];
            s.seen[i]=0x81000000|physical[i];
            s.step[i]=i==1 ? 0 : 7;
        }
        s.timer[0]=77;
        nx_q6::Cpu0Sample first{},last{};
        first.record(s,p,fault!=16);
        ++s.timer[0];
        switch (fault) {
        case 1: --s.timer[0]; break;
        case 2: p.online=1; break;
        case 3: p.cpu0_release_requested=0; break;
        case 4: p.cpu0_off_failed=-1; break;
        case 5: p.stop=1; break;
        case 6: s.boot=0x81000000; break;
        case 7: s.step[0]=6; break;
        case 8: s.seen[0]=0x81000100; break;
        case 9: s.psci[0]=-1; break;
        case 10: s.fail[0]=1; break;
        case 11: s.target[0]=0x100; break;
        case 12: s.timer[0]=0; break;
        case 13: --s.available; break;
        case 14: p.display_ack=0; break;
        case 15: p.base+=4096; break;
        case 16: break; // SMP unavailable during the first sample.
        case 17: p.answer=1; break;
        }
        last.record(s,p,true);
        assert(last.progressed(first)==(fault==0));
        assert(!last.progressed(nx_q6::Cpu0Sample{}));
    }
}
static uint64_t clockMs() {
    if (revokeOnRead) granted=false;
    return nowMs;
}
static void observations() {
    nx_q6::Supply power{};
    for (unsigned i=1;i<8;i++)assert(!power.observe(3800,true,i*5000,i*5000+5));
    assert(!power.observe(3600,true,40000,40000) && !power.good);
    assert(!power.observe(3800,false,45000,45000) && !power.good);
    assert(!power.observe(3800,true,50000,50000) && power.good==1);
    assert(!power.observe(3800,true,50000,50001) && !power.good);
    assert(!power.observe(3800,true,56000,55999) && !power.good);
    assert(!power.observe(3800,true,56000,57000) && !power.good);
    assert(!power.observe(3800,true,60000,60999) && power.good==1);
    for (unsigned i=1;i<8;i++)assert(power.observe(3800,true,60000+i*5000,60000+i*5000+5)==(i==7));
    assert(!power.ready(94999) && power.ready(95000) && power.ready(95999) && !power.ready(96000));
    assert(!power.observe(3800,true,100000,100001) && !power.ready(100001));

    // The real owner must see a new bracketed sample after enrollment.
    AdspSupplyReader reader;
    AdspOwnership owner;
    granted=true;
    nowMs=100001;
    assert(!reader.bind(power.observations,owner,clockMs).read);
    auto check=[](void *,uint64_t g){return granted && g==19;};
    assert(owner.arm(19,{nullptr,check,check,check}));
    auto provider=reader.bind(power.observations,owner,clockMs);
    assert(provider.owner==&owner && provider.read && !reader.bind(power.observations,owner,clockMs).read);
    AdspSupplyProvider::Sample out{};
    auto read=[&] {return provider.read(provider.context,out);};
    assert(!read() && !out.coherent);
    assert(!power.observe(3936,true,105000,105011));
    nowMs=105011;
    assert(read() && out.coherent && out.generation==19 && out.sampledMs==105000 && out.cellMv==3936);
    assert(!power.ready(nowMs));
    nowMs=105999; assert(read() && out.sampledMs==105000);
    nowMs=106000; assert(!read() && !out.generation && !out.cellMv);
    for (unsigned i=0;i<8;++i) {
        nowMs+=5000;
        assert(!power.observe(3986,true,nowMs,nowMs) && read() && !power.ready(nowMs));
    }
    assert(!power.observe(0,false,0,nowMs) && !read());
    assert(!power.observe(3986,true,nowMs,nowMs+1) && !read());
    nowMs+=5000;
    assert(!power.observe(4651,true,nowMs,nowMs) && !read());
    nowMs+=5000;
    assert(!power.observe(3986,true,nowMs,nowMs) && read());
    revokeOnRead=true;
    assert(!read() && !out.coherent);
    revokeOnRead=false; granted=true;
    assert(!read() && !reader.bind(power.observations,owner,clockMs).read);
}
int main() {
    cpu0Handoff();
    observations();
    for(unsigned i=0;i<=12;++i)scenario(i);
    channel();
    for(unsigned i=0;i<=11;++i)closing(i);
    collision();
    puts("PASS 18 physical CPU0 cases, supply qualification, 13 Q6 preparations, 13 QMP cases, 12 close cases, isolated DRV2 reservation");
}
