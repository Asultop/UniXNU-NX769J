"""Exercise the R64 display lease import snippets without a device."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/drivers/Adreno740/nx769j-zzzzz-ios27-splash.patch'


class SplashImport(unittest.TestCase):
    def test_physical_span_and_lifetime(self):
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('host compiler unavailable')
        added = '\n'.join(line[1:] for line in PATCH.read_text().splitlines()
                          if line.startswith('+') and not line.startswith('+++'))

        def take(begin, end):
            start = added.index(begin)
            return added[start:added.index(end, start)]

        helpers = take('extern "C" bool nx769j_gc_lease_pa', '    // The display provider')
        claim = take('    uint64_t pa=0;', '        // Ordinary imports')
        release = take('    if(leased_pa_)', '    if(imported()')
        check_map = take('    if(entry->memory.leasedPa() &&', '        if(entry->memory.leasedPa())')
        self.assertEqual(added.count('if(imported() && owner_uncached_)'), 2)
        self.assertIn('if(nxSplashPage(physical))', added)
        self.assertIn('if(entry->memory.leasedPa())return kIOReturnNotPermitted;', added)
        self.assertIn('!nx769j_gc_pa_active(entry->memory.leasedPa())', added)
        test = r"""
#include <cstdint>
#include <cstdio>
#include <cassert>
""" + helpers + r"""
struct NativeAdrenoPhysicalSpan { uint64_t offset,physical,bytes; };
enum { kIOReturnSuccess, kIOReturnNotPermitted, kIOReturnBusy, kIOReturnNoMemory, kIOReturnNotReady };
static uint64_t grant, active;
static int authorized, native_adreno_import_stage;
static bool failAlloc;
#define IONewData(T,n) (failAlloc?nullptr:new T[n])
extern "C" bool nx769j_gc_lease_pa(void *task, uint64_t address, uint64_t bytes, uint64_t *out) {
    if(task!=&authorized || address!=0x4000 || bytes!=11071488)return false;
    *out=grant;
    return true;
}
extern "C" bool nx769j_gc_pa_active(uint64_t pa) {return pa==active;}
struct Mem {
    NativeAdrenoPhysicalSpan *spans_=nullptr;
    uint64_t span_capacity_=0,span_count_=0,leased_pa_=0,bytes_=0;
    bool owner_uncached_=false,prepared_=false;
    uint64_t leasedPa() const {return leased_pa_;}
    int claim(void *task,uint64_t address,uint64_t bytes,uint64_t limit=1ull<<32) {
""" + claim + r"""
        return -1; // ordinary import
    }
    int release() {
""" + release + r"""
        delete[] spans_;
        spans_=nullptr;
        return 0;
    }
};
struct Entry { Mem memory; };
struct Map {unsigned writeback,shareability,permissions;};
int checkMap(Entry *entry, const Map *request) {
""" + check_map + r"""
    return kIOReturnSuccess;
}
int main() {
    static_assert(nxPageBytes==11071488 && nxSlotStride==11075584);
    assert(!nxSplashPage(nxSplashStart-4096) && nxSplashPage(nxSplashStart));
    assert(nxSplashPage(nxSplashEnd-4096) && !nxSplashPage(nxSplashEnd));
    Entry e; auto &a=e.memory;
    assert(a.claim(nullptr,0x4000,nxPageBytes)==-1);
    assert(a.claim(&authorized,0x5000,nxPageBytes)==-1);
    assert(a.claim(&authorized,0x4000,nxPageBytes-4096)==-1);
    const uint64_t bad[]={0, nxSplashStart, nxSplashEnd, nxSplashStart+nxSlotStride+4096};
    for(auto pa:bad) {
        grant=active=pa;
        assert(a.claim(&authorized,0x4000,nxPageBytes)==kIOReturnNotPermitted);
    }
    const uint64_t allowed[]={0xe43d0000,0xe4e60000,0xe58f0000};
    for(auto pa:allowed) {
        grant=pa; active=0;
        assert(a.claim(&authorized,0x4000,nxPageBytes)==kIOReturnNotPermitted);
        active=pa;
        assert(a.claim(&authorized,0x4000,nxPageBytes,pa+nxPageBytes-1)==kIOReturnNotPermitted);
        failAlloc=true;
        assert(a.claim(&authorized,0x4000,nxPageBytes)==kIOReturnNoMemory);
        failAlloc=false;
        assert(!a.claim(&authorized,0x4000,nxPageBytes));
        assert(a.owner_uncached_ && a.prepared_ && a.span_count_==1);
        assert(a.spans_[0].physical==pa && a.spans_[0].bytes==nxPageBytes);
        Mem b;
        assert(b.claim(&authorized,0x4000,nxPageBytes)==kIOReturnBusy);
        const Map normal={0,2,3}, wb={1,2,3}, inner={0,3,3}, ro={0,2,1};
        assert(!checkMap(&e,&normal) && checkMap(&e,&wb) && checkMap(&e,&inner) && checkMap(&e,&ro));
        active=0;
        assert(checkMap(&e,&normal)==kIOReturnNotPermitted);
        assert(!a.release() && !a.leased_pa_ && !a.prepared_);
        active=pa;
        assert(!b.claim(&authorized,0x4000,nxPageBytes) && !b.release());
    }
}
"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'splash.cpp'
            binary = path.with_suffix('.exe')
            path.write_text(test)
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            str(path), '-o', str(binary)], check=True, timeout=90)
            subprocess.run([str(binary)], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
