"""Exercise paired LZ4 storage on the real 16 GiB volatile HFSX disk in memory."""
import ctypes.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ROOT / 'package/storage'
CC = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
DEFINES = ['NX769J_HFS_SHADOW_GROW', 'NX769J_HFS_SHADOW', 'NX769J_HFS_SHADOW_PACK',
           'NX769J_HFS_PACK_HOST']

FIXTURE = r'''
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <random>
#include <vector>

using Byte=uint8_t;
using Bytes=std::vector<Byte>;
constexpr size_t P=4096;
static unsigned calls,failAlloc,skew;
static Byte *workRaw,*workBase;
static size_t live,peak;
static std::map<void*,size_t> allocations;
static void *IOMallocData(size_t n) {
    if (++calls==failAlloc) return nullptr;
    assert(n && live+n<=(1ull<<30));
    void *p=std::malloc(n);
    if(n==8*P) {
        assert(!workRaw);
        std::free(p);
        workRaw=static_cast<Byte *>(std::malloc(n+128));
        assert(workRaw);
        std::memset(workRaw,0xfd,n+128);
        workBase=workRaw+1+((skew+63-reinterpret_cast<uintptr_t>(workRaw))&63);
        p=workBase;
    }
    assert(p && allocations.emplace(p,n).second);
    live+=n;
    if(live>peak) peak=live;
    return std::memset(p,0xa5,n);
}
static void IOFreeData(void *p,size_t n) {
    auto entry=allocations.find(p);
    assert(p && entry!=allocations.end() && entry->second==n && live>=n);
    allocations.erase(entry);
    live-=n;
    if(p==workBase) {
        assert(n==8*P && workBase[-1]==0xfd && workBase[n]==0xfd);
        std::free(workRaw);
        workRaw=workBase=nullptr;
    } else std::free(p);
}

#include "Nx769jHfsShadow.h"
using nx_shadow::Disk;
static_assert(NX_HFS_MEDIA_BLOCKS==4194304 && NX_HFS_BLOCKS==786432);
static_assert(Disk::Limit==(1ull<<30));
constexpr uint64_t End=NX_HFS_MEDIA_BLOCKS, BaseEnd=NX_HFS_BLOCKS;

// Use the host shared library even on Linux images with only its runtime
// installed. XNU uses its own codec. This fixture checks the disk contract.
extern "C" int LZ4_compress_default(const char *,char *,int,int);
extern "C" int LZ4_decompress_safe(const char *,char *,int,int);
enum Fault { Normal, EncodeFail, Oversize, BrokenStream, DecodeFail, Short, Long, LeftMismatch, RightMismatch };
static Fault fault;
static unsigned encodes,decodes;
extern "C" size_t nx_pack_encode(Byte *dst,size_t capacity,const Byte *src,size_t size,void *work) {
    assert(work && src && dst && capacity==3*P && size==2*P);
    assert(!(reinterpret_cast<uintptr_t>(work)&63));
    assert(workBase && static_cast<Byte *>(work)>=workBase && static_cast<Byte *>(work)<workBase+64);
    assert(dst==static_cast<Byte *>(work)+2*P && dst+capacity<=workBase+8*P);
    std::memset(work,0xd9,2*P);
    ++encodes;
    if(fault==EncodeFail) return 0;
    if(fault==Oversize) return P+1;
    if(fault==BrokenStream) {dst[0]=0xff;return 1;}
    const int bytes=LZ4_compress_default(reinterpret_cast<const char *>(src),
                                        reinterpret_cast<char *>(dst),int(size),int(capacity));
    return bytes>0 ? size_t(bytes) : 0;
}
extern "C" size_t nx_pack_decode(Byte *dst,size_t capacity,const Byte *src,size_t size,void *work) {
    assert(!work && src && dst && capacity==2*P+1 && size && size<=P);
    assert(workBase && dst>=workBase+5*P && dst+capacity<=workBase+8*P &&
           !(reinterpret_cast<uintptr_t>(dst)&63));
    ++decodes;
    if(fault==DecodeFail) return 0;
    const int bytes=LZ4_decompress_safe(reinterpret_cast<const char *>(src),
                                       reinterpret_cast<char *>(dst),int(size),int(capacity));
    if(bytes<0) return 0;
    assert(bytes==int(2*P));
    if(fault==Short) return 2*P-1;
    if(fault==Long) return 2*P+1;
    if(fault==LeftMismatch) dst[P-1]^=1;
    if(fault==RightMismatch) dst[2*P-1]^=1;
    return size_t(bytes);
}

static std::mt19937 randomData(0x769);
static Bytes payload(unsigned n,unsigned seed,bool noise=false) {
    Bytes out(n*P);
    for(size_t i=0;i<out.size();++i)
        out[i]=noise ? Byte(randomData()) : Byte(seed+i/P*47+(i%P)/91);
    return out;
}
static unsigned tests,baseCalls;
static Byte baseValue(uint64_t block) { return block<BaseEnd ? Byte(block%251+1) : 0; }
static bool base(uint64_t block,uint32_t n,void *out) {
    assert(n && block<End && n<=End-block);
    ++baseCalls;
    for(unsigned i=0;i<n;++i) std::memset(static_cast<Byte *>(out)+i*P,baseValue(block+i),P);
    return true;
}
static void expect(Disk &d,uint64_t b,uint32_t n,const Byte *want) {
    Bytes got(n*P+2,0x5a);
    const auto prior=baseCalls;
    assert(d.read(b,n,got.data()+1,base));
    assert(prior==baseCalls && !std::memcmp(got.data()+1,want,n*P));
    assert(got.front()==0x5a && got.back()==0x5a);
}
static void closeDisk(Disk &d) {
    fault=Normal;
    failAlloc=0;
    d.destroy();
    d.destroy();
    assert(d.failed && !d.allocated_bytes && !d.recycled_pages && !d.packed_pairs);
    assert(!live && !workRaw && allocations.empty() && !d.availableBlocks());
    ++tests;
}

static void halves() {
    auto src=payload(4,11), update=payload(1,77);
    for(unsigned side:{0u,1u}) {
        Disk d;
        assert(d.init());
        const auto initial=d.availableBlocks();
        const auto encoded=encodes;
        assert(d.write(40,4,src.data()));
        // The left slot owns the slab. Its right page becomes reusable.
        assert(d.packed_pairs==2 && d.recycled_pages==2 && d.packed_total==2);
        assert(encodes==encoded+2 && d.availableBlocks()==initial-2);
        const auto held=live;
        for(unsigned i=0;i<4;++i) expect(d,40+i,1,src.data()+i*P);
        expect(d,41,3,src.data()+P);
        expect(d,40,4,src.data());
        assert(d.read_blocks==11 && d.base_blocks==0);
        assert(d.reserve(40+side,1));
        assert(d.packed_pairs==1 && d.recycled_pages==1 && d.written_blocks==4);
        expect(d,40,4,src.data());
        assert(d.write(40+side,1,update.data()));
        auto snapshot=src;
        std::memcpy(snapshot.data()+side*P,update.data(),P);
        expect(d,40,4,snapshot.data());
        assert(d.dirty_blocks==4 && d.written_blocks==5 && d.packed_total==2);
        assert(d.write(40,2,src.data()));
        assert(d.packed_pairs==2 && d.recycled_pages==2 && d.packed_total==3);
        // Odd start and even end expand two neighboring pairs once each.
        assert(d.reserve(41,2) && !d.packed_pairs && !d.recycled_pages);
        assert(live==held && d.allocated_bytes==held);
        expect(d,40,4,src.data());
        closeDisk(d);
    }
}

static void eligibility() {
    auto src=payload(8,12);
    Disk d;
    assert(d.init() && d.reserve(8,3));
    auto before=encodes;
    assert(d.write(40,2,src.data()));
    assert(!d.packed_pairs && !d.recycled_pages && encodes==before); // right owns a new slab
    expect(d,40,2,src.data());
    closeDisk(d);
    Disk odd;
    assert(odd.init() && odd.write(41,2,src.data()) && !odd.packed_pairs);
    assert(odd.write(48,1,src.data()) && odd.write(49,1,src.data()+P));
    assert(!odd.packed_total);
    closeDisk(odd);
    Disk inner;
    assert(inner.init() && inner.write(253,4,src.data()));
    assert(inner.packed_pairs==1 && inner.recycled_pages==1);
    expect(inner,253,4,src.data());
    closeDisk(inner);
    Disk log;
    assert(log.init());
    const auto initial=log.availableBlocks();
    assert(log.prime({25,26,256,4096,true}));
    assert(log.availableBlocks()==initial-260 && !log.dirty_blocks);
    Bytes out(2*P);
    assert(log.read(25,2,out.data(),base));
    assert(out[0]==baseValue(25) && out[P]==baseValue(26) && log.base_blocks==2);
    before=encodes;
    for(uint64_t b:std::array<uint64_t,6>{0,24,26,280,BaseEnd-2,End-2}) {
        assert(log.write(b,2,src.data()));
        expect(log,b,2,src.data());
    }
    assert(encodes==before && !log.packed_total && !log.recycled_pages);
    closeDisk(log);
}

static void codecFailures() {
    for(Fault problem:{EncodeFail,Oversize,BrokenStream,DecodeFail,Short,Long,LeftMismatch,RightMismatch,Normal}) {
        Disk d;
        auto src=payload(2,39,problem==Normal);
        assert(d.init());
        const auto oldEnc=encodes,oldDec=decodes;
        fault=problem;
        assert(d.write(256,2,src.data()));
        fault=Normal;
        assert(encodes==oldEnc+1 && !d.packed_pairs && !d.recycled_pages && !d.packed_total);
        assert(decodes==oldDec+unsigned(problem!=EncodeFail && problem!=Oversize && problem!=Normal));
        assert(!d.failed && !d.frozen && d.dirty_blocks==2 && d.written_blocks==2);
        expect(d,256,2,src.data());
        closeDisk(d);
    }
    for(Fault problem:{DecodeFail,Short,Long}) for(unsigned op=0;op<4;++op) {
        Disk d;
        auto src=payload(2,91);
        assert(d.init() && d.write(22,2,src.data()) && d.packed_pairs==1);
        auto reads=baseCalls;
        const auto kept=live;
        fault=problem;
        Bytes out(P,0xaa);
        bool ok=op<2 ? d.read(22+op,1,out.data(),base) :
                op==2 ? d.reserve(22,2) : d.write(23,1,src.data());
        assert(!ok && d.failed && !d.frozen && reads==baseCalls && kept==live);
        assert(d.packed_pairs==1 && d.recycled_pages==1 && d.written_blocks==2 && d.dirty_blocks==2);
        for(Byte value:out) assert(value==0xaa);
        fault=Normal;
        assert(!d.read(23,1,out.data(),base) && !d.write(22,1,src.data()) && baseCalls==reads);
        closeDisk(d);
    }
}

static void budget() {
    const auto src=payload(4,7), noise=payload(2,19,true);
    // Precharge all other slabs to exercise the hard limit without
    // allocating a GiB. Only recycled pages can satisfy these writes.
    Disk d;
    assert(d.init() && d.write(40,4,src.data()));
    assert(d.packed_pairs==2 && d.recycled_pages==2);
    d.allocated_bytes=Disk::Limit;
    auto before=calls;
    assert(d.write(44,2,noise.data()) && !d.recycled_pages && d.packed_pairs==2);
    assert(d.written_blocks==6 && d.dirty_blocks==6 && !d.remaining());
    assert(!d.write(41,1,noise.data()) && d.frozen && !d.failed && calls==before);
    assert(!d.write(44,1,src.data()) && !d.reserve(46,1) && !d.availableBlocks());
    expect(d,40,4,src.data());
    expect(d,44,2,noise.data());
    assert(d.packed_pairs==2 && d.packed_total==2 && d.dirty_blocks==6 && d.written_blocks==6);
    closeDisk(d);

    Disk exact;
    assert(exact.init() && exact.write(40,4,src.data()));
    exact.allocated_bytes=Disk::Limit;
    before=calls;
    assert(exact.reserve(41,2) && !exact.frozen && !exact.recycled_pages && !exact.packed_pairs);
    assert(calls==before && !exact.remaining());
    expect(exact,40,4,src.data());
    closeDisk(exact);

    // The full request needs a second table and one new slab, in addition
    // to the two reusable pages. No prefix may expand on a budget miss.
    for(unsigned deficit:{0u,1u}) {
        Disk edge;
        assert(edge.init() && edge.write(252,4,src.data()));
        assert(edge.packed_pairs==2 && edge.recycled_pages==2);
        edge.allocated_bytes=Disk::Limit-5*P+deficit;
        before=calls;
        assert(edge.reserve(253,6)==!deficit);
        assert(edge.frozen==bool(deficit) && !edge.failed);
        assert(calls==before+(deficit?0:2));
        assert(edge.packed_pairs==(deficit?2u:0u) && edge.recycled_pages==(deficit?2u:0u));
        assert(edge.remaining()==(deficit?5*P-1:0));
        expect(edge,252,4,src.data());
        Bytes clean(3*P);
        assert(edge.read(256,3,clean.data(),base));
        for(size_t i=0;i<clean.size();++i) assert(clean[i]==baseValue(256+i/P));
        closeDisk(edge);
    }
    // The right half acquires a new owner slab after its original page
    // has been reused elsewhere. It must never enter the free chain.
    Disk owner;
    assert(owner.init() && owner.write(90,4,src.data()));
    assert(owner.write(94,2,noise.data()) && !owner.recycled_pages);
    before=calls;
    assert(owner.reserve(91,1) && calls==before+1 && owner.packed_pairs==1);
    assert(owner.write(90,2,src.data()) && owner.packed_pairs==1 && !owner.recycled_pages);
    expect(owner,90,4,src.data());
    expect(owner,94,2,noise.data());
    closeDisk(owner);
}

static void failures() {
    auto src=payload(8,8);
    for(unsigned i=1;i<=6;++i) {
        calls=0;
        failAlloc=i;
        Disk d;
        assert(!(d.init() && d.write(254,8,src.data())));
        assert(d.failed && !d.dirty_blocks && !d.written_blocks && !d.packed_total);
        closeDisk(d);
    }
    for(unsigned i=0;i<8;++i) {
        Disk d;
        assert(d.init());
        bool ok=false;
        switch(i) {
        case 0:ok=d.write(End-1,2,src.data());break;
        case 1:ok=d.reserve(UINT64_MAX,2);break;
        case 2:ok=d.read(End,1,src.data(),base);break;
        case 3:ok=d.write(0,0,src.data());break;
        case 4:ok=d.reserve(End-2,UINT32_MAX);break;
        case 5:ok=d.read(0,2,nullptr,base);break;
        case 6:ok=d.write(0,2,nullptr);break;
        case 7:ok=d.read(0,2,src.data(),[](uint64_t,uint32_t,void*){return false;});break;
        }
        assert(!ok && d.failed && !d.written_blocks && !d.packed_pairs);
        closeDisk(d);
    }
    for(skew=0;skew<64;++skew) {
        Disk d;
        assert(d.init() && d.write(End-2,2,src.data()) && d.packed_pairs==1);
        expect(d,End-2,2,src.data());
        closeDisk(d);
    }
    skew=0;
}

static void differential() {
    using Page=std::array<Byte,P>;
    std::map<uint64_t,Page> expected;
    uint64_t written=0,read=0,clean=0;
    Disk d;
    assert(d.init() && d.prime({25,26,256,4096,true}));
    std::mt19937 rng(0x16a769);
    auto media=[&](uint64_t first,uint32_t n,void *out) {
        for(uint32_t i=0;i<n;++i) assert(!expected.count(first+i));
        clean+=n;
        return base(first,n,out);
    };
    auto check=[&](uint64_t b,unsigned n) {
        Bytes dst(n*P+2,0x65);
        assert(d.read(b,n,dst.data()+1,media));
        read+=n;
        assert(dst.front()==0x65 && dst.back()==0x65);
        for(unsigned i=0;i<n;++i) {
            auto hit=expected.find(b+i);
            Byte *p=dst.data()+i*P+1;
            if(hit==expected.end()) {
                for(size_t j=0;j<P;++j)assert(p[j]==baseValue(b+i));
            } else assert(!std::memcmp(p,hit->second.data(),P));
        }
        assert(d.read_blocks==read && d.base_blocks==clean && d.written_blocks==written);
        assert(d.dirty_blocks==expected.size() && d.packed_pairs*2<=d.dirty_blocks);
        assert(d.recycled_pages<=d.packed_pairs && d.packed_pairs<=d.packed_total);
        assert(d.allocated_bytes==live && d.remaining()+live==Disk::Limit);
    };
    auto store=[&](uint64_t b,unsigned n,bool noise) {
        auto src=payload(n,rng(),noise);
        const auto original=src;
        assert(d.write(b,n,src.data()) && src==original);
        for(unsigned i=0;i<n;++i) std::memcpy(expected[b+i].data(),src.data()+i*P,P);
        written+=n;
    };
    check(BaseEnd-3,7);
    store(BaseEnd-2,6,false);
    check(BaseEnd-4,12);
    store(510,4,false);
    store(511,2,true);
    check(508,9);
    const uint64_t areas[]={0,236,488,4092,BaseEnd-42,BaseEnd+900,End-90};
    for(unsigned i=0;i<1800;++i) {
        const auto low=areas[rng()%7];
        const uint64_t b=low+rng()%56;
        const unsigned n=1+rng()%32;
        if(i%9==0) assert(d.reserve(b,n));
        else if(i%4) store(b,n,i%7==0);
        check(b,n);
        if(!(i%13)) check(low,88);
    }
    for(auto low:areas) check(low,88);
    assert(!d.failed && !d.frozen && d.packed_total>1000);
    std::printf("random ops=1800 writes=%llu reads=%llu dirty=%llu packed=%llu total=%llu recycled=%llu\n",
                (unsigned long long)written,(unsigned long long)read,(unsigned long long)d.dirty_blocks,
                (unsigned long long)d.packed_pairs,(unsigned long long)d.packed_total,
                (unsigned long long)d.recycled_pages);
    closeDisk(d);
}

int main() {
    halves(); eligibility(); codecFailures(); budget(); failures(); differential();
    std::printf("PASS %u disks, peak=%zu encodes=%u decodes=%u live=%zu\n",tests,peak,encodes,decodes,live);
}
'''


class PackedShadow(unittest.TestCase):
    def test_profile_guards(self):
        self.assertTrue(CC, 'requires a C++ compiler')
        source = '''#include <cstddef>
void *IOMallocData(size_t);
void IOFreeData(void *,size_t);
#include "Nx769jHfsShadow.h"
'''
        for missing, extra, reason in (('NX769J_HFS_SHADOW_GROW', [], 'Packing is restricted'),
                                       ('NX769J_HFS_SHADOW', [], 'Packing is restricted'),
                                       ('NX769J_HFS_SHADOW_PACK', ['-DNX769J_HFS_SHADOW_PACK=0'], 'Packing is restricted'),
                                       ('', ['-DNX769J_HFS_16G=1'], 'Packing is restricted'),
                                       ('', ['-DKERNEL=1'], 'Host codec in a kernel build')):
            with self.subTest(missing=missing, extra=extra):
                args = [f'-D{name}=1' for name in DEFINES if name != missing]
                r = subprocess.run([CC, '-std=c++17', '-fsyntax-only', '-I', str(INCLUDE), *args, *extra,
                                    '-x', 'c++', '-'], input=source, capture_output=True, text=True, timeout=20)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(reason, r.stderr)

    def test_pack_read_overwrite_and_recycle(self):
        self.assertTrue(CC, 'requires C++17 and liblz4')
        lib = ctypes.util.find_library('lz4')
        link = ['-l:' + lib] if lib and sys.platform.startswith('linux') and '/' not in lib else ['-llz4']
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'shadow_pack'
            args = [f'-D{name}=1' for name in DEFINES]
            subprocess.run([CC, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-fno-rtti', '-fno-exceptions', *shlex.split(os.getenv('CXXFLAGS', '')),
                            '-UNDEBUG', '-I', str(INCLUDE), *args, '-x', 'c++', '-', '-o', str(exe), *link],
                           input=FIXTURE, text=True, check=True, timeout=60)
            subprocess.run([exe], check=True, timeout=60)


if __name__ == '__main__':
    unittest.main()
