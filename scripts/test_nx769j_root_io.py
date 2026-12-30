"""Exercise the resident read loop, including concurrent scratch reuse.

Use CXXFLAGS to run the fixtures with the host compiler's sanitizers.
They replace the disk, allocator, clock and block verifier.
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


class RootIo(unittest.TestCase):
    @staticmethod
    def read_loop():
        root = Path(__file__).resolve().parents[1]
        code = (root / "package/storage/Nx769jResidentRoot.cpp").read_text()
        start = code.index("#if defined(NX769J_RESIDENT_CS_STATS)")
        end = code.index('extern "C" int nx769j_resident_volume_matches', start)
        return code[start:end]

    @unittest.skipUnless(shutil.which("c++"), "requires a C++ compiler")
    def test_verified_read_boundaries(self):
        fixture = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
constexpr size_t VR_BLOCK_BYTES=4096, N=4096*96;
constexpr int VR_OK=0;
bool online=true;
unsigned allocations,reads,verifications,failReadAt;
int views[2],vr_xnu_crypto;
uint64_t nxRootBytes[]={N,N},nxRootStart[]={0,0},bad=UINT64_MAX;
uint8_t disk[N],dst[N];
size_t allocated,peak,maxAllocation=131072;
uint64_t ticks;
uint64_t mach_absolute_time(){return ++ticks;}
void nanoseconds_to_absolutetime(uint64_t n,uint64_t *v){*v=n/10;}
void absolutetime_to_nanoseconds(uint64_t n,uint64_t *v){*v=n*10;}
#define IOLog printf
void *IOMallocData(size_t n){
    assert(!allocated && n && n<=131072 && !(n%4096));
    ++allocations;
    if(n>maxAllocation)return nullptr;
    allocated=peak=n;return new uint8_t[n];
}
void IOFreeData(uint8_t *p,size_t n){assert(n==allocated);allocated=0;delete[] p;}
int nx769j_resident_read(uint64_t first,unsigned count,uint8_t *p){
    assert(count && count*4096<=allocated && first+count<=96);
    ++reads;
    if(reads==failReadAt)return 1;
    memcpy(p,disk+4096*first,count*4096);return 0;
}
int vr_verify_block(int *,uint64_t block,uint8_t *p,size_t n,int *){
    ++verifications;
    assert(n==4096 && !memcmp(p,disk+4096*block,n));return block==bad;
}
""" + self.read_loop() + r"""
#if defined(NX769J_RESIDENT_CS_STATS) && NX769J_RESIDENT_CS_STATS
extern "C" {
uint64_t cs_native4k_read_ticks,cs_native4k_hash_ticks,cs_native4k_bytes;
unsigned long cs_native4k_full_blocks,cs_native4k_page_checks,cs_native4k_ready_blobs;
}
#endif
int main(int argc,char **){
    for(size_t i=0;i<N;i++) disk[i]=uint8_t(i*31+i/4096);
    if(argc>1){
        assert(nx769j_verified_read(0,0,1,dst));
        assert(nx769j_verified_read(1,0,8192,dst));
        bad=0;
        assert(!nx769j_verified_read(0,0,1,dst));
        bad=UINT64_MAX;
        failReadAt=reads+1;
        assert(!nx769j_verified_read(1,0,1,dst));
        ticks=499999900;
        maxAllocation=0;
        assert(!nx769j_verified_read(0,0,1,dst));
        maxAllocation=131072;
#if defined(NX769J_RESIDENT_CS_STATS) && NX769J_RESIDENT_CS_STATS
        cs_native4k_bytes=5368709120ULL;
        cs_native4k_read_ticks=6178099999ULL;
        cs_native4k_hash_ticks=12000000000ULL;
        cs_native4k_full_blocks=327680;
        cs_native4k_page_checks=4294967297UL;
        cs_native4k_ready_blobs=78;
#endif
        ticks=500000010;
        assert(nx769j_verified_read(1,0,1,dst));
        return 0;
    }
    const size_t offsets[]={0,1,4095,4096,8191};
    const size_t lengths[]={0,1,4095,4096,4097,131071,131072,131073,262149};
    for(auto off:offsets)for(auto len:lengths){
        peak=0;memset(dst,0x55,N);
        assert(nx769j_verified_read(0,off,len,dst));
        assert(!allocated && !memcmp(dst,disk+off,len) && dst[len]==0x55);
        if(!len)assert(!peak);
        if(!off && len==4096)assert(peak==4096);
    }
    assert(nx769j_verified_read(1,N-1,1,dst));
    assert(!nx769j_verified_read(1,N-1,2,dst));
    assert(!nx769j_verified_read(2,0,1,dst));
    assert(!nx769j_verified_read(0,1,SIZE_MAX,dst));
    // With the original large scratch unavailable, read 34 pages in five batches.
    maxAllocation=7*4096;
    allocations=reads=verifications=0;
    memset(dst,0x55,N);
    assert(nx769j_verified_read(1,4095,131074,dst));
    assert(!allocated && peak==7*4096 && allocations==2 && reads==5 && verifications==34);
    assert(!memcmp(dst,disk+4095,131074) && dst[131074]==0x55);
    // A failed batch exposes none of its pages. Earlier verified bytes remain.
    constexpr size_t prior=7*4096-4095;
    for(unsigned failure=1;failure<=2;++failure){
        allocations=reads=verifications=0;
        memset(dst,0x55,N);
        failReadAt=failure==1 ? 2 : 0;
        bad=failure==2 ? 9 : UINT64_MAX;
        assert(!nx769j_verified_read(1,4095,131074,dst));
        assert(!allocated && allocations==2 && reads==2);
        assert(verifications==(failure==1 ? 7u : 10u));
        assert(!memcmp(dst,disk+4095,prior));
        for(size_t i=prior;i<131074;++i)assert(dst[i]==0x55);
    }
    bad=UINT64_MAX;
    maxAllocation=4096;
    allocations=reads=verifications=0;
    memset(dst,0x55,N);
    assert(nx769j_verified_read(1,4095,131074,dst));
    assert(!allocated && peak==4096 && allocations==3 && reads==34 && verifications==34);
    assert(!memcmp(dst,disk+4095,131074) && dst[131074]==0x55);
    // A bad page must not be copied or retried, even on the small buffer path.
    reads=verifications=0;
    memset(dst,0x55,N);bad=2;
    assert(!nx769j_verified_read(1,4095,8194,dst) && !allocated);
    assert(reads==3 && verifications==3 && dst[4097]==0x55 && dst[8193]==0x55);
    maxAllocation=131072;
    memset(dst,0x55,N);bad=1;
    assert(!nx769j_verified_read(0,4095,2,dst) && dst[0]==0x55 && !allocated);
    failReadAt=1;reads=verifications=0;
    assert(!nx769j_verified_read(0,0,1,dst) && dst[0]==0x55 && !allocated);
    assert(reads==1 && verifications==0);
    maxAllocation=0;allocations=reads=0;
    assert(!nx769j_verified_read(0,0,4097,dst) && !allocated && allocations==2 && reads==0);
    assert(!nx769j_verified_read(0,0,1,dst) && !allocated && allocations==3 && reads==0);
    assert(!nx769j_verified_read(0,0,9*4096,dst) && !allocated && allocations==6 && reads==0);
    // Keep the original path for small requests, including an eight-page failure.
    maxAllocation=7*4096;
    failReadAt=0;bad=UINT64_MAX;
    allocations=reads=0;
    assert(nx769j_verified_read(0,0,7*4096,dst) && !allocated && allocations==1 && reads==1);
    assert(nx769j_verified_read(0,0,8*4096,dst) && !allocated && allocations==3 && reads==9);
    // Replay the twelve R252 page-fallback request sizes.
    const unsigned counts[]={11,15,13,10,11,10,9,9,14,9,15,9};
    allocations=reads=verifications=0;
    for(unsigned count:counts){
        memset(dst,0x55,N);
        assert(nx769j_verified_read(0,0,count*4096,dst));
        assert(!allocated && !memcmp(dst,disk,count*4096) && dst[count*4096]==0x55);
    }
    assert(allocations==24 && reads==26 && verifications==135);
}
"""
        for enabled in (False, True):
            with self.subTest(cs_stats=enabled):
                self.check_fixture(fixture, enabled)

    def check_fixture(self, fixture, enabled):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "root_io"
            flags = shlex.split(os.getenv("CXXFLAGS", "")) + ["-UNDEBUG"]
            if enabled:
                flags.append("-DNX769J_RESIDENT_CS_STATS=1")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Werror", *flags, "-x", "c++",
                            "-", "-o", str(exe)], input=fixture, text=True, check=True)
            result = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for stage in ("batch-fallback", "page-fallback", "allocation", "transport", "verify"):
                self.assertIn(f"stage={stage} ", result.stdout)
            self.assertIn("stage=batch-fallback volume=1 block=0 count=32 code=0", result.stdout)
            self.assertIn("stage=page-fallback volume=1 block=0 count=32 code=0", result.stdout)
            self.assertIn("stage=transport volume=1 block=7 count=7 code=1", result.stdout)
            self.assertIn("stage=verify volume=1 block=9 count=1 code=1", result.stdout)
            self.assertIn("stage=verify volume=1 block=2 count=1 code=1", result.stdout)
            output = subprocess.check_output([exe, "stats"], text=True).splitlines()
            samples = [line for line in output if not line.startswith("NX769J ROOT_EVENT ")]
            expected = ["NX769J ROOTIO n=1 blocks=1 read_ms=0 verify_ms=0 total_ms=0 failed=0"]
            if enabled:
                expected += [
                    "NX769J ROOTVOL n=1 blocks0=1 blocks1=0 failed0=0 failed1=0",
                    "NX769J CS4K n=1 bytes=0 read_ms=0 hash_ms=0 full_blocks=0 page_checks=0 ready_blobs=0",
                ]
            expected.append("NX769J ROOTIO n=6 blocks=5 read_ms=0 verify_ms=0 total_ms=0 failed=3")
            if enabled:
                expected += [
                    "NX769J ROOTVOL n=6 blocks0=2 blocks1=3 failed0=2 failed1=1",
                    "NX769J CS4K n=6 bytes=5368709120 read_ms=61780 hash_ms=120000 "
                    "full_blocks=327680 page_checks=4294967297 ready_blobs=78",
                ]
            self.assertEqual(samples, expected)

    @unittest.skipUnless(shutil.which("c++"), "requires a C++ compiler")
    def test_private_quarter_scratch(self):
        fixture = r"""
#include <atomic>
#include <cassert>
#include <condition_variable>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <new>
#include <thread>
#include <vector>
constexpr size_t VR_BLOCK_BYTES=4096, batch=32*4096, quarter=2*batch, span=4*quarter;
constexpr int VR_OK=0;
bool online=true;
const uint64_t nxRootBytes[]={span,span},nxRootStart[]={4096,span+4096};
int views[]={0,1},vr_xnu_crypto;
#if NX769J_RESIDENT_SHA2
int nx_page_crypto;
void nx769j_sha2_report(){}
extern "C" {
uint64_t cs_native4k_read_ticks,cs_native4k_hash_ticks,cs_native4k_bytes;
unsigned long cs_native4k_full_blocks,cs_native4k_page_checks,cs_native4k_ready_blobs;
}
#endif
uint8_t disk[2][span];
std::mutex disk_lock;
std::atomic<uint64_t> ticks,allocations,frees,live,commands,checks;
bool timed;
uint64_t mach_absolute_time(){return ++ticks;}
void nanoseconds_to_absolutetime(uint64_t n,uint64_t *v){*v=n;}
void absolutetime_to_nanoseconds(uint64_t n,uint64_t *v){*v=n;}
void IOLog(const char *format,...){
    if(!timed) return;
    va_list args;
    va_start(args,format);
    vprintf(format,args);
    va_end(args);
}
thread_local size_t max_bytes=batch;
thread_local unsigned calls,verified,fail_command,corrupt;
thread_local unsigned pairs;
thread_local bool tracked;
constexpr auto alignment=std::align_val_t{4096};
void *IOMallocData(size_t n){
    assert(n && n<=batch && n%4096==0);
    ++allocations;
    if(n>max_bytes) return nullptr;
    size_t header=tracked?48:0;
    auto *p=static_cast<uint8_t *>(::operator new(n+header,alignment))+header;
    live+=n;
    memset(p,0xac,n);
    return p;
}
void IOFreeData(uint8_t *p,size_t n){
    assert(p && n<=live && n<=batch);
    live-=n;
    ++frees;
    ::operator delete(p-(tracked?48:0),alignment);
}

// Make every worker acquire a distinct buffer before the first command,
// then wait until the entire group has finished before the next round.
struct Barrier {
    std::mutex lock;
    std::condition_variable cv;
    unsigned width=0,waiting=0,phase=0;
    void wait(){
        std::unique_lock<std::mutex> guard(lock);
        unsigned round=phase;
        if(++waiting==width){
            waiting=0;
            ++phase;
            cv.notify_all();
        }else{
            cv.wait(guard,[&]{return round!=phase;});
        }
    }
} gate;

int nx769j_resident_read(uint64_t first,unsigned count,uint8_t *p){
    ++calls;
    if(gate.width && calls==1) gate.wait();
    std::lock_guard<std::mutex> guard(disk_lock);
    ++commands;
    unsigned v=(first-1)/(span/4096);
    size_t at=(first-1)%(span/4096)*4096;
    assert(v<2 && count && count<=32 && at+count*4096<=span);
    if(timed) ticks+=4000000;
    if(calls==fail_command) return 1;
    memcpy(p,disk[v]+at,count*4096);
    if(corrupt>verified && corrupt<=verified+count) p[(corrupt-verified-1)*4096+17]^=1;
    return 0;
}
#if NX769J_UFS_ROOT_PAIR
thread_local int pair_result;
extern "C" int nx769j_resident_read_pair(uint64_t first,void *out0,void *out1){
    assert(!calls && !verified && !pairs && out0 && out1 && out0!=out1);
    ++pairs;
    if(timed) ticks+=3000000;
    if(pair_result==-1) return -1;
    if(gate.width) gate.wait();
    std::lock_guard<std::mutex> guard(disk_lock);
    unsigned v=(first-1)/(span/4096);
    size_t at=(first-1)%(span/4096)*4096;
    assert(v<2 && at+quarter<=span);
    calls=2;
    commands+=2;
    memcpy(out1,disk[v]+at+batch,batch);
    memcpy(out0,disk[v]+at,batch);
    if(corrupt){
        auto *half=static_cast<uint8_t *>(corrupt>32?out1:out0);
        half[((corrupt-1)%32)*4096+17]^=1;
    }
    return pair_result;
}
#endif
int vr_verify_block(int *view,uint64_t block,uint8_t *p,size_t n,int *crypto){
#if NX769J_RESIDENT_SHA2
    assert(crypto==&nx_page_crypto);
#else
    assert(crypto==&vr_xnu_crypto);
#endif
    if(timed) ticks+=1000000;
    ++verified;
    ++checks;
    assert(n==4096 && block<span/4096);
    return memcmp(p,disk[*view]+block*4096,n)!=0;
}
""" + self.read_loop() + r"""
void request(unsigned v,size_t offset=0,size_t length=quarter,
             unsigned shift=0,size_t expected=SIZE_MAX){
    std::vector<uint8_t> buf(length+8192,0x59);
    uint8_t *dst=buf.data()+4096-reinterpret_cast<uintptr_t>(buf.data())%4096+shift;
    calls=verified=pairs=0;
    if(expected==SIZE_MAX) expected=length;
    assert(nx769j_verified_read(v,offset,length,dst)==(expected==length));
    assert(!memcmp(dst,disk[v]+offset,expected) && dst[-1]==0x59);
    for(size_t i=expected;i<=length;i++) assert(dst[i]==0x59);
}
void empty_pool(unsigned count){
    assert(live==count*batch && count<=4);
    for(unsigned i=0;i<count;i++){
        uint8_t *p=root_scratch_take();
        assert(p);
        for(size_t j=0;j<batch;j++) assert(p[j]==0);
        IOFreeData(p,batch);
    }
    assert(!root_scratch_take() && live==0);
}
void parallel(unsigned workers,unsigned rounds,bool synchronized){
    gate.width=synchronized?workers:0;
    allocations=frees=commands=checks=0;
    std::vector<std::thread> threads;
    for(unsigned w=0;w<workers;w++) threads.emplace_back([=]{
        for(unsigned i=0;i<rounds;i++){
            request((w+i)%2,((w*31+i*47)%192)*4096);
            assert(calls==2 && verified==64);
#if NX769J_UFS_ROOT_PAIR
            assert(pairs==1);
#else
            assert(!pairs);
#endif
            if(gate.width) gate.wait();
        }
    });
    for(auto &t:threads) t.join();
    gate.width=0;
    assert(commands==workers*rounds*2 && checks==workers*rounds*64);
    const auto retained=allocations-frees;
    if(synchronized){
        const unsigned buffers=workers*(NX769J_UFS_ROOT_PAIR?2:1);
        assert(retained==4 && allocations==4+(buffers-4)*rounds);
    }else{
        // A serial schedule can use just one of the four slots.
        assert(retained>=1 && retained<=4);
    }
    empty_pool(retained);
}
int main(int argc,char **){
    for(unsigned v=0;v<2;v++) for(size_t i=0;i<span;i++)
        disk[v][i]=uint8_t(v*113+i*17+(i/4096)*23);
#if NX769J_UFS_ROOT_PAIR
    if(argc>1){
        timed=true;
        constexpr uint64_t interval=5000000000ULL;
        request(1,4096);
        ticks+=interval;
        corrupt=34;
        request(1,7*4096,quarter,0,0);
        corrupt=0;
        ticks+=interval;
        pair_result=5;
        request(0,17*4096,quarter,0,0);
        ticks+=interval;
        pair_result=-1;
        request(0,17*4096);
        ticks+=interval;
        fail_command=2;
        request(1,31*4096,quarter,0,batch);
        empty_pool(1);
        return 0;
    }
#else
    (void)argc;
#endif
    // Warm a slot, then reject partial batches, misalignment and tracked storage.
    tracked=true;
    request(0);
    tracked=false;
    empty_pool(0);
#if NX769J_UFS_ROOT_PAIR
    request(0);
    assert(calls==2 && verified==64 && pairs==1);
    auto before=allocations.load();
    request(1,0,batch); assert(!pairs);
    request(1,0,quarter-1); assert(!pairs);
    request(1,0,quarter+1); assert(!pairs);
    request(1,1); assert(!pairs);
    request(1,0,quarter,1); assert(!pairs);
    assert(allocations==before+5 && live==2*batch);
    max_bytes=0;
    request(1,span-quarter);
    assert(allocations==before+5 && pairs==1 && verified==64);
    // Leave one full scratch available. Failing the second allocation
    // must preserve the original two single-command reads.
    IOFreeData(root_scratch_take(),batch);
    request(1,4096);
    assert(allocations==before+6 && !pairs && calls==2 && verified==64);
    empty_pool(1);
#else
    request(0);
    assert(calls==2 && verified==64);
    auto before=allocations.load();
    request(1,0,batch);
    request(1,0,quarter-1);
    request(1,0,quarter+1);
    request(1,1);
    request(1,0,quarter,1);
    assert(allocations==before+5 && live==batch);
    max_bytes=0;
    request(1,4096);
    assert(allocations==before+5 && calls==2 && verified==64);
    empty_pool(1);
#endif

    // Neither fallback size is retained. Exhaustion never reaches transport.
    for(unsigned pages:{7u,1u,0u}){
        max_bytes=pages*4096;
        request(1,0,quarter,0,pages?quarter:0);
        assert(calls==(pages?((64+pages-1)/pages):0) && verified==(pages?64u:0u));
        assert(!pairs);
        empty_pool(0);
    }
    max_bytes=batch;
#if NX769J_UFS_ROOT_PAIR
    for(unsigned page=1;page<=64;++page){
        request(0);
        corrupt=page;
        request(1,4096,quarter,0,0);
        assert(pairs==1 && calls==2 && verified==page);
        corrupt=0;
        empty_pool(0);
    }
    for(int error:{1,5,-2}){
        pair_result=error;
        request(1,4096,quarter,0,0);
        assert(pairs==1 && calls==2 && !verified);
        empty_pool(0);
    }
    pair_result=-1;
    request(1,4096);
    assert(pairs==1 && calls==2 && verified==64);
    empty_pool(2);
    pair_result=0;
#else
    for(unsigned page:{1u,32u,33u,64u}){
        request(0);
        corrupt=page;
        request(1,4096,quarter,0,page>32?batch:0);
        assert(verified==page && calls==(page+31)/32);
        corrupt=0;
        empty_pool(0);
    }
    for(unsigned cmd:{1u,2u}){
        request(1);
        fail_command=cmd;
        request(0,0,quarter,0,(cmd-1)*batch);
        assert(calls==cmd && verified==32*(cmd-1));
        fail_command=0;
        empty_pool(0);
    }
#endif
    parallel(4,256,true);
    parallel(8,8,true);
    parallel(12,32,false);
}
"""
        for enabled, sha2 in ((0, 0), (1, 0), (1, 1)):
            with self.subTest(pair=enabled, sha2=sha2), tempfile.TemporaryDirectory() as d:
                exe = Path(d) / "root_scratch"
                subprocess.run(["c++", "-std=c++17", "-O2", "-pthread", "-Wall", "-Werror",
                                *shlex.split(os.getenv("CXXFLAGS", "")), "-UNDEBUG",
                                f"-DNX769J_UFS_ROOT_PAIR={enabled}", f"-DNX769J_RESIDENT_SHA2={sha2}",
                                f"-DNX769J_RESIDENT_CS_STATS={sha2}", "-x", "c++", "-", "-o", str(exe)],
                               input=fixture, text=True, check=True)
                subprocess.run([exe], timeout=45, check=True)
                if enabled:
                    log = subprocess.check_output([exe, "stats"], text=True, timeout=10)
                    self.assertIn("stage=verify volume=1 block=40 count=1 code=1", log)
                    self.assertIn("stage=transport volume=0 block=17 count=64 code=5", log)
                    self.assertIn("stage=transport volume=1 block=63 count=32 code=1", log)
                    self.assertEqual(log.count("NX769J ROOT_EVENT "), 3)
                    self.assertEqual([line for line in log.splitlines() if line.startswith("NX769J ROOTIO ")], [
                        "NX769J ROOTIO n=1 blocks=64 read_ms=3 verify_ms=64 total_ms=67 failed=0",
                        "NX769J ROOTIO n=2 blocks=128 read_ms=6 verify_ms=98 total_ms=104 failed=1",
                        "NX769J ROOTIO n=3 blocks=128 read_ms=9 verify_ms=98 total_ms=107 failed=2",
                        "NX769J ROOTIO n=4 blocks=192 read_ms=20 verify_ms=162 total_ms=182 failed=2",
                        "NX769J ROOTIO n=5 blocks=224 read_ms=31 verify_ms=194 total_ms=225 failed=3",
                    ])
                    if sha2:
                        self.assertIn("NX769J ROOTVOL n=5 blocks0=64 blocks1=160 failed0=1 failed1=2", log)


if __name__ == "__main__":
    unittest.main()
