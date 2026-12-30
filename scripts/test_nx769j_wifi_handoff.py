"""Exercise the board owner handoff with fake MMIO and no radio or PCIe access."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = os.getenv('CXX') or shutil.which('c++') or shutil.which('clang++')
PROFILE = '''
static constexpr uint32_t rid=0x100,sid=0x1401,its_device=0x1401;
static constexpr uint32_t memory_base=0x60300000,memory_bytes=0x3d00000;
static constexpr uint32_t dma_base=0xa0000000,dma_bytes=0x10000000,msi_bytes=0x1000;
'''
MOCK = r'''
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "WifiPlatformPort.h"
#include "Nx769jWifiProvider.h"
#include "battery/adsp/Drv2.h"
#include "battery/adsp/ProxyPower.h"
namespace nx769j_power { Drv2 appsDrv2{}; }

static const char *scenario;
#define IS(s) (!std::strcmp(scenario,s))
static bool alive=true,available=true,canClaim=true,held,releaseOK=true;
static unsigned maps,claims,releases,commands,installs;
static uint32_t db[nx_radio::CmdDbSize/4],regs[nx769j_power::AppsRsc::Size/4];
// R311 order and addresses. Nonzero data below is a host fixture only.
static const uint32_t addr[]={0x40a00,0x41e00,0x40b00,0x40200,0x40400,0x40600,0x40300,0x44000};
static const uint32_t values[]={1800,1,1200,1,1800,0,1316,1,916,0,1864,0,976,0,940,0};
static void fake_write(unsigned off,uint32_t value){
    assert(nx769j_power::appsDrv2.owned(nx769j_power::Drv2::Wcn));
    switch(off){
    case 0xd00:case 0xfc0:case 0xfc4:case 0xfcc:case 0xfd4:case 0xfd8:break;
    case 0xd08:assert(value==2);regs[0xd04/4]&=~2u;return;
    default:assert(false); // No CMD_DATA writes.
    }
    regs[off/4]=value;
    if(off!=0xfc4 || value!=0x1010000) return;
    unsigned i=commands%16;
    assert(commands<32 && regs[0xfd4/4]==0x108 && regs[0xfd8/4]==addr[i/2]+4*(i&1));
    regs[0xd04/4]=2;regs[0xfe0/4]=0x10100;
    regs[0xfe4/4]=IS("zero-read")?0:values[i];
    if(++commands==32 && IS("unstable-read")) regs[0xfe4/4]^=1;
    if(IS("lost-read")) alive=false;
}
enum { kIOMapAnywhere=1,kIOMapInhibitCache=2,kIOMapReadOnly=4 };
struct IOMemoryMap {
    uintptr_t pointer;
    unsigned bytes;
    uintptr_t getVirtualAddress(){return pointer;}
    unsigned getLength(){return bytes;}
    void release(){}
};
struct IODeviceMemory {
    IOMemoryMap range;
    static IODeviceMemory *withRange(unsigned base,unsigned bytes){
        static IODeviceMemory self{};
        bool cmd=base==nx_radio::CmdDbBase;
        assert(cmd || base==nx769j_power::AppsRsc::Base);
        assert(bytes==(cmd?sizeof(db):sizeof(regs)));
        self.range={uintptr_t(cmd?db:regs),bytes};
        ++maps;
        return &self;
    }
    IOMemoryMap *map(int flags){
        assert(flags==(range.pointer==uintptr_t(db)?7:3));
        return &range;
    }
    void release(){}
};
void *IOMallocData(unsigned n){return malloc(n);}
void IOFreeData(void *p,unsigned){free(p);}
void IODelay(unsigned){assert(false);}
static nx_wifi::platform::Providers installed{};
namespace nx_wifi::platform {
bool install(const Providers &p){
    ++installs;
    assert(p.coldCrm && p.polling && p.wcn.wlanQualified);
    if(IS("platform-rejected")) return false;
    installed=p;return true;
}
}
'''
CASES = r'''
int main(int argc,char **argv){
    assert(argc==2);
    scenario=argv[1];
    using namespace nx_wifi;
    platform::Providers p{};
    p.wcn.context=&alive;
    p.wcn.owned=[](void *v){assert(v==&alive);return alive;};
    p.wcn.ready=[](void *v,unsigned radio){assert(v==&alive);return available && radio==SHENG_WCN_WLAN;};
    p.context=&held;
    p.claim=[](void *v,unsigned m,unsigned s){
        assert(v==&held && m==5003 && s==5512 && !held);++claims;
        return held=canClaim;
    };
    p.owned=[](void *v){assert(v==&held);return held;};
    p.release=[](void *v){assert(v==&held && held);++releases;if(!releaseOK)return false;held=false;return true;};
    p.wcn.wlanQualified=p.coldCrm=p.polling=true;
    NX_RAIL_REPORT report{};
    report.Tag=NX_RAIL_TAG;report.Epoch=73;report.Count=22;report.Result=NxRailCaptured;
    db[1]=0x0c0330db;db[2]=4;db[3]=8u<<16;
    regs[0]=0x30200;regs[0xd28/4]=regs[0xfc8/4]=regs[0x1268/4]=1;
    for(unsigned i=0;i<8;++i){
        p.wcn.prior[i]={addr[i],values[2*i],values[2*i+1]};
        auto *e=db+36+i*6;
        memcpy(e,nx_radio::supplies[i].key,8);
        e[4]=addr[i];
    }
    for(unsigned i=0;i<22;++i){
        auto &s=report.Samples[i];
        s.Address=(i<16?addr[i/2]:0x45000+16*(i/2))+4*(i&1);
        s.State=NxRailObserved;s.ActivePresent=1;s.Active=i<16?values[i]:0;
    }
    const char *why=nullptr;
    if(IS("unbound")){
        assert(!provider::install(&report,&why) && !strcmp(why,"wcn-owner-missing"));
        assert(!maps && !claims && !commands && !installs);return 0;
    }
    if(IS("malformed")){
        assert(!provider::bindOwner(0,p));
        auto bad=p;bad.wcn.wlanQualified=false;assert(!provider::bindOwner(73,bad));
        bad=p;bad.wcn.owned=nullptr;assert(!provider::bindOwner(73,bad));
        bad=p;bad.release=nullptr;assert(!provider::bindOwner(73,bad));
        bad=p;bad.coldCrm=false;assert(!provider::bindOwner(73,bad));
        bad=p;bad.wcn.prior[1].enabled=0;assert(!provider::bindOwner(73,bad));
        bad=p;bad.wcn.prior[1].address=addr[0];assert(!provider::bindOwner(73,bad));
        bad=p;bad.wcn.prior[2]={addr[2],1776,1};assert(!provider::bindOwner(73,bad));
        bad=p;for(auto &v:bad.wcn.prior)v.millivolts=v.enabled=0;
        assert(!provider::bindOwner(73,bad) && !maps);return 0;
    }
    assert(provider::bindOwner(73,p) && !provider::bindOwner(73,p));
    p.wcn.prior[0]={}; // Publication must own its copy.
    if(IS("stale")) report.Epoch++;
    if(IS("busy")) nx769j_power::appsDrv2.owner=nx769j_power::Drv2::Touch;
    if(IS("revoked")) alive=false;
    if(IS("unready")) available=false;
    if(IS("mismatch")) report.Samples[4].Active=1776;
    if(IS("conflict")) report.Samples[0].CachedPresent=1;
    if(IS("zero-report")) for(auto &s:report.Samples)s.Active=0;
    if(IS("read") || IS("zero-read") || IS("unstable-read") || IS("lost-read") ||
       IS("wrong-vrm") || IS("wrong-slave") || IS("duplicate-key")){
        report={};report.Tag=NX_RAIL_TAG;report.Epoch=73;
        report.Result=NX_RAIL_PROVIDER_DENIED;report.Status=NX_RAIL_EFI_ACCESS_DENIED;
    }
    if(IS("wrong-vrm")) db[40]+=4;
    if(IS("wrong-slave")) db[2]=5;
    if(IS("duplicate-key")) memcpy(db+42,db+36,8);
    bool ok=provider::install(&report,&why);
    assert(ok==(IS("report") || IS("read")));
    assert(why && !claims && !held && !releases);
    if(IS("stale") || IS("busy") || IS("revoked") || IS("unready")) assert(!maps);
    unsigned want=IS("read") || IS("zero-read") || IS("unstable-read")?32:IS("lost-read")?1:0;
    assert(commands==want);
    if(IS("lost-read")) assert(nx769j_power::appsDrv2.owned(nx769j_power::Drv2::Wcn));
    if(!ok){assert(installs==unsigned(IS("platform-rejected")));return 0;}
    assert(installs==1 && !provider::install(&report,&why));
    const auto &w=installed.wcn;
    void *ctx=installed.context;
    assert(w.owned(w.context) && w.ready(w.context,SHENG_WCN_WLAN));
    assert(!w.ready(w.context,SHENG_WCN_BLUETOOTH) && !installed.owned(ctx));
    assert(!installed.claim(ctx,5002,5512) && !claims);
    canClaim=false;assert(!installed.claim(ctx,5003,5512) && claims==1);
    canClaim=true;assert(installed.claim(ctx,5003,5512) && held && installed.owned(ctx));
    assert(!installed.claim(ctx,5003,5512) && claims==2);
    nx769j_power::appsDrv2.owner=nx769j_power::Drv2::Touch;
    assert(w.owned(w.context) && !w.ready(w.context,SHENG_WCN_WLAN));
    nx769j_power::appsDrv2.owner=nx769j_power::Drv2::Free;
    releaseOK=false;assert(!installed.release(ctx) && held && releases==1);
    releaseOK=true;assert(installed.release(ctx) && !held && releases==2);
    assert(installed.release(ctx) && releases==2);
    assert(installed.claim(ctx,5003,5512));
    if(IS("read")) ++report.Epoch;
    else alive=false;
    assert(!w.owned(w.context) && !installed.owned(ctx));
    assert(!installed.release(ctx) && releases==2 && held);
    return 0;
}
'''


class HandoffTest(unittest.TestCase):
    @unittest.skipUnless(CC, 'C++17 compiler required')
    def test_live_handoff(self):
        body = (ROOT/'package/Nx769jWifiProvider.cpp').read_text(encoding='utf-8')
        body, includes = re.subn(r'^#include <IOKit/[^>]+>$', '', body, flags=re.MULTILINE)
        body, barriers = re.subn(r'__asm__ volatile\("(?:dmb oshld|dsb sy)" ::: "memory"\);',
                                 '__atomic_thread_fence(__ATOMIC_SEQ_CST);', body)
        self.assertEqual((includes, barriers, body.count('regs[offset / 4] = value;')), (2, 4, 1))
        body = body.replace('regs[offset / 4] = value;', 'fake_write(offset, value);')
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            (work/'Nx769jWifiProfile.inc').write_text(PROFILE)
            exe = work/'handoff.exe'
            subprocess.run([CC, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            *shlex.split(os.getenv('CXXFLAGS','')), '-UNDEBUG', '-I', str(work),
                            '-I', str(ROOT/'package'), '-I', str(ROOT/'drivers/Ath12kWifi/include'),
                            '-x', 'c++', '-', '-o', str(exe)],
                           input='\n'.join((MOCK, body, CASES)), text=True, check=True)
            for case in ('unbound', 'malformed', 'stale', 'busy', 'revoked', 'unready',
                         'mismatch', 'conflict', 'zero-report', 'wrong-vrm', 'wrong-slave',
                         'duplicate-key', 'zero-read', 'unstable-read', 'lost-read',
                         'platform-rejected', 'report', 'read'):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=10, stdout=subprocess.PIPE)


if __name__ == '__main__':
    unittest.main()
