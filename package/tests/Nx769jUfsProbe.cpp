// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host checks for the kept NX769J UFS link sampler and, with NX_UFS_LAYOUT,
// for the staged ShengUfs GPT/manifest parser. The verified NativeUfs driver
// and root binding remain kernel-side code in the ShengUfs snapshot.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cassert>
#include <initializer_list>
#include "Nx769jUfsLink.h"
#include "Nx769jResidentUfs.h"

static void testResidentCommands()
{
    nx_ufs::Policy p{};
    uint8_t u[32]={0,0,0,1};
    assert(p.allows(u,0,0,0));
    u[0]=0x16;u[5]=1;u[12]=3;u[13]=2;
    assert(p.allows(u,0,0,0));
    u[12]=4;
    assert(!p.allows(u,0,0,0));
    auto packet=[&](uint64_t block,unsigned n,bool write) {
        memset(u,0,sizeof(u));
        u[0]=1;u[1]=write?0x20:0x40;u[3]=7;
        u[13]=uint8_t(n>>4);u[14]=uint8_t(n<<4);
        u[16]=write?0x2a:0x28;u[17]=write?8:0;
        for(unsigned i=0;i<4;++i) u[18+i]=uint8_t(block>>(24-i*8));
        u[24]=uint8_t(n);
        return p.allows(u,write?1:2,n*4096,7);
    };
    assert(packet(1,1,false) && packet(2,1,false) && !packet(2,2,false));
    assert(packet(NX_UNIXNU_FIRST,1,false) && !packet(NX_UNIXNU_FIRST+1,1,false));
    p.rootBlocks=1000;
    assert(packet(NX_UNIXNU_FIRST+968,32,false) && !packet(NX_UNIXNU_FIRST+969,32,false));
    assert(!packet(nx_owner::First,1,false) && !p.grant(0,1));
    p.probeData=true;
    assert(packet(nx_owner::First,1,false) && !packet(nx_owner::First,1,true));
    p.writable=true;
    assert(!p.grant(nx_owner::Blocks-1,2) && !p.grant(UINT64_MAX,1));
    assert(p.grant(nx_owner::Blocks-32,32) && !p.grant(0,1));
    const uint64_t last=nx_owner::First+nx_owner::Blocks-32;
    assert(!packet(last-1,32,true) && !packet(last,31,true) && !packet(2,1,true));
    assert(packet(last,32,true));
    for (auto &byte:u) {
        byte^=1;
        assert(!p.allows(u,1,32*4096,7));
        byte^=1;
    }
    assert(!p.allows(u,1,4096,7) && !p.allows(u,2,32*4096,7));
    p.finish(true);
    assert(!packet(last,32,true) && p.grant(0,1));
    p.finish(false);
    assert(!p.grant(0,1) && !packet(nx_owner::First,1,false));
    assert(packet(NX_UNIXNU_FIRST,1,false));
    p={};
    p.rootBlocks=nx_ufs::RootLimit;
    p.hfs=true;
    p.probeData=true;
    assert(packet(NX_HFS_FIRST,1,false) && !p.grant(0,1));
    assert(!packet(nx_owner::First,1,false) && !packet(NX_HFS_FIRST-1,1,false));
    p.writable=true;
    assert(!p.grant(NX_HFS_BLOCKS,1) && !p.grant(NX_HFS_BLOCKS-1,2));
    assert(p.grant(NX_HFS_BLOCKS-1,1));
    assert(packet(NX_HFS_FIRST+NX_HFS_BLOCKS-1,1,true));
    assert(!packet(nx_owner::First,1,true) && !packet(NX_HFS_FIRST+NX_HFS_BLOCKS,1,true));
    p.finish(true);
    p.rootBlocks++;
    assert(!p.grant(0,1));
}

static void testHfsJournal()
{
    static constexpr uint64_t bytes=8*1024*1024;
    constexpr uint32_t high=0x145e1624, low=0x85db3cbd;
    uint8_t pages[4][4096]={}, scratch[3*4096]={};
    uint8_t *a=pages[0]+1024,*b=pages[1]+3072,*info=pages[2],*log=pages[3];
    auto put=[](uint8_t *p,uint64_t v,unsigned n=4,bool little=false) {
        for (unsigned i=0;i<n;++i) p[little?i:n-1-i]=uint8_t(v>>(8*i));
    };
    for (auto h:{a,b}) {
        put(h,0x48580005); put(h+4,0x2000); put(h+12,25);
        put(h+40,4096); put(h+44,NX_HFS_BLOCKS);
        put(h+104,high); put(h+108,low);
        put(h+128,1); put(h+132,24);
        put(h+208,2074); put(h+212,1024);
    }
    put(b+4,0x2100); // The backup header may still say clean.
    put(info,1); put(info+36,26*4096,8); put(info+44,bytes,8);
    auto seal=[&](uint64_t start,uint64_t end,uint32_t sector=4096,uint32_t list=4096,
                  uint64_t size=8*1024*1024,bool little=true) {
        put(log,0x4a4e4c78,4,little); put(log+4,0x12345678,4,little);
        put(log+8,start,8,little); put(log+16,end,8,little); put(log+24,size,8,little);
        put(log+32,list,4,little); put(log+36,0); put(log+40,sector,4,little);
        uint32_t sum=0;
        for (unsigned i=0;i<44;++i) sum=(sum<<8)^(sum+log[i]);
        put(log+36,~sum,4,little);
    };
    unsigned issued=0,fail=0;
    auto read=[&](uint64_t block,uint8_t *dst) {
        constexpr uint64_t order[]={0,NX_HFS_BLOCKS-1,25,26};
        assert(issued<4 && block==order[issued]);
        if (++issued==fail) return false;
        memcpy(dst,pages[issued-1],4096);return true;
    };
    nx_hfs::Journal j{};
    auto valid=[&]() {
        issued=0;
        return !nx_hfs::checkJournal(read,scratch,sizeof(scratch),high,low,j);
    };
    seal(580096,580096,512,98304);
    assert(valid() && issued==4 && !j.dirty && j.sector==512 && j.blocks==2048);
    for (fail=1;fail<=4;++fail) assert(!valid() && issued==fail);
    fail=0;
    assert(nx_hfs::checkJournal(read,scratch,sizeof(scratch)-1,high,low,j));
    a[104]^=1;assert(!valid() && issued==1);a[104]^=1;
    put(b+12,26);assert(!valid() && issued==2);put(b+12,25);
    put(b+208,2073);assert(!valid() && issued==3);put(b+208,2074);
    put(a+132,25);assert(!valid() && issued==3);put(a+132,24);
    for (unsigned flags:{0,2,3,5,9}) {put(info,flags);assert(!valid() && issued==3);}
    put(info,1);
    for (uint64_t offset:{0ULL,25ULL*4096,26ULL*4096+1,NX_HFS_BYTES-bytes,~4095ULL}) {
        put(info+36,offset,8);assert(!valid() && issued==3);
    }
    put(info+36,26*4096,8);
    for (uint64_t size:{0ULL,4096ULL,8388609ULL,1ULL<<32,~4095ULL}) {
        put(info+44,size,8);assert(!valid() && issued==3);
    }
    put(info+44,bytes,8);
    for (auto i:{0,4,8,16,24,32,36,40}) {log[i]^=1;assert(!valid());log[i]^=1;}
    seal(bytes-4096,8192);
    put(b+8,0x4846534a);
    for (unsigned flags:{0x2000,0x2100}) {
        put(a+4,flags);
        for (unsigned writer:{0,0x46534b21,0x4846532b}) {
            put(a+8,writer);
            assert(!valid() && issued==4 && j.dirty);
        }
        put(a+8,0x4846534a);
        assert(valid() && j.dirty && j.sector==4096);
    }
    put(b+8,0x46534b21);
    assert(valid() && j.dirty);
    put(a+8,0x46534b21);
    seal(4096,bytes);assert(valid() && !j.dirty);
    put(a+8,0x4846534a);
    seal(8192,4096,4096,4096,bytes,false);assert(valid() && j.dirty);
    seal(4096,8192,4096,4096,bytes+4096);assert(!valid());
    for (uint64_t pos:{0ULL,512ULL,4097ULL,8389120ULL,~511ULL}) {
        seal(pos,4096);assert(!valid());seal(4096,pos);assert(!valid());
    }
    for (unsigned size:{0,256,768,8192}) {seal(4096,4096,size);assert(!valid());}
    for (unsigned size:{0,512,4097,131072}) {seal(4096,4096,4096,size);assert(!valid());}

    // Optional read-only fixture. Read just four pages of the raw volume.
    if (const char *path=std::getenv("NX769J_HFS_SEED")) {
        FILE *file=fopen(path,"rb");
        assert(file);
        auto disk=[&](uint64_t block,uint8_t *dst) {
            assert(block<NX_HFS_BLOCKS);
#ifdef _WIN32
            if (_fseeki64(file,block*4096,SEEK_SET)) return false;
#else
            if (fseeko(file,block*4096,SEEK_SET)) return false;
#endif
            return fread(dst,4096,1,file)==1;
        };
        assert(disk(0,scratch));
        const auto hi=nx_hfs::be32(scratch+1024+104), lo=nx_hfs::be32(scratch+1024+108);
        assert(!nx_hfs::checkJournal(disk,scratch,sizeof(scratch),hi,lo,j));
        fclose(file);
    }
}

static void testLink()
{
    struct Bus {
        unsigned wakes = 0, commands = 0, phase = 0, block = 0;
        uint32_t irq = 0x401;
        bool wake() { ++wakes; return block != 1; }
        uint32_t read(unsigned reg) {
            if (reg == 0x20) return irq;
            if (reg == 0x98) return block == 6 && commands == 3 ? 0x105 : 0x100;
            if (reg == 0x9c) return commands;
            assert(reg == 0x24 || reg == 0x58 || reg == 0x78);
            return block == reg;
        }
        bool wait(unsigned reg, uint32_t mask) {
            if (reg == 0x30) { assert(mask == 8); return block != 2; }
            assert(reg == 0x20 && mask == 1024);
            if (block == 3) return false;
            irq |= block == 4 ? 0x480 : 0x400;
            return true;
        }
        void write(unsigned reg, uint32_t v) {
            static constexpr unsigned sequence[] = {0x20,0x94,0x98,0x9c,0x90,0x20};
            static constexpr unsigned attrs[] = {0x1560,0x1580,0x1568,0x1583,0x156a,0x1571};
            assert(reg == sequence[phase++ % 6]);
            if (reg == 0x20) { assert(v == 1024); if (block != 5) irq &= ~v; }
            else if (reg == 0x94) { assert(commands < 6 && v == attrs[commands] << 16); }
            else if (reg == 0x90) { assert(v == 1); ++commands; }
            else assert(!v);
        }
    } bus;
    NxUfsLink link{};
    assert(link.sample(bus, 0x71880) == NxUfsLink::Complete);
    assert(link.count == 6 && !link.code && bus.wakes == 6 && bus.phase == 36 && bus.irq == 1);
    for (unsigned i = 0; i < 6; ++i) assert(link.values[i] == i + 1);
    for (unsigned block : {1, 2, 3, 4, 5, 6, 0x24, 0x58, 0x78}) {
        bus = {}; bus.block = block;
        auto result = link.sample(bus, 0x71880);
        assert(bus.irq & 1);
        if (block == 6) {
            assert(result == NxUfsLink::Refused && link.code == 5 && link.count == 2);
            assert(!link.values[2] && bus.commands == 3 && bus.irq == 1);
        } else {
            assert(!link.count && !link.code && !link.values[0]);
            assert(bus.wakes == 1 && bus.commands == (block == 3 || block == 4));
            assert(result == (block == 1 ? NxUfsLink::ReadFailed : block == 3 ? NxUfsLink::Timeout :
                              block == 4 || block == 5 ? NxUfsLink::Fault : NxUfsLink::Busy));
        }
    }
}

#ifdef NX_UFS_LAYOUT
#include "RootDiagnostics.h"
static UfsRootDiagnostics gRootDiagnostic;
constexpr unsigned kDataMax = 131072, kIOReturnSuccess = 0;
static unsigned reads;
static int hostRead4k(uint8_t lun, uint64_t lba, uint32_t blocks, void *dst)
{
    constexpr uint32_t wanted[] = {1, 2, 115613440};
    assert(!lun && blocks == 1 && reads < 3 && wanted[reads] == lba);
    ++reads;
    return fread(dst, 4096, 1, stdin) == 1 ? 0 : -1;
}
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#define bzero(ptr, bytes) memset(ptr, 0, bytes)
#endif
// Python computes the independent digest of the fixture's 4064-byte prefix.
struct SHA256_CTX { bool updated; };
static void SHA256_Init(SHA256_CTX *ctx) { ctx->updated = false; }
static void SHA256_Update(SHA256_CTX *ctx, const uint8_t *, size_t n) { assert(n == 4064); ctx->updated = true; }
static void SHA256_Final(uint8_t *digest, SHA256_CTX *ctx) { assert(ctx->updated && fread(digest, 32, 1, stdin) == 1); }
#include "RootLayout.h"
#endif

int main()
{
    testLink();
    testResidentCommands();
    testHfsJournal();
#ifdef NX_UFS_LAYOUT
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    RootLayout result;
    const char *why = nullptr;
    bool ok = findRootLayout(&result, &why);
    printf("%u %s %u %u %u\n", reads, ok ? "parsed" : why, result.manifestStatus, result.windows, result.objects);
#endif
}
