"""Replay the pinned A750 PM4 builder with a software ring and no MMIO."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
FLAG = 'NX769J_GPU_CLOCK_AUDIT'

HOST = r'''
@PEER@
#include <cassert>
#include "Nx769jGpuClock.h"
using namespace nx769j_clock;
static constexpr unsigned control=0x500, select0=0x8d0;
#ifdef NX769J_GPU_CP_RATE
// The merged ring disables IFPC before every possible context reset.
static constexpr unsigned startAt=11, endAt=29, userAt=21, framed=48;
#else
static constexpr unsigned startAt=7, endAt=27, userAt=19, framed=46;
#endif
static constexpr uint32_t words[4]={5,6,7,8};
static void put(unsigned offset,uint64_t value) {
    fence[offset/4]=uint32_t(value);fence[offset/4+1]=uint32_t(value>>32);
}
static void paired() {
    reset();NativeAdrenoRing baseline;
    assert(!attach(baseline));baseline.setTimeline(true);
    uint32_t baseFence=0;
    assert(!baseline.submitFramed(words,4,&baseFence) && baseFence==1);
    const std::vector<uint32_t> original(ring,ring+peer.writes.back().second);
    reset();NativeAdrenoRing r;
    assert(!attach(r));r.setTimeline(true);
    peer.regs[control]=1;
    Meter m{};Report summary{};
    assert(!m.tick(100,6,summary));
    Probe p{};assert(m.reserve(p));
    uint32_t end=0;
    const auto writes=peer.writes.size();
    assert(!r.submitClock(words,4,&end,p) && end==1 && p.fence==1);
    assert(peer.writes.size()==writes+1 && peer.writes.back().first==0x807 && peer.writes.back().second==framed+16);
    auto op=[](uint32_t k) {return (k>>16)&0x7fu;};
    for (unsigned at: {startAt,endAt}) {
        const unsigned d=at==startAt?0:8;
        assert(op(ring[at])==0x3e && ring[at+1]==(0x300u|(2u<<18)|(1u<<30)));
        assert(ring[at+2]==0x108000+1536+16+d && !ring[at+3]);
        assert(op(ring[at+4])==0x3e && ring[at+5]==(0x980u|(2u<<18)|(1u<<30)));
        assert(ring[at+6]==0x108000+512+16+d && !ring[at+7]);
    }
    for(unsigned i=0;i<4;++i)assert(ring[userAt+i]==words[i]);
    assert(op(ring[endAt+8])==0x46 && ring[endAt+9]==0x18); // original CCU sequence follows both reads
    auto wire=std::vector<uint32_t>(ring,ring+framed+16);
    wire.erase(wire.begin()+endAt,wire.begin()+endAt+4);
    wire.erase(wire.begin()+startAt,wire.begin()+startAt+4);
    assert(wire==original);
    const uint64_t start=0x100000020ull, stop=start+19200;
    put(512+16,start);put(512+24,stop);
    put(1536+16,0xffffffffull);put(1536+24,0xffffffffull+578000);
    uint64_t a=0,b=0;
    assert(r.timeline(end,&a,&b)==31 && a==start && b==stop);
    assert(!r.clockDelta(p,2,a,b));
    assert(!r.clockDelta(p,1,a,a+100));
    assert(!r.clockDelta(p,1,b,a));
    assert(!r.clockDelta(p,1,a,a+960001));
    assert(r.clockDelta(p,1,a,b)==578000);
    peer.regs[select0]=2;assert(!r.clockDelta(p,1,a,b));peer.regs[select0]=0;
    peer.regs[control]=0;assert(!r.clockDelta(p,1,a,b));peer.regs[control]=1;
    p.oldStart=0xffffffffull;assert(!r.clockDelta(p,1,a,b));p.oldStart=0;
    p.oldXoEnd=b;assert(!r.clockDelta(p,1,a,b));p.oldXoEnd=0;
    put(1536+24,0xffffffffull+64*19200+1);assert(!r.clockDelta(p,1,a,b));
    put(1536+24,0xffffffffull);assert(!r.clockDelta(p,1,a,b));
    put(1536+24,0xffffffffull+578000);assert(r.clockDelta(p,1,a,b)==578000);
    m.record(p,19200,578000);
    Probe race{};assert(m.reserve(race));race.fence=2;
    m.invalidate();
    assert(!m.tick(100,6,summary));
    m.record(race,19200,834000); // vote changed and returned to the same index
    for(unsigned i=2;i<16;++i) {Probe t{};assert(m.reserve(t));m.record(t,0,0);}
    Probe extra{};assert(!m.reserve(extra));
    assert(m.tick(0,0,summary));
    assert(summary.gesture==100 && summary.attempts==16 && summary.armed==2);
    assert(summary.levels[1].count==1 && summary.levels[1].cycles==578000 && summary.levels[1].ticks==19200);
    assert(!m.reserve(extra));
}
static void skip() {
    for(unsigned i=0;i<9;++i) {
        reset();NativeAdrenoRing base;
        assert(!attach(base));base.setTimeline(i!=0);
        if(i==4)base.requestContextReset();
        if(i==5)base.useTable(0x400000);
        uint32_t old=0;
        assert(!base.submitFramed(words,4,&old));
        const std::vector<uint32_t> original(ring,ring+peer.writes.back().second);
        reset();NativeAdrenoRing r;
        assert(!attach(r));
        r.setTimeline(i!=0);
        peer.regs[control]=i==1?0:i==2?3:1;
        peer.regs[select0]=i==3?1:0;
        if(i==4)r.requestContextReset();
        if(i==5)r.useTable(0x400000);
        if(i==6)peer.fail_acquire=peer.acquire+1;
        if(i==7 || i==8)peer.fail_read=peer.read_calls+(i==7?2:3);
        uint32_t end=0;
        Probe p{};p.epoch=1;p.gesture=123;
        assert(!r.submitClock(words,4,&end,p) && end==1 && !p.fence);
        assert(!r.poisoned());
        assert(peer.writes.back().second==framed+(i?8:0)+(i==4||i==5?26:0)+(i==5?7:0));
        assert(std::vector<uint32_t>(ring,ring+peer.writes.back().second)==original);
    }
}
static void wrap() {
    reset();NativeAdrenoRing r;assert(!attach(r));r.setTimeline(true);
    peer.regs[control]=1;
    Probe p{};p.epoch=1;p.gesture=77;
    std::vector<uint32_t> big(8192-framed-12,7);
    const auto reads=peer.read_calls;
    uint32_t seq=0;
    // The existing packet fits exactly. Extra counter words do not.
    assert(!r.submitClock(big.data(),big.size(),&seq,p) && seq==1 && !p.fence);
    assert(peer.writes.back().second==8184 && peer.read_calls==reads+1);
    peer.regs[0x806]=8184;
    assert(!r.submitClock(words,4,&seq,p) && seq==2 && p.fence==2);
    const unsigned at=(8184+startAt)&8191;
    assert(peer.writes.back().second==framed+8 && (ring[at]>>16 & 127)==0x3e);
    assert(ring[(at+1)&8191]==(0x300u|(2u<<18)|(1u<<30)) && ring[(at+2)&8191]==0x108000+1536+32);
    Probe prior=p;
    for(unsigned i=3;i<=66;++i){
        peer.regs[0x806]=peer.writes.back().second;
        assert(!r.submitClock(words,4,&seq,p) && seq==i && p.fence==i);
    }
    put(1536+32,100);put(1536+40,834100);
    assert(!r.clockDelta(prior,2,1400,20600));
    assert(r.clockDelta(p,66,1400,20600)==834000);
}
int main(){
    paired();skip();wrap();
    std::puts("PASS paired CP cycles and XO stamps, untouched CCU sequence, invalid data and bounded votes");
}
'''


class Clock(unittest.TestCase):
    def test_board_evidence(self):
        vendor = ROOT/'3rds/NX769J-Android14-kernel-6.1.25-/vendor/qcom/opensource/graphics-kernel'
        linux = ROOT/'.cache/adreno-source/drivers/gpu/drm/msm'
        if not (vendor/'adreno_gen7_9_0_snapshot.h').exists() or not (linux/'adreno/a6xx_gpu.c').exists():
            self.skipTest('requires the local board and Linux Adreno references')
        import re
        kgsl = (vendor/'adreno_gen7_9_0_snapshot.h').read_text()
        gpu_regs = kgsl.split('gen7_9_0_gpu_registers[] = {',1)[1].split('};',1)[0]
        regs = [int(x,16) for x in re.findall(r'0x[0-9a-f]+',gpu_regs)]
        for value in (0x300,0x301,0x500,0x8d0,0x980,0x981):
            self.assertTrue(any(lo<=value<=hi for lo,hi in zip(regs[::2],regs[1::2])))
        self.assertIn('{ gen7_9_0_gpu_registers, NULL}', kgsl)
        generation = (vendor/'adreno-gpulist.h').read_text().split('adreno_gpu_core_gen7_9_1 = {',1)[1].split('};',1)[0]
        self.assertIn('&gen7_9_0_snapshot_block_list',generation)
        driver = (linux/'adreno/a6xx_gpu.c').read_text()
        pairs = re.findall(r'get_stats_counter\(ring, (REG_A7XX_RBBM_PERFCTR_CP\(0\)|REG_A6XX_CP_ALWAYS_ON_COUNTER),',
                           driver.split('static void a7xx_submit(',1)[1].split('\n}',1)[0])
        self.assertEqual(pairs,['REG_A7XX_RBBM_PERFCTR_CP(0)','REG_A6XX_CP_ALWAYS_ON_COUNTER']*2)

    def test_paired_read_only_stamps(self):
        self.check_stamps(False)

    def test_mainline_read_only_stamps(self):
        self.check_stamps(True)

    def check_stamps(self, mainline):
        if not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved 24A446 tree')
        tree = Path(os.environ['NX769J_GPU_TREE'])
        shared = (tree/'components.toml').resolve().parent
        repo, pm4 = shared/'drivers/Adreno740', shared/'kits/AdrenoPM4'
        pins = json.loads((ROOT/'scripts/data/nx769j-adreno-inputs.json').read_text())
        pin = (pins if mainline else pins['historical_r272'])['adreno740_revision']
        raw = subprocess.check_output(['git','-C',repo,'archive','--format=tar',pin])
        cc = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not cc:
            self.skipTest('host C++ compiler required')
        fake = SimpleNamespace(IOS_VERSION='27.0', TRIPLE='arm64e-apple-ios27.0', check_object=None)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, UNIXNU_DEVICE=str(ROOT),
                XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446'), patch.object(sys,'path',sys.path[:]), \
                patch.dict(sys.modules, kernel_target=fake):
            out = Path(tmp)
            b = runpy.run_path(str(ROOT/'scripts/build-nx769j-gpu.py'))
            with tarfile.open(fileobj=io.BytesIO(raw)) as files:
                files.extractall(out, filter='data')
            if mainline:
                with patch.dict(os.environ, NX769J_GPU_CP_RATE='1'):
                    applied = b['patch_adreno'](out, pins)
                    self.assertIn('0010-cp-rate.patch', [p['file'] for p in applied])
            else:
                b['patch_historical_adreno'](out,False,True,True,orderly=True,clock_audit=True)
            for f in ('IOKit/IOTypes.h','IOKit/IOLib.h','pexpert/pexpert.h'):
                path = out/f
                path.parent.mkdir(exist_ok=True)
                path.touch()
            (out/'pexpert/pexpert.h').write_text('inline int PE_parse_boot_argn(const char*,void*,int){return 0;}\n')
            peer = (out/'tests/test_ring.cpp').read_text().split('int main()')[0]
            (out/'clock.cpp').write_text(HOST.replace('@PEER@', peer))
            subprocess.run(['cc','-O2','-c',pm4/'AdrenoPM4.c','-I',pm4,'-o','pm4.o'],cwd=out,check=True)
            selected = ['-DNX769J_GPU_CP_RATE=1'] if mainline else []
            subprocess.run([cc,'-std=c++17','-O2','-UNDEBUG',*selected,'-I','.', '-I','tests','-I',pm4,'-I',ROOT/'package/gpu',
                            '-include','tests/XnuMemoryFixture.h', *shlex.split(os.getenv('CXXFLAGS','')),
                            '-ffunction-sections','-Wl,--gc-sections','clock.cpp','NativeAdrenoRing.cpp','pm4.o',
                            '-o','clock.exe'],cwd=out,check=True,timeout=60)
            subprocess.run([out/'clock.exe'],cwd=out,check=True,timeout=10)


if __name__ == '__main__':
    unittest.main()
