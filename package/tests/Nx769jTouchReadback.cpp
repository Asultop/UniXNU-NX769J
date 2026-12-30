// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../drivers/Nx769jTouchReadback.h"
#include "../drivers/Nx769jLpassOwner.h"
#include <cassert>
#include <cstdio>
#include <cstring>

namespace {
using namespace nx769j_power;
struct Port {
    uint32_t regs[0x1300 / 4]{};
    unsigned writes = 0, submitted = 0, responses = 0;
    bool grant = true, ok = true, timeout = false, zero = false, torn = false;
    bool untagged = false, drift = false;
    bool calibrated = false;
    uint32_t lp = 0;
    // Timestamped VOTES pairs in R311 and R312. The last 16 words
    // were all zero on both boots. Keep them distinct from a rail grant.
    uint32_t original[27] = {0,0,3,0,0,0,0x20004001,0x20000001,
                             0x2113e6ac,0x2113e6ac,0x20000008};
    uint64_t stamp = 29;
    mutable unsigned checksToLoss = 0;
    const uint32_t *inventory = nullptr;
    unsigned drop = 0, revoke = 0, address = 0x41600;
    uint32_t &reg(unsigned at) {
        assert(at < sizeof(regs) && !(at&3));
        return regs[at/4];
    }
    Port() {
        reg(0)=0x30200;
        reg(0xd28)=reg(0xfc8)=reg(0x1268)=1;
        reg(0xd00)=0x82;
        reg(0xd04)=0x80;
        reg(0xd20)=0x222;
        reg(0xd24)=0x10000;
        reg(0xd34)=0x10108;
        reg(0xd38)=0x42a00;
        reg(0xd3c)=0x12345;
    }
    bool live() const { return ok && grant; }
    bool owned() const { return grant; }
    uint64_t observationStamp() const {
        if (checksToLoss && !--checksToLoss) return 0;
        return stamp;
    }
    unsigned touchAddress() const { return address; }
    void delay(unsigned us) const { assert(us==10); }
    uint32_t read(unsigned at) {
        assert(grant && at != 0xd3c);
        if (at==0xd44) {
            assert(reg(0xd04)&1);
            ++responses;
            if (torn && responses==1) return 0;
        }
        return reg(at);
    }
    void write(unsigned at, uint32_t value) {
        assert(grant);
        assert(at==0xd00 || at==0xd08 || at==0xd20 || at==0xd24 ||
               at==0xd2c || at==0xd34 || at==0xd38);
        if (++writes==drop) return;
        if (at==0xd08) {
            assert(value==1 && (reg(0xd04)&1));
            reg(0xd04)&=~1u;
        } else {
            reg(at)=value;
        }
        if (at==0xd24 && (value&(1u<<24))) {
            assert(reg(0xd34)==0x108);
            if (submitted<3) assert(reg(0xd38)==0x41600+4*submitted);
            else if (submitted<57) assert(inventory && reg(0xd38)==inventory[(submitted-3)%27]);
            else assert(calibrated && submitted<59 && reg(0xd38)==0x50050);
            assert(!reg(0xd20) && reg(0xd2c)==1 && reg(0xd28)==1 && (reg(0xd00)&1));
            constexpr uint32_t words[]={3200,1,7};
            const uint32_t word = submitted<3 ? words[submitted] : (submitted-3)%27;
            reg(0xd44)=zero ? 0 : word|(untagged ? 0 : 0x80000000u);
            if (calibrated && submitted>=3) {
                reg(0xd44)=submitted<57 ? original[(submitted-3)%27] : lp;
            }
            if (drift && submitted==31) ++reg(0xd44);
            ++submitted;
            reg(0xd40)=0x10101;
            if (timeout) reg(0xd28)=0;
            else reg(0xd04)|=1;
        }
        if (writes==revoke) grant=false;
    }
    bool cold() {
        return reg(0xd00)==0x82 && reg(0xd04)==0x80 && reg(0xd20)==0x222 &&
            reg(0xd24)==0x10000 && reg(0xd28)==1 && !reg(0xd2c) &&
            reg(0xd34)==0x10108 && reg(0xd38)==0x42a00 && reg(0xd3c)==0x12345;
    }
};
struct LpassPort : Port {
    unsigned nwrite=0, lose=0, ignore=0, transfers=0, stall=0, corrupt=0;
    LpassPort() {
        calibrated=true;
        reg(0xfc4)=0x10000;
        reg(0xfc0)=0x30;
        reg(0xfd4)=0x10008;
        reg(0xfd8)=0x30030;
        reg(0xfdc)=0x11223344;
    }
    void write(unsigned at,uint32_t value) {
        if (at<0xfc0 && (at!=0xd08 || value==1)) {
            Port::write(at,value);
            return;
        }
        assert(grant && (at==0xd08 || at==0xfc0 || at==0xfc4 ||
            at==0xfcc || at==0xfd4 || at==0xfd8 || at==0xfdc));
        if (++nwrite==ignore) return;
        if (at==0xd08) {
            assert(value==2 && (reg(0xd04)&2));
            reg(0xd04)&=~2u;
        } else {
            reg(at)=value;
        }
        if (at==0xfc4 && value==0x1010000) {
            assert(reg(0xfd4)==0x10108 && reg(0xfd8)==0x50050 && transfers<2);
            assert(reg(0xfc0)==1 && reg(0xfcc)==1 && reg(0xfc8)==1 && (reg(0xd00)&2));
            assert(reg(0xfdc)==(transfers ? 0x40000000u : 0x60004001u));
            ++transfers;
            lp=(reg(0xfdc)&~0x40000000u) ^ unsigned(transfers==corrupt);
            reg(0xfe0)=0x10101;
            if (stall==transfers) reg(0xfc8)=0;
            else reg(0xd04)|=2;
        }
        if (nwrite==lose) grant=false;
    }
    bool restored() {
        return cold() && !lp && reg(0xfc0)==0x30 && reg(0xfc4)==0x10000 &&
            reg(0xfc8)==1 && !reg(0xfcc) && reg(0xfd4)==0x10008 &&
            reg(0xfd8)==0x30030 && reg(0xfdc)==0x11223344;
    }
};
using Control=nx_touch_readback::Control<Port>;
struct Table {
    uint32_t words[CmdDbSize/4]{};
    uint32_t &at(unsigned offset) { return words[offset/4]; }
    void row(unsigned pos,const char *name,unsigned addr,unsigned length=0,unsigned off=0) {
        std::memcpy(&at(pos),name,std::strlen(name));
        at(pos+16)=addr;
        at(pos+20)=length|(off<<16);
    }
    Table() {
        at(4)=0x0c0330db;
        at(8)=3; at(12)=(3u<<16)|1024;
        at(24)=4|(128u<<16); at(28)=9u<<16;
        at(40)=5|(512u<<16); at(44)=(8u<<16)|2048;
        row(144,"lcx.lvl",0x30030,16);
        row(168,"lmx.lvl",0x30040,10,16);
        row(192,"xo.lvl",0x300d0,8,28);
        const uint16_t levels[]={0,16,56,64,128,192,256,384,0,16,192,256,384,0,0,32,80,128};
        std::memcpy(&at(144+1024),levels,sizeof(levels));
        row(272,"ldob14",0x41600);
        for (unsigned i=0;i<8;++i) {
            row(296+24*i,nx_radio::supplies[i].key,0x41000+16*i);
            auto &e=AdspBandwidth::entries[i];
            row(656+24*i,e.name,e.address,8,8*i);
            at(144+2048+i*8)=e.unit;
            at(148+2048+i*8)=e.width|(uint32_t(e.vcd)<<16);
        }
    }
    void recordedAddresses() {
        constexpr uint32_t rails[] = {0x40a00,0x41e00,0x40b00,0x40200,0x40400,0x40600,0x40300,0x44000};
        for (unsigned i=0; i<8; ++i) at(296+24*i+16)=rails[i];
    }
};

void observedFloor() {
    using Floor = nx_touch_readback::AmcFloor;
    using M = Floor::Match;
    using A = AdspBandwidth;
    Table db;
    db.recordedAddresses();
    for (unsigned scenario=0; scenario<10; ++scenario) {
        Port p;
        p.calibrated=true;
        Control c(p);
        Floor::Summary observed{};
        assert(!c.amcFloor(p.stamp,observed));
        if (scenario==1) p.stamp=0;
        if (scenario==2) p.original[3+A::LP0]=AdspBcm::Commit;
        if (scenario==3) p.original[3+A::ACV]=0x20000002; // performance without enable
        if (scenario==4) p.original[3+A::SN0]=0; // missing keepalive
        if (scenario==5) p.original[3+A::SH1]=0x20000008;
        if (scenario==6) p.original[3+A::MC0]=0x0113e6ac; // missing valid bit
        if (scenario==7) p.original[11]=0x80000708;
        if (scenario==1) {
            assert(c.run(true)==AdspRailResult::Invalid && !p.submitted);
            continue;
        }
        assert(c.run(true)==AdspRailResult::Ok);
        p.inventory=c.values().address;
        if (scenario==8) {
            ++p.stamp;
            assert(c.capture(db.words)==AdspRailResult::Invalid && p.submitted==3);
            continue;
        }
        assert(c.capture(db.words)==AdspRailResult::Ok && !c.held());
        assert(p.submitted==57 && p.responses==114);
        const auto writes=p.writes;
        uint32_t later[A::Count];
        std::memcpy(later,p.original+3,sizeof(later));
        assert(!c.amcFloor(0,observed) && !c.amcFloor(p.stamp+1,observed));
        if (scenario>=2 && scenario<=6) {
            assert(!c.amcFloor(p.stamp,observed) && !observed.active);
            assert(c.compareAmc(p.stamp,later)==M::Unavailable && p.writes==writes);
            continue;
        }
        assert(c.amcFloor(p.stamp,observed));
        assert(observed.active==0xf8 && observed.wcnZeroPairs==(scenario==7 ? 0xfeu : 0xffu));
        assert(observed.bcm[A::MC0].x==1103 && observed.bcm[A::MC0].y==9900);
        assert(observed.bcm[A::SH0].x==1103 && observed.bcm[A::SH0].y==9900);
        assert(observed.bcm[A::ACV].y==8 && !observed.bcm[A::ACV].x);
        assert(c.compareAmc(p.stamp,later)==M::Preserved);
        later[A::LP0]=0x20004001;
        later[A::ACV]=0x20000009;
        assert(c.compareAmc(p.stamp,later)==M::Preserved);
        later[A::ACV]=0x20000001;
        assert(c.compareAmc(p.stamp,later)==M::Below);
        later[A::ACV]=0x20000009;
        later[A::SH1]=0;
        assert(c.compareAmc(p.stamp,later)==M::Below);
        later[A::SH1]=0x20000001;
        later[A::MC0]+=0x4000-1; // larger X cannot replace lost Y
        assert(c.compareAmc(p.stamp,later)==M::Below);
        later[A::MC0]=0x2113e6ac-0x4000+1;
        assert(c.compareAmc(p.stamp,later)==M::Below);
        later[A::MC0]=0x6113e6ac;
        assert(c.compareAmc(p.stamp,later)==M::Malformed);
        if (scenario==9) p.checksToLoss=4; // second ownership check after decode
        else ++p.stamp;
        assert(!c.amcFloor(29,observed) && !observed.active && !observed.wcnZeroPairs);
        p.stamp=29;
        assert(c.compareAmc(p.stamp,later)==M::Unavailable && !c.lpassCold());
        assert(p.writes==writes && p.submitted==57 && p.responses==114);
    }
    std::puts("PASS R311/R312 AMC bounds, ACV memory mask, 8 zero WCN pairs, expiration and no extra transfers");
}
}
int main() {
    observedFloor();
    unsigned count=0;
    for (unsigned fault=0;fault<11;++fault) {
        Port p;
        Control c(p);
        switch (fault) {
        case 1: p.grant=false; break;
        case 2: p.ok=false; break;
        case 3: p.address=0; break;
        case 4: p.reg(0xfcc)=1; break;
        case 5: p.reg(0xd04)|=1; break;
        case 6: p.zero=true; break;
        case 7: p.torn=true; break;
        case 8: p.timeout=true; break;
        case 10: p.untagged=true; break;
        }
        const auto rc=c.run(fault!=9);
        if (!fault) {
            assert(rc==AdspRailResult::Ok && !c.held() && p.cold() && c.check.matches==7);
            assert(c.observed==3 && c.issued==3 && p.responses==6);
            count=p.writes;
            assert(c.run(true)==AdspRailResult::Invalid && p.writes==count);
        } else {
            assert(rc!=AdspRailResult::Ok);
            if (fault==8) assert(c.held() && p.submitted==1 && rc==AdspRailResult::TimedOut);
            else if (fault==6 || fault==7 || fault==10) assert(p.cold() && !c.held());
            else assert(!p.writes);
        }
    }
    for (unsigned n=0; n<10; ++n) {
        Table db;
        Port p;
        Control c(p);
        assert(c.capture(db.words)==AdspRailResult::Invalid && !p.submitted);
        assert(c.run(true)==AdspRailResult::Ok);
        if (n==1) db.at(4)=0;
        if (n==2) db.at(296+16)=0x41600;
        if (n==3) db.at(296+16)=0x41010;
        if (n==4) db.at(296+16)=0x10041000;
        if (n==5) db.at(144+2048)++;
        if (n==6) db.at(144+16)=0x30020;
        if (n==7) p.drift=true;
        if (n==8) p.timeout=true;
        if (n==9) p.ok=false;
        p.inventory=c.values().address;
        auto result=c.capture(db.words);
        if (!n || n==7) {
            assert(result==(n ? AdspRailResult::VerifyFailed : AdspRailResult::Ok));
            assert(!c.held() && p.cold() && p.submitted==57 && p.responses==114);
            assert(c.values().first[0]==0x80000000 && c.values().second[26]==0x8000001a);
        } else if (n==8) {
            assert(result==AdspRailResult::TimedOut && c.held() && p.submitted==4);
        } else {
            assert(result==AdspRailResult::Invalid && p.submitted==3 && p.cold());
        }
        assert(c.capture(db.words)==AdspRailResult::Invalid);
    }
    for (unsigned n=1;n<=count;++n) {
        Port p;
        Control c(p);
        p.drop=n;
        const auto rc=c.run(true);
        assert(c.held() || p.cold());
        if (rc==AdspRailResult::Ok) assert(p.submitted==3 && p.cold());
        Port lost;
        Control other(lost);
        lost.revoke=n;
        assert(other.run(true)!=AdspRailResult::Ok && other.held() && lost.writes==n);
    }
    std::printf("PASS TCS0 read control, paired response, timeout and %u stale writes and losses\n",count);
    using R = nx_lpass::Result;
    Table table;
    unsigned size=0;
    for (unsigned n=0;n<9+2*size;++n) {
        LpassPort p;
        nx_touch_readback::Control<LpassPort> reader(p);
        nx_lpass::Owner<LpassPort,decltype(reader)> owner(p,reader);
        assert(owner.run()==R::Skipped && !owner.held());
        assert(reader.run(true)==AdspRailResult::Ok);
        p.inventory=reader.values().address;
        if (n==8) p.calibrated=false;
        assert(reader.capture(table.words)==AdspRailResult::Ok);
        if (n==1 || n==2) p.stall=n;
        if (n==3 || n==4) p.corrupt=n-2;
        if (n==5) p.ok=false;
        if (n==6) p.grant=false;
        if (n==7) p.timeout=true;
        if (n>=9 && n<9+size) p.ignore=n-8;
        if (n>=9+size) p.lose=n-8-size;
        const auto result=owner.run();
        if (!n) {
            assert(result==R::Restored && p.transfers==2 && p.submitted==59 && !owner.held());
            assert(owner.active==0x20004001 && !owner.after && p.restored());
            size=p.nwrite;
        } else if (n==1 || n==2 || n==4 || n==7) {
            assert(result==R::Pending && owner.held());
        } else if (n==3) {
            assert(result==R::Mismatch && !owner.held() && p.restored());
        } else if (n<9) {
            assert(result==R::Skipped && !p.transfers && !p.nwrite);
        } else if (p.lose) {
            assert(owner.held() && p.nwrite==p.lose);
        } else {
            assert(owner.held() || p.restored());
        }
        const unsigned submitted=p.transfers;
        assert(owner.run()==R::Skipped && submitted==p.transfers);
    }
    std::printf("PASS LP0 transaction with %u dropped writes and %u revocations\n",size,size);
}
