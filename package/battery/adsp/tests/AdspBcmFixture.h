// SPDX-License-Identifier: BSD-2-Clause-Patent
// Register replay with independent v3 constants and an emulated prior writer.
#pragma once
#include "../AdspBcmOwner.h"
#include "../Nx769jBcmPort.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>

namespace bcm_fixture {
using namespace nx769j_power;
using A = AdspBandwidth;
using B = AdspBcm;
using Reply = B::Reply;
using Result = B::Result;
constexpr unsigned addr[] = {0x50050,0x50034,0x5001c,0x50010,0x50008,0x50004,0x50000,0x50068};
constexpr unsigned orig[] = {0,0,0,0x20004001,0x20000001,0x2113e6ac,0x2113e6ac,0x20000008};

static CmdDb database() {
    static uint32_t words[CmdDbSize/4]{};
    constexpr unsigned names[] = {0x30434d,0x304853,0x314853,0x304e53,0x334e53,0x304543,0x30504c,0x564341};
    constexpr unsigned offsets[] = {0,4,8,16,28,52,80,104};
    constexpr unsigned units[] = {4200000,4200000,4200000,530000,530000,7935,2400000,1};
    constexpr unsigned aux[] = {16,0x10040,0x10040,0x30010,0x30008,0x60008,0xa0040,0xc0000};
    words[1]=0x0c0330db; words[2]=5; words[3]=(8u<<16)|192;
    auto *row=words+36;
    for (unsigned i=0;i<8;++i) {
        row[i*6]=names[i]; row[i*6+4]=0x50000+offsets[i]; row[i*6+5]=(i<<19)|8;
        row[48+i*2]=units[i]; row[49+i*2]=aux[i];
    }
    return {words,0};
}

struct Bus {
    uint32_t regs[0x1300/4]{}, actual[8]{};
    uint64_t epoch=42;
    unsigned writes=0, issued=0, clearCount=0, samples=0, polls=0;
    unsigned ignore=0, lose=0, refuse=0, checks=0, badResponse=0, changed=0;
    bool delayed=false, untrusted=false, corrupt=false, partial=false;
    B::Batch programmed{};
    uint32_t &reg(unsigned at) { assert(at < 0x1300 && !(at&3)); return regs[at/4]; }
    Bus() {
        reg(0)=0x30200; reg(0xd00)=0x80; reg(0xd04)=0x80;
        reg(0xd28)=reg(0xfc8)=reg(0x1268)=1;
        reg(0xd24)=reg(0xfc4)=0x10000;
        reg(0xd20)=0x222; reg(0xfc0)=0x30;
        reg(0xd34)=0x10108; reg(0xd38)=0x41608; reg(0xd3c)=7;
        for (unsigned i=0;i<8;++i) {
            actual[i]=orig[i];
            reg(0xfd4+24*i)=0x10008;
            reg(0xfd8+24*i)=0x30000+i*4;
            reg(0xfdc+24*i)=17+i;
        }
    }
    uint64_t claimBcm(B::State &s) {
        for (unsigned i=0;i<8;++i)
            s.rows[i]={addr[i],orig[i],untrusted ? B::Source::ReadResponse : B::Source::OwnedActive};
        return epoch;
    }
    bool dropBcm(uint64_t gen) {
        assert(ownsBcm(gen) && restored());
        epoch=0;
        return true;
    }
    bool ownsBcm(uint64_t gen) { return epoch && gen==epoch; }
    BcmHandoff proof() {
        return {this,epoch,
            [](void *ctx,uint64_t gen) { return static_cast<Bus *>(ctx)->ownsBcm(gen); },
            [](void *ctx,uint64_t gen,B::State &s) { return static_cast<Bus *>(ctx)->claimBcm(s)==gen; },
            [](void *ctx,uint64_t gen,const B::Batch &b) { return static_cast<Bus *>(ctx)->approveBcm(gen,b); },
            [](void *ctx,uint64_t gen) { return static_cast<Bus *>(ctx)->dropBcm(gen); }};
    }
    bool approveBcm(uint64_t gen,const B::Batch &b) {
        assert(ownsBcm(gen) && b.count && b.count<=8);
        if (checks==1 && changed) reg(changed)^=changed==0xd00 ? 2u : 1u;
        return ++checks!=refuse;
    }
    uint32_t read(unsigned at) { assert(epoch); return reg(at); }
    void delay(unsigned t) { assert(t==10 && epoch); ++polls; }
    unsigned index(uint32_t a) {
        for (unsigned i=0;i<8;++i) if (addr[i]==a) return i;
        assert(false); return 8;
    }
    void complete() {
        for (unsigned i=0;i<programmed.count;++i) {
            const auto c=programmed.commands[i];
            reg(0xfe0+i*24)=partial && i==0 ? 0x100 : 0x10101;
            actual[index(c.address)]=(c.data & ~0x40000000u) ^ unsigned(corrupt);
        }
        reg(0xfc8)=1; reg(0xd04)|=2;
    }
    void write(unsigned at,uint32_t v) {
        assert(epoch);
        const bool first=at==0xd20 || at==0xd24 || at==0xd2c || at==0xd34 || at==0xd38;
        const bool second=at==0xfc0 || at==0xfc4 || at==0xfcc ||
            (at>=0xfd4 && at<=0xfdc+7*24 && (at-0xfd4)%24<=8);
        assert(first || second || at==0xd00 || at==0xd08);
        if (++writes==ignore) return;
        if (at==0xd08) {
            assert((v==1 || v==2) && (reg(0xd04)&v));
            reg(0xd04)&=~v;
            if (v==2) ++clearCount;
        } else reg(at)=v;
        if (at==0xd24 && v==0x1010000) {
            assert(reg(0xd20)==0 && reg(0xd34)==0x108 && reg(0xd2c)==1 && !reg(0xfcc));
            const auto id=index(reg(0xd38)); assert(id==samples%8);
            reg(0xd44)=actual[id] ^ unsigned(++samples==badResponse);
            reg(0xd40)=0x10101; reg(0xd04)|=1;
        }
        if (at==0xfc4 && v==0x1010000) {
            ++issued;
            assert(!reg(0xd2c) && reg(0xfcc) && (reg(0xd00)&2));
            programmed={};
            for (unsigned i=0;i<8 && (reg(0xfcc)&(1u<<i));++i) {
                assert(reg(0xfd4+24*i)==0x10108);
                auto &c=programmed.commands[programmed.count++];
                c={reg(0xfd8+24*i), reg(0xfdc+24*i), (reg(0xfc0)>>i)&1};
                assert(c.wait==((c.data>>30)&1));
            }
            assert(reg(0xfcc)==(1u<<programmed.count)-1);
            if (delayed) reg(0xfc8)=0;
            else complete();
        }
        if (writes==lose) epoch=0;
    }
    bool restored() {
        const Bus idle;
        for (unsigned i=0;i<0x1300;i+=4) {
            if (i==0xd40 || i==0xd44 || (i>=0xfe0 && i<=0xfe0+24*7 && (i-0xfe0)%24==0)) continue;
            if (reg(i)!=idle.regs[i/4]) return false;
        }
        return true;
    }
};

using Slot = AdspBcmSlot<Bus>;
using Owner = AdspBcmOwner<Bus>;
using Tx = AdspBandwidthTransaction<Owner>;
} // namespace bcm_fixture
