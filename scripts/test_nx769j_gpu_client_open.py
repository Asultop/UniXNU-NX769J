"""Exercise open, mount and close on a temporary copy of the pinned Adreno740 driver."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'scripts'
PREP = runpy.run_path(str(HERE/'test_nx769j_gpu_prepared_runs.py'))
CC = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')


HOST = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>

using UInt32=uint32_t;
using IOReturn=uint32_t;
using task_t=int;
using io_filter_policy_t=unsigned;
struct OSDictionary {};
constexpr IOReturn kIOReturnSuccess=0, kIOReturnUnsupported=0xe00002c7, kIOReturnBusy=0xe00002d5,
    kIOReturnNotReady=0xe00002d8, kIOReturnNoMemory=0xe00002bd, kIOReturnNoResources=0xe00002be;
constexpr int kernel_task=1, user=2, kOSBooleanTrue=1, NativeAdrenoAbiVersion=1;
constexpr uint64_t GpuClientVaStart=0x10000, NativeAdrenoQueueRange=1ull<<32;
static const char *who="backboardd";
static void proc_selfname(char *out,int n) {snprintf(out,n,"%s",who);}
static size_t copyName(char *out,const char *src,size_t n) {return snprintf(out,n,"%s",src);}
#define strlcpy copyName
@DIAG@

enum Fault { None, Alloc, Init, Attach, Start, Closed, CloseDuringMount, CoreAlloc, Vm, Open, Scope };
static Fault fail;
static unsigned allocated,live,cores,spaces,stops,detaches,checks,resolves,releases,macf,resolver;
static bool locked;
static void IOLockLock(int) {assert(!locked);locked=true;}
static void IOLockUnlock(int) {assert(locked);locked=false;}
static bool nx769j_gpu_admission_closed() {return fail==Closed || (fail==CloseDuringMount && locked);}

struct NativeAdrenoVm {} vm;
struct NativeAdrenoProcessVm {
    NativeAdrenoVm *vm() {return &::vm;}
};
struct Context {
    IOReturn createVm(NativeAdrenoProcessVm **out) {
        assert(locked);
        if(fail==Vm)return kIOReturnNoResources;
        ++spaces;*out=new NativeAdrenoProcessVm;return 0;
    }
    IOReturn destroyVm(NativeAdrenoProcessVm *space) {
        assert(locked && spaces);--spaces;delete space;return 0;
    }
    IOReturn forgetVm(NativeAdrenoVm *,int *,int) {return 0;}
} context;
struct NativeAdrenoUserClient {
    static void *operator new(size_t n) noexcept {return fail==CoreAlloc?nullptr:malloc(n);}
    static void operator delete(void *p) {free(p);}
    NativeAdrenoUserClient() {++cores;}
    ~NativeAdrenoUserClient() {assert(!locked && cores);--cores;}
    IOReturn open(int,NativeAdrenoVm *,Context *,int,int,int) {return fail==Open?kIOReturnBusy:0;}
    IOReturn setScope(uint64_t,uint64_t,uint64_t) {return fail==Scope?kIOReturnNoResources:0;}
    void attachTimer(int) {}
    void attachDeviceInfo(int) {}
    void attachStatus(int *) {}
    void setStatsSlot(unsigned) {}
    uint64_t windowPeak() {return 0;}
    IOReturn releaseAll(int *,int) {assert(locked);return 0;}
};
struct {
    bool published=true, kernel_client=false, rows[4]{};
    uint32_t next_client=1, opened=0, closed=0, input_bits=40, output_bits=40;
    int lock=1, ring=0, timer=0, info=0, status=0, clock=0;
    NativeAdrenoVm *vm=&::vm;
    Context *context=&::context,*submit=&::context;
} g;

struct IOService {unsigned children=0;} service;
struct AGXDeviceUserClient;
using IOUserClient=AGXDeviceUserClient;
struct AGXDeviceUserClient {
    @CLIENT_FIELDS@
    unsigned refs=1;
    IOService *provider=nullptr;
    bool started=false,grant=false;
    static void *operator new(size_t n) noexcept {++allocated;return fail==Alloc?nullptr:malloc(n);}
    static void operator delete(void *p) {std::free(p);}
    AGXDeviceUserClient() {++live;}
    ~AGXDeviceUserClient() {
        assert(!live_ && !provider && !started && !space_ && !locked && live);
        delete core_;--live;
    }
    void retain() {++refs;}
    void release() {assert(refs);if(!--refs)delete this;}
    bool initWithTask(task_t,void *,UInt32,OSDictionary *) {return fail!=Init;}
    bool attach(IOService *p) {
        assert(!provider && !locked);
        if(fail==Attach)return false;
        provider=p;++p->children;retain();return true;
    }
    bool start(IOService *p) {assert(p==provider && !started);return started=fail!=Start;}
    void stop(IOService *p) {assert(p==provider && started && !locked);started=false;++stops;}
    void detach(IOService *p) {
        assert(!locked && p==provider && p->children && !started && refs>=2);
        --p->children;provider=nullptr;++detaches;release();
    }
    void setProperty(const char *,int) {grant=true;}
    void setHandoffOnly() {handoffOnly_=true;}
    void dropViews(int) {}
    void terminate() {stop(provider);detach(provider);}
    bool mount(bool);
    IOReturn clientClose();
};
static IOUserClient *gMailboxOwner;
struct IOBufferMemoryDescriptor {
    uint32_t words[1024];
    static IOBufferMemoryDescriptor *inTaskWithOptions(int,int,int,int) {
        static IOBufferMemoryDescriptor page;
        return &page;
    }
    void *getBytesNoCopy() {return words;}
};
static IOBufferMemoryDescriptor *gMailbox;
static volatile uint32_t *gMailboxWords;
static bool gPollerStarted;
constexpr int kIODirectionInOut=0, KERN_SUCCESS=0, nativeAdrenoMailboxPoller=1;
using thread_t=void *;
static int kernel_thread_start(int,void *,thread_t *) {return 0;}
static void thread_deallocate(thread_t) {}
static int kauth_cred_get() {return 0;}
static unsigned mac_iokit_check_open(int,IOUserClient *c,unsigned) {
    assert(c->started);++checks;return macf;
}
static IOReturn resolve(task_t,IOUserClient *c,UInt32,unsigned *out) {
    assert(c->started);++resolves;*out=9;return resolver;
}
static void releasePolicy(unsigned value) {assert(value==9);++releases;}
static struct Callbacks {
    decltype(&resolve) io_filter_resolver=resolve;
    decltype(&releasePolicy) io_filter_release=releasePolicy;
} callbacks,*gIOUCFilterCallbacks=&callbacks;

@METHODS@

constexpr UInt32 plugin=0x4147, handoff=0x4148, skipped=0xfeedfeed;
static auto &diag=native_adreno_metal_diag;
static IOUserClient *request(UInt32 type,IOReturn expected,task_t task=user,unsigned cap=0,
                             IOService *provider=&service) {
    IOUserClient *handler=reinterpret_cast<IOUserClient *>(uintptr_t(1));
    assert(native_adreno_new_user_client(provider,task,nullptr,type,nullptr,&handler,cap)==expected);
    assert(!locked && (expected?handler==nullptr:handler && handler->started));
    return handler;
}
static void idle() {
    assert(!locked && !service.children && !live && !cores && !spaces && !gMailboxOwner);
    assert(!g.kernel_client && g.opened==g.closed);
    for(bool active:g.rows)assert(!active);
}
static void closeClient(IOUserClient *c) {
    assert(!c->clientClose());c->release();idle();
}
static void last(UInt32 type,unsigned attached,unsigned policy,unsigned result) {
    const auto &r=native_adreno_open_log[(native_adreno_open_log_count-1)&7];
    assert(!strcmp(r.name,who) && r.type==type && r.foreign==(type!=plugin));
    assert(r.attach==attached && r.macf==policy && r.res==result);
    assert(diag.chk_type==type && diag.chk_macf==policy && diag.chk_res==result && diag.attach_status==attached);
}
static void markers() {
    assert(native_adreno_new_user_client(&service,user,nullptr,plugin,nullptr,nullptr,0)==kIOReturnNotReady);
    g.published=false;request(1,kIOReturnNotReady);g.published=true;
    fail=Closed;request(0x41470001,kIOReturnNotReady);fail=None;
    for(UInt32 type:{0x41470001u,0x41477fffu,0x41477041u,0x41477ffeu,0x41477042u,
                     0x4147c000u,0x41478000u|('C'<<7)|'D'})request(type,kIOReturnUnsupported);
    assert(diag.marks_total==1 && diag.marks[0]==1 && !strcmp(diag.starter[0],who));
    assert(!strcmp(diag.report2,"A") && !strcmp(diag.report,"B"));
    assert(native_adreno_metal_rows_seq==1 && !strcmp(native_adreno_metal_rows[0],"CD"));
    who="SpringBoard";
    request(0x41477fff,kIOReturnUnsupported);request(0x41477045,kIOReturnUnsupported);
    assert(!strcmp(native_adreno_client_text[0].text,"E") && !strcmp(diag.report2,"A"));
    assert(!allocated && !checks && !resolves && !native_adreno_open_log_count && !diag.foreign_opens);
    idle();
}
static void unknown() {
    constexpr UInt32 types[]={1,0x10001,0,0x41470000,0x41480001,0xffffffff,0x4146,0x4149};
    fail=Alloc;
    for(unsigned i=0;i<1024;++i) {
        const UInt32 type=types[i&7];
        request(type,kIOReturnUnsupported);
        last(type,0,skipped,skipped);
        assert(diag.foreign_type==type && diag.foreign_opens==i+1 && native_adreno_open_log_count==i+1);
    }
    for(unsigned i=0;i<8;++i)assert(native_adreno_open_log[i].type==types[i]);
    assert(!allocated && !stops && !detaches && !checks && !resolves && !diag.bad && !diag.opens);
    assert(!diag.grants && !diag.marks_total && !strcmp(diag.opener[0],who));idle();
}
static void faults() {
    for(UInt32 type:{plugin,handoff}) {
        fail=Alloc;request(type,kIOReturnNoMemory);
        fail=Init;request(type,kIOReturnNoResources);idle();
        fail=None;request(type,kIOReturnUnsupported,user,0,nullptr);last(type,0,skipped,skipped);idle();
        fail=Attach;request(type,kIOReturnUnsupported);last(type,2,skipped,skipped);idle();
        fail=Start;request(type,kIOReturnUnsupported);last(type,3,skipped,skipped);idle();
    }
    assert(diag.bad==8 && detaches==2 && !stops && !checks && !resolves && native_adreno_open_log_count==6);
    for(Fault f:{CloseDuringMount,CoreAlloc,Vm,Open,Scope}) {
        fail=f;
        request(plugin,kIOReturnBusy);last(plugin,1,0,0);idle();
        assert(!gMailbox && !g.opened && g.next_client==1);
    }
    assert(stops==5 && detaches==7 && diag.busy==5 && !diag.opens && !diag.foreign_opens);
    assert(native_adreno_mount_fail[3]==3 && native_adreno_mount_fail[0]==3);
    assert(native_adreno_client_log[0].refused==5 && native_adreno_client_log[0].last_refusal==kIOReturnBusy);
    assert(native_adreno_open_log_count==11 && checks==5 && resolves==5 && releases==5);
}
static void success() {
    auto *c=request(plugin,0);last(plugin,1,0,0);
    assert(!c->grant && c->live_ && !c->handoffOnly_ && c->refs==3 && gMailboxOwner==c);
    assert(gMailboxWords[0]==NativeAdrenoMailboxMagic && gPollerStarted);
    request(plugin,kIOReturnBusy,user,1);
    assert(live==1 && service.children==1 && spaces==1 && cores==1 && stops==1 && detaches==1);
    assert(gMailboxOwner==c && c->refs==3 && g.next_client==2 && diag.busy==1 && diag.opens==1);
    assert(native_adreno_client_log[0].opens==1 && native_adreno_client_log[0].refused==1);
    fail=Scope;request(plugin,kIOReturnBusy);fail=None;
    assert(gMailboxOwner==c && c->refs==3 && g.next_client==2 && spaces==1 && cores==1);
    closeClient(c);
    macf=1;resolver=kIOReturnUnsupported;
    c=request(handoff,0);last(handoff,1,macf,resolver);
    assert(c->handoffOnly_ && !c->live_ && !c->grant && c->refs==2 && !gMailboxOwner && !cores);
    closeClient(c);
    who="SpringBoard";
    c=request(plugin,0);last(plugin,1,macf,resolver);
    assert(c->grant && !gMailboxOwner && g.rows[1] && c->refs==2);closeClient(c);
    c=request(plugin,0,kernel_task);
    assert(!c->grant && c->kernel_ && !spaces && g.kernel_client);closeClient(c);
    assert(diag.opens==3 && diag.closes==3 && diag.busy==2 && diag.grants==1);
    assert(!diag.foreign_opens && native_adreno_open_log_count==6 && checks==6 && resolves==6 && releases==3);
    assert(stops==6 && detaches==6);
}
int main(int argc,char **argv) {
    assert(argc==2 && NativeAdrenoPluginOpenType==plugin && NativeAdrenoHandoffOpenType==handoff);
    if(!strcmp(argv[1],"unknown"))unknown();
    else if(!strcmp(argv[1],"markers"))markers();
    else if(!strcmp(argv[1],"faults"))faults();
    else if(!strcmp(argv[1],"success"))success();
    else return 1;
}
'''


def fixture(source):
    def section(start, end):
        lo = source.index(start)
        return source[lo:source.index(end, lo)]

    diag = (section('extern "C" {char native_adreno_metal_rows', 'extern "C" {\n') +
            section('struct NativeAdrenoMetalDiag {', '/* BO CPU views') +
            section('enum : UInt32 {NativeAdrenoPluginOpenType', 'extern "C" IOReturn native_gop_handoff_call') +
            section('enum : UInt32 {NativeAdrenoMailboxType', 'namespace {') +
            section('struct NativeAdrenoOpenRecord {', '/* Processes that read MetalPluginName'))
    fields = section('bool live_=false;', '/* One user-view')
    methods = (section('static uint64_t clientWindowBytes', '/* The board') +
               section('void shiftName(char names', 'struct Published') +
               section('static NativeAdrenoClientRecord *clientRecord', '/* Removes the cached view') +
               section('IOReturn AGXDeviceUserClient::clientClose()', 'void AGXDeviceUserClient::free()') +
               section('extern "C" IOReturn native_adreno_new_user_client(IOService *provider',
                       'extern "C" void native_adreno_note_property_read'))
    return HOST.replace('@DIAG@', diag).replace('@CLIENT_FIELDS@', fields).replace('@METHODS@', methods)


class PatchSelection(unittest.TestCase):
    def test_only_resident_24a446(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            apply = PREP['builder'](work)['patch_historical_adreno']
            for ios, build, resident, expected in (
                    ('27.0', '24A446', '1', True), ('27.0', '24A446', '0', False),
                    ('27.0', 'other', '1', False), ('16.5', '24A446', '1', False)):
                with self.subTest(ios=ios, build=build, resident=resident), \
                        patch.dict(os.environ, UNIXNU_IPSW_BUILD=build, XNU_RESIDENT_IO=resident), \
                        patch.dict(apply.__globals__, IOS_VERSION=ios), patch.object(subprocess, 'run') as run:
                    apply(work, False)
                    paths = [Path(c.args[0][-1]).name for c in run.call_args_list]
                    self.assertEqual(sum(p.endswith('-ios27-client-open.patch') for p in paths), int(expected))


@unittest.skipUnless(CC, 'requires a C++17 compiler')
class ClientOpen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = Path(os.environ.get('NX769J_GPU_TREE', ROOT.parent/'UniXNU'))
        repo = (tree/'components.toml').resolve().parent/'drivers/Adreno740'
        if not repo.is_dir() and not os.environ.get('NX769J_GPU_TREE'):
            raise unittest.SkipTest('set NX769J_GPU_TREE to the resolved driver tree')
        pin = json.loads((HERE/'data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        snapshot = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        src = work/'adreno'
        with tarfile.open(fileobj=io.BytesIO(snapshot)) as files:
            files.extractall(src, filter='data')
        with patch.dict(os.environ, PREP['TARGET']):
            PREP['builder'](work)['patch_historical_adreno'](src, False, True, True, True, True)
        (src/'client.cpp').write_text(fixture((src/'NativeAdrenoPublish.cpp').read_text()))
        cls.exe = src/'client'
        subprocess.run([CC, '-std=c++17', '-O2', *shlex.split(os.getenv('CXXFLAGS', '')),
                        '-UNDEBUG', 'client.cpp', '-o', str(cls.exe)], cwd=src, check=True, timeout=60)

    def test_reject_before_allocation_and_wrap_log(self):
        subprocess.run([self.exe, 'unknown'], check=True, timeout=10)

    def test_progress_text_rows_and_admission(self):
        subprocess.run([self.exe, 'markers'], check=True, timeout=10)

    def test_pre_mount_and_mount_failures(self):
        subprocess.run([self.exe, 'faults'], check=True, timeout=10)

    def test_plugin_handoff_kernel_and_cap(self):
        subprocess.run([self.exe, 'success'], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
