// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only simulation. No physical transport or device files are opened.
#define NX_HFS_HOST_GEOMETRY 1
#include "../storage/Nx769jResidentUfs.h"
#include "../storage/Nx769jHfsHostTransfer.h"
#include <array>
#include <cassert>
#include <climits>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include <map>
#include <vector>

namespace {
constexpr uint64_t GiB=1ULL<<30, page=4096, bytes=16*GiB, blocks=bytes/page;
constexpr uint64_t first=NX_UNIXNU_FIRST+16*GiB/page, end=first+blocks;
static_assert(first==119807744 && end==124002048 && end==NX_UNIXNU_FIRST+NX_UNIXNU_BLOCKS);
static_assert(NX_HFS_FIRST==first && NX_HFS_BYTES==3*GiB && NX_HFS_BLOCKS==786432);
static_assert(NX_HFS_FIRST+NX_HFS_BLOCKS+GiB/page==nx_owner::First);
static_assert(nx_owner::First>=first && nx_owner::First+nx_owner::Blocks<=end);
static_assert(blocks==4194304 && blocks<=UINT32_MAX && end<=UINT32_MAX);
static_assert(bytes/512==33554432 && bytes/512<=INT_MAX);
static_assert(nx_ufs::RootLimit+1024==16*GiB/page);

void put(uint8_t *p,uint64_t v,unsigned n=4) {
    for (unsigned i=0;i<n;++i) p[n-1-i]=uint8_t(v>>(8*i));
}

// A sparse LUN records absolute 4 KiB block addresses. Any wrap through
// 32-bit byte offsets or missing FUA is observable at the command boundary.
struct MemoryDisk {
    std::map<uint64_t,std::array<uint8_t,page>> data;
    unsigned reads=0,writes=0,failRead=0,failWrite=0;
    uint64_t lastWrite=0;
    static void bounds(uint64_t lba,uint32_t n) {
        assert(lba>=first && lba<end && n && n<=32 && n<=end-lba);
    }
    bool read4k(uint64_t lba,uint32_t n,void *dst) {
        bounds(lba,n);
        if (++reads==failRead) return false;
        for (uint32_t i=0;i<n;++i) {
            auto p=static_cast<uint8_t *>(dst)+i*page;
            auto row=data.find(lba+i);
            if (row==data.end()) memset(p,0x5a,page);
            else memcpy(p,row->second.data(),page);
        }
        return true;
    }
    bool write4k(uint64_t lba,uint32_t n,void *src,bool fua) {
        bounds(lba,n);
        assert(fua);
        if (++writes==failWrite) return false;
        for (uint32_t i=0;i<n;++i)
            memcpy(data[lba+i].data(),static_cast<uint8_t *>(src)+i*page,page);
        lastWrite=lba+n-1;
        return true;
    }
};

struct Payload {
    std::vector<uint8_t> data;
    bool fail=false;
    explicit Payload(uint64_t n,uint8_t fill=0):data(n,fill) {}
    uint64_t read(uint64_t off,void *dst,uint64_t n) {
        assert(off<=data.size() && n<=data.size()-off);
        if (fail) return n-1;
        memcpy(dst,data.data()+off,n);
        return n;
    }
    uint64_t copy(uint64_t off,const void *src,uint64_t n) {
        assert(off<=data.size() && n<=data.size()-off);
        if (fail) return n-1;
        memcpy(data.data()+off,src,n);
        return n;
    }
};

void transfers(const MemoryDisk &seed,uint32_t high,uint32_t low) {
    namespace sim=nx_hfs::simulation;
    constexpr uint64_t chunk=nx_owner::Chunk*page;
    static_assert(sim::Bytes==bytes);
    std::vector<uint8_t> scratch(chunk);
    const sim::Migration ready{sim::State::Verified,high,low};
    MemoryDisk disk=seed;
    sim::Volume<MemoryDisk> candidate(disk);
    auto admit=[&](sim::Migration m) {
        return candidate.admit(m,scratch.data(),scratch.size());
    };
    Payload one(1,0x42);
    assert(!candidate.transfer(one,true,4*GiB,1));
    assert(!admit({sim::State::Unknown,high,low}));
    assert(!admit({sim::State::InProgress,high,low}));
    assert(!admit({sim::State::Verified,0,0}));
    assert(!candidate.admit(ready,scratch.data(),chunk-1));
    assert(!candidate.admit(ready,nullptr,chunk));
    assert(!disk.reads && !disk.writes);
    assert(!admit({sim::State::Verified,high,low^1u}));
    disk.data[end-1][3072+104]^=1;
    assert(!admit(ready) && !candidate.transfer(one,true,0,1) && !disk.writes);
    disk.data[end-1][3072+104]^=1;
    assert(admit(ready) && !admit(ready));
    const auto initialReads=disk.reads;
    for (bool write:{false,true}) {
        for (auto off:{bytes,bytes+1,UINT64_MAX})
            assert(!candidate.transfer(one,write,off,1));
        assert(!candidate.transfer(one,write,bytes-1,2));
        assert(!candidate.transfer(one,write,bytes-1,UINT64_MAX));
        assert(!candidate.transfer(one,write,4*GiB,0));
    }
    assert(disk.reads==initialReads && !disk.writes);

    // Two unrelated addresses with identical low 32 bits must not alias.
    for (uint64_t at:{3*GiB,7*GiB,11*GiB,15*GiB}) {
        Payload src(page,uint8_t(at/GiB));
        assert(candidate.transfer(src,true,at,page)==page);
        assert(disk.lastWrite==first+at/page);
    }
    assert(disk.reads==initialReads && disk.writes==4);
    for (uint64_t at:{3*GiB,7*GiB,11*GiB,15*GiB}) {
        Payload dst(page);
        assert(candidate.transfer(dst,false,at,page)==page);
        assert(dst.data==Payload(page,uint8_t(at/GiB)).data);
    }
    for (uint64_t at:{4*GiB-1,8*GiB-512,12*GiB+4095}) {
        const uint64_t length=2*chunk+37;
        Payload src(length),dst(length+2);
        for (uint64_t i=0;i<length;++i) src.data[i]=uint8_t(i*29+17);
        assert(candidate.transfer(src,true,at,length)==length);
        assert(candidate.transfer(dst,false,at-1,length+2)==length+2);
        assert(dst.data.front()==0x5a && dst.data.back()==0x5a);
        assert(!memcmp(dst.data.data()+1,src.data.data(),length));
    }
    Payload tail(page);
    assert(candidate.transfer(tail,false,bytes-page,page)==page);
    assert(!memcmp(tail.data.data(),seed.data.at(end-1).data(),page));
    assert(candidate.transfer(one,true,bytes-1,1)==1 && disk.lastWrite==end-1);
    tail.data.back()=0x42;
    assert(!memcmp(tail.data.data(),disk.data.at(end-1).data(),page));
    assert(candidate.transfer(tail,true,bytes-page,page)==page && disk.lastWrite==end-1);
    sim::Volume<MemoryDisk> reopened(disk);
    assert(reopened.admit(ready,scratch.data(),scratch.size()));
    Payload back(page);
    assert(reopened.transfer(back,false,bytes-page,page)==page && back.data==tail.data);

    // A failed read-modify-write issues no write. Later failures report
    // exactly the completed prefix and close this simulated session.
    for (unsigned fault=0;fault<5;++fault) {
        MemoryDisk damaged=seed;
        sim::Volume<MemoryDisk> v(damaged);
        assert(v.admit(ready,scratch.data(),scratch.size()));
        Payload io(chunk+page,0x27);
        const bool write=fault==0 || fault==1 || fault==3;
        if (fault==0) damaged.failRead=damaged.reads+1;
        if (fault==1) damaged.failWrite=2;
        if (fault==2) damaged.failRead=damaged.reads+2;
        if (fault>=3) io.fail=true;
        const auto done=v.transfer(io,write,8*GiB+(fault==0),chunk+page);
        assert(done==((fault==1 || fault==2)?chunk:0));
        assert(damaged.writes==(fault==1?2u:0u));
        if (fault==1) {
            assert(damaged.data.at(first+8*GiB/page+31).back()==0x27);
            assert(!damaged.data.count(first+8*GiB/page+32));
        }
        const auto count=damaged.reads+damaged.writes;
        assert(!v.transfer(one,true,8*GiB,1) && !v.transfer(one,false,8*GiB,1));
        assert(!v.admit(ready,scratch.data(),scratch.size()));
        assert(count==damaged.reads+damaged.writes);
    }
}

void volume() {
    // Place the JIB above 4 GiB and end the journal exactly one block
    // before the alternate header. Narrowing its byte offset must fail.
    constexpr uint32_t high=0x1234abcd,low=0x87654321;
    constexpr uint64_t logBytes=8*1024*1024, logBlock=blocks-1-logBytes/page;
    constexpr uint64_t jib=logBlock-1;
    uint8_t pages[4][page]={},scratch[3*page]={};
    auto a=pages[0]+1024, b=pages[1]+3072, info=pages[2], log=pages[3];
    for (auto h:{a,b}) {
        put(h,0x48580005); put(h+4,0x2000); put(h+12,jib);
        put(h+40,page); put(h+44,blocks); put(h+104,high); put(h+108,low);
        put(h+128,jib-2); put(h+132,2);
    }
    put(info,1); put(info+36,logBlock*page,8); put(info+44,logBytes,8);
    put(log,0x4a4e4c78); put(log+4,0x12345678);
    put(log+8,logBytes-page,8); put(log+16,page,8); put(log+24,logBytes,8);
    put(log+32,page); put(log+40,page);
    auto seal=[&](uint64_t start) {
        put(log+8,start,8); put(log+36,0);
        uint32_t sum=0;
        for (unsigned i=0;i<44;++i) sum=(sum<<8)^(sum+log[i]);
        put(log+36,~sum);
    };
    seal(logBytes-page);
    unsigned issued=0;
    auto read=[&](uint64_t block,uint8_t *dst) {
        constexpr uint64_t order[]={0,blocks-1,jib,logBlock};
        assert(issued<4 && block==order[issued] && first+block<end);
        memcpy(dst,pages[issued++],page);
        return true;
    };
    nx_hfs::Journal result{};
    auto check=[&](const char *expected,unsigned count) {
        issued=0;
        const char *error=nx_hfs::checkJournal<blocks>(read,scratch,sizeof(scratch),high,low,result);
        assert(issued==count && (expected ? error && !strcmp(error,expected) : !error));
    };
    // The unchanged device entry rejects this primary before any high LBA.
    assert(nx_hfs::checkJournal(read,scratch,sizeof(scratch),high,low,result) && issued==1);
    put(b+8,0x4846534a);
    check("journal writer",4);
    put(a+4,0x2100); put(a+8,0x46534b21);
    check("journal writer",4);
    seal(page);
    check(nullptr,4);
    assert(!result.dirty);
    seal(logBytes-page);
    put(a+4,0x2000); put(a+8,0x4846534a); put(b+8,0x46534b21);
    check(nullptr,4);
    assert(result.first==logBlock && result.info==jib && result.dirty);
    MemoryDisk seed;
    for (unsigned i=0;i<4;++i) {
        constexpr uint64_t address[]={first,end-1,first+jib,first+logBlock};
        memcpy(seed.data[address[i]].data(),pages[i],page);
    }
    transfers(seed,high,low);
    for (auto h:{a,b}) {
        unsigned n=h==a?1:2;
        const char *stage=h==a?"primary":"alternate";
        h[108]^=1; check(stage,n); h[108]^=1;
        put(h+44,NX_HFS_BLOCKS); check(stage,n); put(h+44,blocks);
        put(h+48,blocks+1); check(stage,n); put(h+48,0);
        put(h+12,blocks-1); check(stage,n); put(h+12,jib);
        put(h+132,3); check("journal overlap",3);
        put(h+132,UINT32_MAX); check("journal overlap",3); put(h+132,2);
    }
    put(b+12,jib-1); check("alternate",2); put(b+12,jib);
    for (uint64_t bad:{jib*page,logBlock*page+1,logBlock*page+page,bytes,UINT64_MAX}) {
        put(info+36,bad,8);
        check("journal info",3);
    }
    put(info+36,logBlock*page,8);
    put(info+44,logBytes+(4*GiB),8); check("journal info",3);
    put(info+44,logBytes,8); log[36]^=1; check("journal header",4);
}

// Probe the actual APFS transfer helper called by the Resident adapter.
// It has a separate 4 GiB limit even when the outer disk is larger.
struct Mock {
    unsigned calls=0;
    bool read(uint64_t block,uint32_t n,void *) {
        assert(block==nx_owner::Blocks-1 && n==1);
        ++calls;
        return true;
    }
    bool write(uint64_t block,uint32_t n,void *p) { return read(block,n,p); }
};
struct Buffer {
    uint64_t copy(uint64_t,void *,uint64_t n) {return n;}
    uint64_t read(uint64_t,void *,uint64_t n) {return n;}
};

void limits() {
    nx_ufs::Policy policy{};
    policy.rootBlocks=nx_ufs::RootLimit;
    policy.hfs=policy.probeData=policy.writable=true;
    assert(policy.grant(NX_HFS_BLOCKS-32,32));
    assert(policy.writeLba+policy.writeCount==120594176);
    policy.finish(true);
    assert(!policy.grant(NX_HFS_BLOCKS-31,32));
    for (uint64_t block:{uint64_t(NX_HFS_BLOCKS),nx_owner::First-first,blocks-1,blocks,UINT64_MAX})
        assert(!policy.grant(block,1) && !policy.writeCount);
    Mock disk;
    Buffer buffer;
    uint8_t stage[page]={};
    for (bool write:{false,true}) {
        assert(nx_owner::transfer(disk,buffer,write,4*GiB-page,page,stage)==page);
        assert(!nx_owner::transfer(disk,buffer,write,4*GiB-page,page+1,stage));
        assert(!nx_owner::transfer(disk,buffer,write,4*GiB,page,stage));
        assert(!nx_owner::transfer(disk,buffer,write,bytes-page,page,stage));
    }
    assert(disk.calls==2);
}
}

int main() {
    volume();
    limits();
    puts("PASS 16 GiB host metadata and FUA transfers, 3 GiB resident grant and 4 GiB APFS limit");
}
