"""Test Magic9 UBWC flips and fallback in the actual resident scanout loop.

These host cases use fake registers, completed sidecars and an injectable
mapping probe. They make no inference about physical pixel decoding.
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_nx769j_display_resident as resident
else:
    import test_nx769j_display_resident as resident


CXX = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
SCENARIOS = (
    'SixThenLinear', 'WrongSlot', 'NoMap', 'PriorError', 'StalledFlush', 'PendingFault',
    'ThirdLease', 'Pause', 'FrontFault', 'ContextLost', 'ThirdDuringFault', 'RestoreGop',
    'BusyOnce', 'BusyTimeout', 'PairLost', 'RestoreFault',
)

COMPANION = r"""
#include "Nx769jTb710Dpu.h"
namespace nx_tb {
static bool online = true,available = true, tagged=true, invalid=false;
static unsigned takes=0,calls=0, off=0, decode=0,compressed=0;
bool mapped(){return online;}
bool live(unsigned slot){assert(slot < 3);return online && available;}
void disable(unsigned reason){assert(reason>=256);off=reason;}
bool take(unsigned slot,nx769j_tb710_dpu::Surface &s){
    assert(completedSlot==slot+1 && reservedSlot==slot+1 && askedSlot==slot+1 && !issuedSequence);
    ++takes;
    s={nx769j_tb710_dpu::iova(4+slot),81920,4608,128,11509760};
    if(invalid)s.iova=nx769j_tb710_dpu::iova(4+(slot+1)%3);
    return tagged && !off;
}
void flip(bool use,unsigned slot,uint32_t err,unsigned n){
    assert(slot<3 && n==++calls);
    compressed+=unsigned(use);decode|=err;
    assert(regs[(kVig0+0x14)/4]==(use ? nx769j_tb710_dpu::iova(4+slot)+81920 : kSlot0+slot*slotStep));
}
}
static uint64_t nxRetiredSequence=1,gcTimedSequence=1;
static uint32_t nxRetiredTicket=17;
"""

CASES = r"""
    direct.delta.enabled=true;
    regs[0]=0xa0000000;
    regs[0x160e8/4]=3; regs[0x160f4/4]=2; regs[0x160fc/4]=0x30000;
    for(unsigned p:{kVig0,kVig1}) {
        regs[p/4]=0x09b0022e;
        regs[(p+8)/4]=(p==kVig0)?0:558;
        regs[(p+0x30)/4]=0x237ff;
        regs[(p+0x34)/4]=0x3020001;
        regs[(p+0x38)/4]=0x80000000;
    }
    auto compressed=[&](int i) {
        reserve(i); reply(i);
        assert(present() && !swap.input && direct.pending==i);
        assert(direct.tbDpu.pendingSlot()==i+4 && direct.lease<0 && flush==3);
        assert(left==right && left==nx769j_tb710_dpu::iova(4+i)+81920 && pitch==4608);
        assert(!nx769j_resident_capture(gop));
    };
    if (test == WrongSlot || test == NoMap || test == PriorError) {
        if (test == WrongSlot)nx_tb::invalid=true;
        if (test == NoMap)nx_tb::online=false;
        if (test == PriorError)regs[(kVig1+0x138)/4]=1;
        post(0);edge();shown(0);
        assert(!direct.tbDpu.active() && !nx_tb::compressed && nx_tb::calls==1);
        assert(bool(nx_tb::off)==(test!=2));
        return 0;
    }
    compressed(0);
    if (test == BusyOnce || test == BusyTimeout) {
        nx_tb::available=false;
        edge();
        assert(!direct.confirmed && !nx_tb::calls && !nx_tb::off && direct.tbDpu.pinned(4));
        if (test == BusyOnce) {
            nx_tb::available=true;
            edge();shown(0);
            assert(nx_tb::compressed==1 && !nx_tb::off);
        } else {
            ticks+=51000000;
            nx769j_resident_flip_poll();
            assert(nx_tb::off==0x107 && direct.tbDpu.restoring() && direct.tbDpu.pinned(4));
            edge();shown(0);
            assert(nx_tb::calls==1 && !nx_tb::compressed && !direct.tbDpu.active());
        }
        return 0;
    }
    if (test == PairLost) {
        pipeMask=1;
        ticks+=51000000;
        edge();
        assert(nx_tb::off && direct.tbDpu.pinned(4) && left!=kSlot0 && !direct.confirmed);
        pipeMask=3;
        edge();
        assert(direct.tbDpu.pinned(4) && left==kSlot0 && direct.tbDpu.restoring());
        edge();
        assert(direct.confirmed==1 && !nx_tb::compressed && !direct.tbDpu.active());
        assert(direct.restoring);
        edge();
        assert(direct.front<0 && left==kSplash);
        return 0;
    }
    if (test == RestoreFault) {
        edge();shown(0);
        nx_tb::tagged=false;
        post(1);
        regs[(kVig1+0x12c)/4]=3;
        edge();shown(1);
        assert(nx_tb::calls==2 && nx_tb::compressed==1 && nx_tb::decode==8 && nx_tb::off);
        return 0;
    }
    if (test == StalledFlush) {
        ticks+=51000000;
        nx769j_resident_flip_poll();
        assert(direct.tbDpu.pinned(4) && nx_tb::off && !nx_tb::calls && flush==3);
        edge();
        assert(direct.tbDpu.restoring() && direct.tbDpu.pinned(4) && left==kSlot0 && flush==3);
        edge();shown(0);
        assert(!direct.tbDpu.active() && nx_tb::calls==1 && !nx_tb::compressed);
        return 0;
    }
    if (test == PendingFault) {
        regs[(kVig0+0x12c)/4]=0x2;
        edge();
        assert(direct.tbDpu.restoring() && direct.tbDpu.pinned(4) && !nx_tb::calls);
        edge();shown(0);
        assert(nx_tb::decode==4 && !nx_tb::compressed);
        return 0;
    }
    if (test == ThirdLease) {
        reserve(1); reply(1); assert(!present());
        assert(direct.pending==0 && direct.lease==1 && completedSlot==2 && nx_tb::takes==1);
        edge();
        assert(continuations==1 && direct.front==0 && nx_tb::compressed==1);
        assert(present() && direct.pending==1 && direct.tbDpu.pinned(4) && direct.tbDpu.pinned(5));
        edge();shown(1);
        assert(!direct.tbDpu.pinned(4) && direct.delta.change==1);
        return 0;
    }
    edge();shown(0);
    assert(direct.tbDpu.frontSlot()==4 && nx_tb::compressed==1);
    if (test == Pause) {
        panelHz=60;
        nx769j_resident_flip_poll();
        assert(direct.restoring && direct.tbDpu.pinned(4) && left==kSplash);
        edge();
        assert(!direct.restoring && direct.front==-1 && !direct.tbDpu.active() && direct.confirmed==1);
        assert(panel[0]==0x11 && nx769j_resident_capture(gop)==gop);
        return 0;
    }
    if (test == FrontFault || test == ContextLost) {
        if (test == FrontFault)regs[(kVig1+0x138)/4]=3;
        else nx_tb::online=false;
        nx769j_resident_flip_poll();
        assert(nx_tb::off && direct.tbRepair && left==kSlot0 && direct.tbDpu.pinned(4));
        edge();shown(0);
        assert(!direct.tbRepair && !direct.tbDpu.active() && direct.confirmed==1 && nx_tb::calls==1);
        post(1);edge();shown(1);
        assert(nx_tb::calls==2 && nx_tb::compressed==1);
        return 0;
    }
    if (test == ThirdDuringFault) {
        compressed(1);
        reserve(2);reply(2);
        regs[(kVig1+0x138)/4]=3;
        assert(!present());
        edge();
        assert(direct.tbDpu.pinned(4)&&direct.tbDpu.pinned(5)&&direct.lease==2);
        assert(direct.tbDpu.restoring()&&flush==3);
        edge();
        assert(direct.front==1&&!direct.tbDpu.active()&&continuations==1);
        assert(present() && direct.pending==2);
        edge();shown(2);
        assert(nx_tb::calls==3 && nx_tb::compressed==1);
        return 0;
    }
    if (test == RestoreGop) {
        compressed(1);
        edge();shown(1);
        assert(!direct.requireGop() && direct.restoring && direct.tbDpu.pinned(5));
        edge();
        assert(!direct.tbDpu.active() && direct.front==-1 && panel[0]==0x22);
        return 0;
    }
    for(int i=1;i<6;++i) {compressed(i%3); edge(); shown(i%3);}
    nx_tb::tagged=false;
    post(0);
    assert(direct.tbDpu.restoring() && direct.tbDpu.pinned(6) && nx_tb::compressed==6);
    edge();shown(0);
    assert(nx_tb::calls==7 && nx_tb::compressed==6 && !direct.tbDpu.active());
    post(1);edge();shown(1);
    assert(nx_tb::calls==8 && nx_tb::compressed==6 && direct.delta.change==1);
    return 0;
}
"""


def source():
    """Reuse the existing worker, FIFO, fake memory and completion callbacks."""
    text = (resident.DISPLAY/'Nx769jResidentPresenter.cpp').read_text()
    state = text[text.index('struct ResidentSwap'):text.index('// Exercise the same scanout')]
    state += text[text.index('static void samplePreview'):text.index('}\nextern "C" bool nx769j_resident_presenter_start')]
    present = text[text.index('extern "C" bool nx769j_resident_flip_pending'):]
    present = present.replace('__asm__ volatile("dsb sy" ::: "memory");', '')
    # Keep the ticket-based delta sampler inside the scanout, without
    # importing a kernel IOUserClient into the host test.
    marker = '#include "Nx769jResidentScanout.inc"'
    if state.count(marker) != 1:
        raise ValueError('Missing resident scanout include')
    state = state.replace(marker, '#define NX769J_GOP_CLIENT_CLOSE 1\n' + marker +
                          '\n#undef NX769J_GOP_CLIENT_CLOSE')
    setup = resident.DIRECT_CASES[:resident.DIRECT_CASES.index('    auto stage =')]
    select = '    const auto mode = Case(std::atoi(argv[1]));'
    if setup.count(select) != 1:
        raise ValueError('Missing resident fixture setup')
    setup = setup.replace(select, '    enum ScenarioName { ' + ', '.join(SCENARIOS) +
                          ' };\n    const int test = std::atoi(argv[1]);')
    return resident.STUBS + resident.DIRECT + COMPANION + state + present + setup + CASES


@unittest.skipUnless(CXX, 'requires a C++17 host compiler')
class Tb710Dpu(unittest.TestCase):
    def build(self, src, out):
        subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                        *shlex.split(os.environ.get('CXXFLAGS', '')), '-UNDEBUG',
                        '-DNX769J_RESIDENT_DIRECT=1', '-DNX769J_TB_UBWC=1',
                        '-I', resident.DISPLAY, src, '-o', out], check=True, timeout=60)

    def test_paired_vig(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'dpu.exe'
            self.build(resident.DISPLAY.parent/'tests/Nx769jTb710Dpu.cpp', exe)
            subprocess.run([exe], check=True, timeout=15)

    def test_resident_scanout(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            patch = resident.SCANOUT.read_text(encoding='utf-8')
            table = patch.split('+++ b/objc/NativeAdrenoMetalV2/NxNativeHalfCodes.h\n')[1]
            lines = table.split('\n--- ', 1)[0].splitlines()
            (work/'NxNativeHalfCodes.h').write_text(
                ''.join(line[1:]+'\n' for line in lines if line.startswith('+')), encoding='utf-8')
            src, exe = work/'present.cpp', work/'present.exe'
            src.write_text(source(), encoding='utf-8')
            self.build(src, exe)
            for index, name in enumerate(SCENARIOS):
                with self.subTest(scenario=name):
                    subprocess.check_output([exe, str(index)], timeout=15)


if __name__ == '__main__':
    unittest.main()
