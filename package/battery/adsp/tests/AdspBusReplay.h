// SPDX-License-Identifier: BSD-2-Clause-Patent
// Drive the real boot sequence and BCM transport against a register model.
#pragma once
#include "../AdspBusPlatform.h"
#include "AdspBcmFixture.h"
#include "AdspRamFixture.h"
#include "PasReplay.h"

namespace bcm_fixture {
struct Peer : Replay {
    Bus &regs;
    AdspMemory<AdspTestSink> *placement=nullptr;
    bool refuseRaise=false;
    explicit Peer(Bus &hardware,const FirmwarePair &firmware) : Replay{firmware}, regs(hardware) {}
    void check() {
        assert(regs.restored() && regs.epoch==42);
        scm=regs.actual[A::CE0]!=0;
        lpass=regs.actual[A::LP0]!=0;
        assert(scm==(regs.actual[A::SN3]!=0));
        assert(regs.actual[A::ACV]==((scm || lpass) ? 0x20000009u : 0x20000008u));
        assert(regs.actual[A::MC0]==((scm || lpass) ? 0x2fffffffu : orig[A::MC0]));
    }
    bool prepareQ6() {
        check();
        return !lpass && Replay::prepareQ6();
    }
    bool place(unsigned id,uint32_t address,const uint8_t *source,uint32_t count) {
        if (placement && !placement->place(id,address,source,count,[&] {
            return owner && regs.ownsBcm(42);
        })) return false;
        return Replay::place(id,address,source,count);
    }
    bool request(bool value) {
        check();
        return Replay::request(value);
    }
    bool raise() {
        check();
        assert(lpass && !scm);
        return !refuseRaise && Replay::raise();
    }
    bool releaseProxies() {
        check();
        assert(lpass);
        return Replay::releaseProxies();
    }
    AdspBoot::Reply pas(AdspBoot::Op op,unsigned id,uint64_t a,uint64_t b) {
        check();
        if (op==AdspBoot::Auth || (id==AdspBoot::Dsp && op!=AdspBoot::Shutdown)) assert(lpass);
        return Replay::pas(op,id,a,b);
    }
    bool retirePeer() {
        check();
        return Replay::retirePeer();
    }
};

inline void runBoot(const FirmwarePair &pair) {
    using Boot=AdspBoot;
    constexpr uint64_t base=0x8c0004000ULL;
    AdspTestSink sink;
    AdspMemory<AdspTestSink> memory(sink);
    for (unsigned which=0; which<18; ++which) {
        Bus regs; Peer peer(regs,pair); auto db=database();
        // Replay placement and independent readback in the successful boot.
        if (!which) peer.placement=&memory;
        Drv2 ap{};
        assert(ap.acquire(Drv2::Touch) && ap.finishTouch(which==15 ? 0 : 0x41600));
        assert(ap.acquire(which==16 ? Drv2::Wcn : Drv2::Adsp));
        auto grant=regs.proof();
        if (which==14) grant.claim=nullptr;
        if (which==17) grant.generation++;
        Nx769jBcmPort<Bus> port(regs,ap,grant);
        AdspBusPlatform<Peer,decltype(port)> platform(peer,port,db);
        if (which >= 1 && which <= 6) peer.fail=which;
        if (which==7 || which==8) peer.result=Boot::Started;
        if (which==9) peer.refuseRaise=true;
        if (which==10) regs.untrusted=true;
        if (which==11) regs.delayed=true;
        if (which==12) peer.result=Boot::Waiting;
        if (which==13) peer.stopAck=false;
        const auto rc=platform.start(pair,base,0x80000000);
        assert(platform.start(pair,base,0x80000000)==Boot::Refused);
        if (which==10 || which>=14) {
            assert(rc==Boot::Refused && !regs.writes && !peer.calls && !platform.held());
            continue;
        }
        if (which==11) {
            assert(rc==Boot::Uncertain && platform.held() && platform.pending() &&
                   !peer.calls && regs.issued==1 && !regs.clearCount);
            continue;
        }
        if (which==12) {
            assert(rc==Boot::NoReady && platform.held() && platform.paths()==A::Shared &&
                   platform.boot().pinned==3 && platform.stop()==Boot::Refused);
            continue;
        }
        if (which==9) assert(rc==Boot::Proxy && peer.released && !peer.on);
        else if (which>=1 && which<=6) {
            const auto expected = which < 3 ? Boot::DtbLoad : which == 3 ? Boot::DtbAuth :
                                  which < 6 ? Boot::DspLoad : Boot::DspAuth;
            assert(rc==expected && !peer.on && !platform.boot().pinned);
        } else {
            assert(rc==Boot::Ready && peer.loads==56 && peer.bytes==67684441 && platform.held());
            if (!which) {
                auto &ram=sink.mapper;
                assert(ram.writes==56 && ram.reads==56 && ram.tails==2);
                NxAdspPlan plan{};
                assert(nx_adsp_parse("adsp",pair.dsp.bytes,NxAdspHeaderBytes,&plan)==NxAdspOk);
                assert(plan.items[21].address==0x9f1f7000 && plan.items[21].memory_size==82);
                assert(plan.items[51].address==0xa0c00000 && plan.items[51].memory_size==80855);
                uint32_t previous=NX_ADSP_DTB_BASE+NxAdspConfigBytes;
                for (unsigned i=1;i<=plan.last_load_program;++i) {
                    const auto &item=plan.items[i];
                    for (auto at=previous;at<item.address;++at) assert(*ram.at(at)==0xbb);
                    previous=item.address+item.memory_size;
                }
                std::puts("PASS 56 exact placements and readbacks, DSP segments 21 and 51, all gaps intact");
            }
            assert(platform.paths()==((which==7 || which==8) ? unsigned(A::Lpass) : 0u));
            if (which==7) {
                peer.result=Boot::HandedOver;
                assert(platform.handover()==Boot::Ready && !platform.paths());
                assert(platform.handover()==Boot::Refused);
            }
            if (which==13) {
                assert(platform.stop()==Boot::StopFailed && platform.held() && !peer.shutdown);
                continue;
            }
            assert(platform.stop()==Boot::Stopped && peer.shutdown==136);
            assert(platform.stop()==Boot::Refused && !peer.on);
        }
        assert(!platform.held() && !platform.pending() && !platform.paths() && regs.restored());
        assert(ap.owned(Drv2::Adsp) && ap.release(Drv2::Adsp));
        for (unsigned i=0;i<8;++i) assert(regs.actual[i]==orig[i]);
    }
    std::puts("PASS 18 signed-pair boot and retirement scenarios with BCM register replay");
}
} // namespace bcm_fixture
