"""Exercise the Resident 24A446 detach-mode operation with host IOKit mocks."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

DISPLAY = Path(__file__).resolve().parents[1] / 'package/display'

MODEL = r"""
#include <array>
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>
using IOReturn = int;
using IOLock = std::mutex;
using task_t = void *;
enum {kIOReturnSuccess, kIOReturnBadArgument, kIOReturnNotPermitted, kIOReturnNotFound,
      kIOReturnIOError, kIOReturnUnsupported};
struct IOExternalMethodArguments {
    const uint64_t *scalarInput=nullptr;
    uint32_t scalarInputCount=0,scalarOutputCount=0;
    void *asyncWakePort=nullptr;
    unsigned asyncReferenceCount=0;
    const void *structureInput=nullptr;
    uint32_t structureInputSize=0;
    void *structureInputDescriptor=nullptr, *structureOutput=nullptr;
    uint32_t structureOutputSize=0,structureOutputDescriptorSize=0;
    void *structureOutputDescriptor=nullptr, *structureVariableOutputData=nullptr;
};
static std::mutex publish;
static IOLock *sweet_surface_lock=&publish;
static thread_local task_t self;
static thread_local IOLock *held;
static task_t current_task(){return self;}
static void IOLockLock(IOLock *lock){assert(lock && !held);lock->lock();held=lock;}
static void IOLockUnlock(IOLock *lock){assert(held==lock);held=nullptr;lock->unlock();}
static void sweet_surf_log_once(const char*, unsigned){assert(!held);}
#define IOLog(...) do { assert(!held); } while (0)
struct Page {
    alignas(8) std::array<uint8_t,4096> data;
    size_t bytes=4096;
    int offset=0;
    std::atomic<bool> pause{false},entered{false};
    size_t getLength() const {return bytes;}
    void *getBytesNoCopy(){
        assert(!held);
        if(pause){entered=true;while(pause)std::this_thread::yield();}
        return offset<0 ? nullptr : data.data()+offset;
    }
    uint64_t word(size_t pos)const{
        uint64_t x;memcpy(&x,data.data()+pos,sizeof(x));return x;
    }
};
struct SweetSurface {
    unsigned id=11;
    Page storage;
    Page *state=&storage;
    std::atomic<unsigned> users{1};
    void retain(){assert(held && users++);}
    void release(){assert(!held && users--);}
};
struct SweetSurfaceRef { SweetSurface *surface; };
struct OSArray {
    SweetSurfaceRef *ref;
    unsigned getCount(){assert(held);return ref?1:0;}
    SweetSurfaceRef *getObject(unsigned idx){assert(!idx && held);return ref;}
};
struct Client {
    task_t fTask=this;
    IOLock lock;
    IOLock *fLock=&lock;
    OSArray refs{};
    OSArray *fRefs=&refs;
    bool fValuesClosed=false;
    IOReturn call(IOExternalMethodArguments *args,unsigned selector=43){
        @DISPATCH@
        return -1;
    }
    IOReturn update(uint64_t mask,uint64_t bits,uint64_t stamp=0){
        uint64_t input[4]={11,mask,bits,stamp};
        IOExternalMethodArguments args{input,4};
        args.structureInput=input;  // non-null MIG placeholders with zero size
        args.structureOutput=input;
        return call(&args);
    }
};
"""

CASES = r"""
int main(){
    SweetSurface s;
    auto &page=s.storage;
    page.data.fill(0x35);
    const auto original=page.data;
    SweetSurfaceRef r{&s};
    Client c;
    self=&c;
    assert(c.update(1,1)==kIOReturnNotFound);
    c.refs.ref=&r;
    assert(c.call(nullptr)==kIOReturnBadArgument);
    uint64_t fields[4]={11,~0ull,0x0000ffffffffffffull,173};
    IOExternalMethodArguments a{fields,4};
    auto reject=[&](IOExternalMethodArguments request){
        assert(c.call(&request)!=kIOReturnSuccess);
        assert(page.data==original && s.users==1 && !held);
    };
    for(unsigned n:{0u,1u,2u,3u,5u}){
        auto b=a;b.scalarInputCount=n;reject(b);
    }
    auto b=a;b.scalarInput=nullptr;reject(b);
    b=a;b.scalarOutputCount=1;reject(b);
    b=a;b.asyncWakePort=&c;reject(b);
    b=a;b.asyncReferenceCount=1;reject(b);
    b=a;b.structureInputDescriptor=&c;reject(b);
    b=a;b.structureOutputDescriptor=&c;reject(b);
    b=a;b.structureVariableOutputData=&c;reject(b);
    b=a;b.structureInputSize=1;reject(b);
    b=a;b.structureOutputSize=1;reject(b);
    b=a;b.structureOutputDescriptorSize=1;reject(b);
    for(uint64_t id:{0ull,12ull,0x10000000bull}){fields[0]=id;reject(a);}
    fields[0]=11;
    fields[1]=1;reject(a);fields[1]=~0ull;
    fields[2]=1;reject(a);fields[2]=0x0000ffffffffffffull;
    self=&s;assert(c.call(&a)==kIOReturnNotPermitted);
    self=&c;
    c.fValuesClosed=true;reject(a);c.fValuesClosed=false;
    s.state=nullptr;reject(a);s.state=&page;
    page.bytes=0x82f;reject(a);page.bytes=4096;
    page.offset=-1;reject(a);page.offset=1;reject(a);page.offset=0;
    assert(!c.call(&a));
    assert(page.word(0x810)==173 && page.word(0x828)==0x0000ffffffffffffull);
    // QuartzCore sets a high flag, the background field and the detachment fields.
    assert(!c.update(1ull<<63,~0ull));
    assert(!c.update(0xffff,0xabcd1234));
    assert(!c.update(0xffff00000000ull,0x456700000000ull));
    assert(!c.update(0xffff0000u,0xbeef0000u));
    assert(page.word(0x828)==0x80004567beef1234ull);
    assert(!c.update(0xffffffffu,0xaaaa0000u));
    assert(!c.update(0,~0ull));
    assert(page.word(0x828)==0x80004567aaaa0000ull && page.word(0x810)==173);
    assert(!c.update(~0ull,0,0));
    assert(!page.word(0x828) && page.word(0x810)==173);
    for(unsigned i=0;i<4096;++i){
        if((i>=0x810&&i<0x818)||(i>=0x828&&i<0x830))continue;
        assert(page.data[i]==original[i]);
    }

    Client other;
    other.refs.ref=&r;
    std::vector<std::thread> jobs;
    for(unsigned k=0;k<8;++k)jobs.emplace_back([&,k]{
        auto &client=k%2?c:other;self=&client;
        for(unsigned i=0;i<12000;++i){
            uint64_t bits=(uint64_t((i+k)&255)<<(k*8));
            assert(!client.update(0xffull<<(k*8),bits));
        }
    });
    for(auto &j:jobs)j.join();
    for(unsigned k=0;k<8;++k)
        assert(((page.word(0x828)>>(k*8))&255)==((11999+k)&255));
    assert(page.word(0x810)==173 && s.users==1);

    // The admission references the old object across close and ID reuse.
    // Completing it must never resolve the integer ID a second time.
    SweetSurface reused;
    reused.storage.data.fill(0x93);
    const auto untouched=reused.storage.data;
    SweetSurfaceRef replacement{&reused};
    page.pause=true;
    std::thread late([&]{self=&c;assert(!c.update(0xffff,0x2233));});
    while(!page.entered)std::this_thread::yield();
    assert(s.users==2);
    IOLockLock(c.fLock);
    c.fValuesClosed=true;
    c.refs.ref=&replacement;
    IOLockUnlock(c.fLock);
    s.release(); // drop the last external hold
    page.pause=false;
    late.join();
    assert(!s.users && (page.word(0x828)&0xffff)==0x2233);
    assert(c.update(1,1)==kIOReturnNotFound);
    assert(reused.users==1 && reused.storage.data==untouched);
    puts("PASS 43 exact 24A446 masks, timestamp and seed isolation, 96000 concurrent updates, close and ID reuse");
}
"""


class SurfaceDetach(unittest.TestCase):
    def test_detach(self):
        text=(DISPLAY/'SweetSurface.cpp').read_text()
        self.assertIn('kSweetSurfaceSetDetachModeCode', text)
        self.assertRegex(text,r'kSweetSurfaceSetDetachModeCode\s*=\s*43,')
        self.assertIn('kIOMapAnywhere | kIOMapReadOnly',text)
        self.assertIn('put64(out, 0x10, ref->state->getAddress() + SWEET_SURFACE_TIMESTAMPS);',text)
        offset=re.search(r'^#define SWEET_SURFACE_TIMESTAMPS\s+0x[0-9a-fA-F]+',text,re.M).group(0)
        held=text[text.index('static SweetSurface *\nsweet_surface_held_locked('):
                  text.index('static SweetSurface *\nsweet_surface_held(IOLock')]
        body=text[text.index('static IOReturn\nsweet_surface_set_detach('):
                  text.index('// 24A446 IOSurfaceClientGetBulkAttachments')]
        dispatch=text[text.index('if (selector == kSweetSurfaceSetDetachModeCode)'):
                      text.index('if (selector >= 36 && selector <= 41)')]
        name='constexpr unsigned kSweetSurfaceSetDetachModeCode = 43;\n'
        before,after=MODEL.split('struct Client {')
        fixture=before+offset+'\n'+name+held+body+'struct Client {'+after.replace('@DISPATCH@',dispatch)+CASES
        compiler=os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++17 compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'detach.cpp'
            exe=src.with_suffix('.exe')
            src.write_text(fixture)
            subprocess.run([compiler,'-std=c++17','-pthread','-O2','-Wall','-Wextra','-Werror',
                            *shlex.split(os.getenv('CXXFLAGS','')),'-UNDEBUG',str(src),'-o',str(exe)],
                           cwd=tmp,check=True)
            subprocess.run([str(exe)],cwd=tmp,timeout=45,check=True)


if __name__=='__main__':
    unittest.main()
