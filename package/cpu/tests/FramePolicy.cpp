// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AdaptiveEpss.h"
#include "../../gpu/FrameBandwidth.h"
#include "../../gpu/FrameManifest.h"
#include <cassert>
#include <cstdio>
#include <random>

using namespace nx769j_frame;

static void caps() {
    nx769j_bcl::Guard supply{};
    supply.banks[1].mv = 3800;
    supply.enabled = true;
    supply.band = nx769j_bcl::Normal;
    int temperatures[] = {400,430,440,450,480};
    int busy[] = {100,95,82,0};
    Demand policy{};
    auto tick = [&](bool active=true, bool finger=false, bool good=true) {
        policy.update(supply, temperatures, good, busy, active, finger);
        assert(!policy.ceiling[0]);
    };
    auto base = [&]() {
        for (unsigned d=1; d<=3; ++d) assert(policy.ceiling[d]==BaseKHz);
        assert(!policy.l3KHz);
    };
    for (unsigned i=0; i<8; ++i) {
        supply.good=i;
        tick(true,true);
        base();
    }
    supply.good=8;
    tick(); base();
    tick();
    assert(policy.ceiling[1]==MidKHz && policy.ceiling[2]==MidKHz && policy.l3KHz==1200000);
    tick();
    assert(policy.ceiling[1]==TopKHz && policy.ceiling[3]==BaseKHz && policy.l3KHz==1555200);
    temperatures[4]=550;
    tick(); assert(policy.ceiling[1]==MidKHz);
    temperatures[4]=580;
    tick(); base();
    temperatures[4]=550;
    tick(true,true); base();
    temperatures[4]=490;
    tick(true,true); assert(policy.ceiling[3]==MidKHz);
    tick(false); base();
    for (int &t: temperatures) {
        int save=t;
        t=-401; tick(true,true); base();
        t=save;
    }
    tick(true,true,false); base();
    supply.banks[1].mv=3650;
    tick(true,true); base();
    supply.banks[1].mv=3800;
    supply.band=nx769j_bcl::Third;
    tick(true,true); base();
    supply.band=nx769j_bcl::Normal;
    busy[1]=-1; busy[2]=101;
    tick(true,true);
    assert(policy.ceiling[1]==BaseKHz && policy.ceiling[2]==BaseKHz);
    supply.banks[0].tripped=true;
    tick(true,true); base();
}

static void l3() {
    using namespace nx769j_l3vote;
    uint32_t regs[128]{};
    regs[0]=1;
    for (unsigned i=0;i<18;++i)
        regs[kRegLut/4+i]=rowRaw((i==17 ? 106 : 19+i*5)*19200);
    auto &row=regs[kRegVote/4];
    row=3;
    Level3 voter{};
    unsigned writes=0;
    bool stuck=false;
    auto vote=[&](unsigned khz) {
        return voter.request(khz,[&](unsigned off) { assert(off<512); return regs[off/4]; },
            [&](unsigned off,unsigned value) {
                assert(off==kRegVote && value>=3 && value<=12);
                ++writes;
                if (!stuck) row=value;
            });
    };
    assert(vote(0) && !voter.armed);
    assert(vote(1555200) && row==12 && writes==1);
    assert(vote(1555200) && writes==1);
    assert(vote(1200000) && row==8);
    assert(vote(0) && row==3 && writes==3);
    row=7;
    assert(!vote(1555200) && voter.failed && writes==3);
    row=3;
    assert(!vote(1555200));
    voter={}; stuck=true;
    assert(!vote(1200000) && voter.failed && writes==4);
    voter={}; stuck=false;
    regs[kRegLut/4+2]=UINT32_MAX;
    assert(!vote(1555200) && writes==4);
}

static void routes() {
    struct {
        unsigned bandwidth_count=7, ddr_count=3, ddr_wait_mask=7;
        unsigned ddr_addresses[3]={0x50004,0x50000,0x50068},ddr_data[7][3]{};
    } t;
    const uint32_t word=nx769j_l3vote::voteWord(10687500/1050,true,true,false);
    t.ddr_data[4][0]=t.ddr_data[4][1]=word;
    t.ddr_data[4][2]=0x60000004u;
    assert(Bandwidth::supported(t));
    for (auto &w:t.ddr_data[4]) {
        w^=1; assert(!Bandwidth::supported(t)); w^=1;
    }
    Bandwidth bw{};
    auto sample=[&](unsigned n,unsigned age=0,unsigned mv=3800) {
        return bw.demand(Vote::Render,mv,500,n*10000000ull+age,n*10000000ull,n,n*80000);
    };
    assert(!sample(1) && !sample(2) && sample(3));
    assert(sample(3,31000000) && !sample(3,32000000));
    assert(!sample(8) && !sample(9) && sample(10) && !sample(11,0,3650));
    assert(!sample(12) && !sample(13) && sample(14) && !sample(12));
    unsigned calls=0, last=0;
    Vote policy;
    auto send=[&](unsigned level,bool high) {
        ++calls;
        last=level*10+unsigned(high);
        return Vote::Accepted;
    };
    assert(bw.transition(policy,Vote::Render,false,send) && calls==1 && last==60);
    assert(bw.transition(policy,Vote::Render,true,send) && calls==2 && last==61);
    assert(bw.transition(policy,Vote::Render,true,send) && calls==2);
    assert(bw.transition(policy,Vote::Render,false,send) && calls==3 && last==60);
    assert(bw.transition(policy,Vote::Touch,true,send) && calls==4 && last==110);
    assert(bw.transition(policy,Vote::Render,false,send));
    auto refuse=[&](unsigned level,bool high) {
        if (level==Vote::Render && high) return Vote::RefusedBeforeSend;
        assert(!high && level==Vote::Floor);
        return send(level,high);
    };
    assert(!bw.transition(policy,Vote::Render,true,refuse));
    assert(last==10 && policy.current==Vote::Floor && !bw.raised);
    Vote second;
    assert(bw.transition(second,Vote::Render,true,send));
    auto fail=[&](unsigned,bool) { ++calls; return Vote::Uncertain; };
    unsigned before=calls;
    assert(!bw.transition(second,Vote::Render,false,fail) && !second.current && calls==before+1);
    assert(!bw.transition(second,Vote::Floor,false,send) && calls==before+1);
}

static void manifest() {
    struct Entry { uint64_t vm_handle; };
    struct { unsigned count; Entry entries[160]; } m{};
    std::mt19937_64 gen(769);
    unsigned linear=0, indexed=0, checks=0;
    static_assert(sizeof(ManifestIndex)<=232);
    for (unsigned n=0;n<=160;++n) {
        m.count=n;
        for (unsigned j=0;j<n;++j)
            m.entries[j].vm_handle=j%5 ? gen() : j%11;
        for (unsigned maps:{1u,7u,8u,256u}) {
            ManifestIndex idx(m,maps);
            for (unsigned j=0;j<maps;++j) {
                uint64_t h=j<n ? m.entries[j].vm_handle : gen();
                unsigned pos=idx.first(h);
                for (unsigned i=0;i<n;++i) {
                    ++linear;
                    if (pos==i) { ++indexed; pos=idx.next(i); }
                    else assert(m.entries[i].vm_handle!=h);
                }
                assert(pos==n);
                ++checks;
            }
        }
    }
    assert(indexed<linear/4);
    printf("PASS %u manifest lookups, %u linear and %u indexed comparisons\n",checks,linear,indexed);
}

int main() {
    caps(); l3(); routes(); manifest();
    puts("PASS EPSS, L3 readback, GMU bandwidth and fault paths");
}
