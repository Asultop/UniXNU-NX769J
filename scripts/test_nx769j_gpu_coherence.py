"""Model the four CP copy outcomes and verify the R64 cache admission gates."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROGRAM = r'''
#include "Nx769jGpuCoherence.h"
#include <cassert>
#include <cstring>
using namespace nx769j_coherence;
constexpr unsigned GpuPageBytes=4096, NativeAdrenoClean=1, AdrenoPM4Success=0;
constexpr uint64_t GpuClientVaStart=1ull<<32;
static unsigned native_adreno_io_coherent, live, mode;
static void say(const char *, ...) {}
static int AdrenoPM4Type7(unsigned op, unsigned len, uint32_t *cmd) {
    *cmd=(op<<16)|len;
    return 0;
}
static int commandClock() {return 0;}
struct NativeAdrenoMemory {
    uint32_t cpu[Words], dram[Words];
    bool active=false, wb=false, importedPage=false, wc=false, nc=false;
    bool system() const { return true; }
    bool imported() const { return importedPage; }
    bool writeCombined() const { return wc; }
    bool ownerUncached() const { return nc; }
    bool backed() const { return active; }
    int allocate(unsigned n,unsigned bits,bool contiguous,unsigned max) {
        assert(n==4096 && bits==40 && contiguous && max==n && !active);
        ++live; active=true;
        return 0;
    }
    void *mapping(){return cpu;}
    int spanCount(){return 1;}
    int release(){assert(active);active=false;--live;return 0;}
    int acquireDeviceWrites(unsigned off,unsigned bytes) {
        assert(!off && bytes==4096);
        memcpy(cpu,dram,sizeof(cpu));
        return 0;
    }
};
static int NativeAdrenoMaintainOwnedPages(void *p,unsigned n, unsigned op) {
    assert(n==4096 && op==NativeAdrenoClean);
    auto *b=static_cast<NativeAdrenoMemory *>(p);
    memcpy(b->dram,b->cpu,n);
    return 0;
}
static NativeAdrenoMemory *buffers[8];
struct NativeAdrenoVm {
    int map(NativeAdrenoMemory *bo,unsigned upper,uint64_t va,unsigned perm,unsigned wb,
            unsigned sh,uint64_t *h) {
        unsigned i=unsigned((va-GpuClientVaStart)/4096);
        assert(!upper && i<8 && !buffers[i]);
        if(mode==4 && i==5)return 1;
        assert(perm==((i&1)?3u:1u));
        assert(wb==(i==2 || i==5) && sh==(wb?3u:2u));
        *h=i+1;bo->wb=wb;buffers[i]=bo;
        return 0;
    }
    int unmap(uint64_t h){assert(h && h<=8 && buffers[h-1]);buffers[h-1]=nullptr;return 0;}
};
struct NativeAdrenoRing {
    unsigned submitted=5,done=5;
    unsigned lastSubmitted() const{return submitted;}
    unsigned completedFence() const{return done;}
    int submit(uint32_t *packet,unsigned count,uint32_t *fence) {
        assert(count==28 && live==8);
        for(unsigned i=0;i<8;i+=2,packet+=7){
            assert(packet[0]==0x750005 && packet[1]==1024 && packet[6]==0x120000);
            assert(packet[2]==4096*i && packet[3]==1 && packet[4]==4096*(i+1) && packet[5]==1);
            auto &s=*buffers[i];auto &d=*buffers[i+1];
            memcpy(d.dram,(s.wb && mode!=1) || mode==3 ? s.cpu:s.dram,4096);
            if((d.wb && mode!=2) || mode==3)memcpy(d.cpu,d.dram,4096);
        }
        *fence=++submitted;
        return 0;
    }
    int wait(uint32_t fence,const int *,unsigned us,uint32_t *seen){
        assert(us==200000 && fence==submitted);
        if(mode==5)return 1;
        *seen=done=submitted;
        return 0;
    }
};
@PROBE@
int main(){
    NativeAdrenoMemory bo{};
    struct Mapping {NativeAdrenoMemory *memory;unsigned writeback,shareability,permissions;};
    for(unsigned f=0;f<128;++f) {
        bo.wc=f&1;bo.importedPage=f&2;bo.nc=f&4;
        Mapping m{&bo,(f&8)?0u:1u,(f&16)?2u:3u,(f&32)?3u:1u};
        assert(skip(m,(f&64)?0:1)==(f==0));
    }
    Evidence minimum{48,1024,48,1024,1024,1024};
    assert(minimum.passed());
    minimum.dirtyLines=47;assert(!minimum.passed());
    minimum.dirtyLines=48;minimum.residentLines=47;assert(!minimum.passed());
    NativeAdrenoRing ring;
    NativeAdrenoVm vm;
    for(mode=0;mode<=5;++mode) {
        native_adreno_io_coherent=0;
        assert(qualifyCoherence(&vm,&ring)==(mode!=5));
        assert(native_adreno_io_coherent==(mode==0));
        assert(live==(mode==5?8u:0u));
    }
}
'''


class CoherenceTest(unittest.TestCase):
    def test_probe_and_mapping_controls(self):
        cxx = shutil.which('clang++') or shutil.which('g++') or shutil.which('c++')
        self.assertIsNotNone(cxx)
        src = (ROOT / 'package/gpu/GpuPublish.cpp').read_text(encoding='utf-8')
        probe = src[src.index('static NativeAdrenoMemory coherencePages'):].split('#endif', 1)[0]
        probe = probe.replace('__asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));', 'ctr = 4u << 16;')
        probe = probe.replace('__builtin_arm_dsb(0xf);', '')
        with tempfile.TemporaryDirectory() as temp:
            source, binary = Path(temp) / 'test.cpp', Path(temp) / 'test.exe'
            source.write_text(PROGRAM.replace('@PROBE@', probe), encoding='utf-8')
            subprocess.run([cxx, '-O2', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT / 'package/gpu'), str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)

    def test_no_implicit_import_exemption(self):
        patch = ROOT / 'patches/drivers/Adreno740/nx769j-zzzz-ios27-coherence.patch'
        additions = '\n'.join(line[1:] for line in patch.read_text().splitlines() if line.startswith('+'))
        self.assertNotIn('importedUntouched', additions)
        self.assertIn('writeback && memory->imported()', additions)
        self.assertIn('nx769j_coherence::skip(mapping,native_adreno_io_coherent)', additions)
        self.assertIn('!request->writeback && !handle', additions)


if __name__ == '__main__':
    unittest.main()
