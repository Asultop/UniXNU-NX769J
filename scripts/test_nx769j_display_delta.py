"""Check the optional DIRECT RGB delta and the existing closed motion reader."""
from collections import Counter
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_motion as motion
import nx769j_display_direct_audit as audit
from test_nx769j_display_jobs import DATA, LINE, capture, jobs
from test_nx769j_display_resident import DIRECT


DISPLAY = Path(__file__).resolve().parents[1] / 'package/display'
PREAMBLE = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
#include "Nx769jCopyTrace.h"
#define NX769J_GOP_CLIENT_CLOSE 1
constexpr unsigned frameBytes = 4464*2480;
static uint64_t ticks = 100000000, nxRetiredSequence, issuedSequence, gcTimedSequence;
static unsigned completedSlot, reservedSlot, askedSlot, slotBusy, directOff, nxRetiredTicket;
static unsigned offers, previewCopies, presentCompletions = 3, reads[3];
static uint64_t deferredStore;
static uint32_t deferredCopy;
static const uint32_t *deferredPage;
static struct { int gate; bool input, retiredClose; uint64_t replied; } swap;
static void IOLockLock(int) { assert(false); }
static void IOLockUnlock(int) { assert(false); }
static bool nx769j_preview_mini(const uint32_t *, uint32_t, uint64_t) { return true; }
static void samplePreview(uintptr_t) {}
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ptr) { *ptr=t; }
static unsigned native_legacy_refresh_hz() { return 120; }
static uint64_t mach_absolute_time() { return ticks; }
static int nx769j_gc_release_slot() {
    const int done = completedSlot == reservedSlot ? int(completedSlot)-1 : -1;
    completedSlot = reservedSlot = askedSlot = 0;
    issuedSequence = 0;
    return done;
}
"""

CASES = r"""
#include "Nx769jResidentScanout.inc"
using Result = ResidentScanout::Result;
static void edge() {
    const auto a = reads[0], b = reads[1], c = reads[2];
    const int slot = direct.pending;
    assert(slot >= 0);
    regs[kFlush/4]=0;
    ++regs[kMdpFrame/4];
    ticks += 8000000;
    direct.poll();
    assert(direct.front == slot && direct.pending < 0);
    // The original preview and SCAN request the front pointer. A restore also repaints GOP.
    const unsigned expected = 2u + unsigned(direct.restoring && direct.repainted);
    assert(reads[0]-a == (slot==0 ? expected : 0u));
    assert(reads[1]-b == (slot==1 ? expected : 0u));
    assert(reads[2]-c == (slot==2 ? expected : 0u));
}
static void offer() {
    assert(direct.prepare(direct.gop));
    const int slot = direct.lease;
    assert(slot >= 0 && slot != direct.front && slot != direct.pending);
    issuedSequence = 0;
    nxRetiredSequence = gcTimedSequence = nxRetiredTicket = ++offers;
    completedSlot = unsigned(slot+1);
    swap.replied = ticks - 10000;
}
static void post(bool tracked=true, bool proof=true) {
    const int slot = direct.lease, before = direct.delta.baseline;
    const auto calls = reads[slot];
    nx769j_resident::CopyTrace trace{swap.replied-30000,swap.replied-20000};
    assert(direct.submit(true,tracked ? &trace : nullptr,swap.replied-40000)==Result::Posted);
    assert(direct.pending == slot && before == direct.delta.baseline);
    assert(reads[slot]-calls == 1u + unsigned(proof && direct.delta.enabled));
    // A poll before hardware advances cannot publish or consume evidence.
    direct.poll();
    assert(direct.pending == slot && before == direct.delta.baseline);
    assert(direct.delta.staged == (proof && direct.delta.enabled ? slot : -1));
}
int main() {
    static uint32_t gop[frameBytes/4];
    direct.gop = uintptr_t(gop);
    direct.requested = true;
    regs[kAutoRefresh/4] = 0x80000001u;
    regs[kMdpFrame/4] = 40;
    regs[(kVig0+0x14)/4] = regs[(kVig1+0x14)/4] = kSplash;
    regs[(kVig0+0x24)/4] = regs[(kVig1+0x24)/4] = kStride;
    offer(); post(); edge();
    direct.delta.enabled = true;
    for (auto &p : pages) p.assign(frameBytes/4,0x77112233u);
    offer(); post(); edge(); // unknown
    offer(); pages[direct.lease][352*1116+80] ^= 0xff000000u;
    pages[direct.lease][352*1116+81] ^= 0x00ffffffu;
    post(); edge(); // only alpha and a non-sample changed
    offer(); pages[direct.lease][1840*1116+1040] ^= 1;
    post();
    offer(); // completed third page cannot displace the pending sample
    const auto old = reads[direct.lease];
    assert(direct.submit(true,nullptr,swap.replied-40000)==Result::Wait);
    assert(reads[direct.lease] == old && direct.delta.staged == direct.pending);
    edge(); // RGB change
    post(); edge(); // RGB change back
    offer(); post(false); edge(); // untraced latch still updates the baseline
    offer(); pages[direct.lease][1840*1116+1040] ^= 1; post(); edge(); // no change
    for (unsigned fault=0; fault<7; ++fault) {
        offer();
        if (fault==0) nxRetiredSequence=0;
        if (fault==1) ++gcTimedSequence;
        if (fault==2) nxRetiredTicket=0;
        if (fault==3) issuedSequence=1;
        if (fault==4) slotBusy=1;
        if (fault==5) askedSlot=0;
        if (fault==6) swap.retiredClose=true;
        post(true,false); edge();
        slotBusy=0; swap.retiredClose=false;
        assert(direct.delta.baseline < 0);
        offer(); post(); edge(); // fresh baseline is unknown
    }
    offer();
    auto &pitch = regs[(kVig1+0x24)/4];
    pitch = 0;
    const auto saved = reads[direct.lease];
    assert(direct.submit(true,nullptr,swap.replied-40000)==Result::Wait);
    assert(reads[direct.lease] == saved+1 && direct.delta.staged < 0);
    pitch = kStride;
    post(); direct.pauseMode(); edge();
    assert(direct.delta.baseline < 0 && direct.restoring);
    ResidentScanout::SampleDelta sample{};
    sample.stage(-1,0,gop); assert(sample.confirm(0)==2);
    sample.stage(0,1,gop); assert(sample.confirm(2)==2);
    assert(sample.baseline<0 && sample.staged<0);
}
"""


class DisplayDelta(unittest.TestCase):
    def test_direct(self):
        compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
        self.assertTrue(compiler, 'A C++17 compiler is required')
        stub = DIRECT.replace('return ptr;', 'if(pa >= slotBase) ++reads[(pa-slotBase)/slotStep]; return ptr;')
        self.assertNotEqual(stub, DIRECT)
        with TemporaryDirectory() as tmp:
            src = Path(tmp)/'delta.cpp'
            src.write_text(PREAMBLE + stub + CASES)
            exe = src.with_suffix('.exe')
            subprocess.run([compiler,'-std=c++17','-Wall','-Wextra','-Werror','-O2','-UNDEBUG',
                            '-I',str(DISPLAY),str(src),'-o',str(exe)],check=True)
            data = subprocess.check_output([str(exe)],timeout=20)
        details = list(motion.fps.DETAIL.finditer(data))
        self.assertEqual(len(details),data.count(b'NX769J TL d '))
        self.assertEqual([m[0].partition(b' change=')[2] for m in details],
                         [b'',b'2',b'0',b'1',b'1',b'0'] + [b'2']*15)
        self.assertTrue(all(len(m.groups())==5 for m in details))

    def test_reader(self):
        data = DATA.replace(b'cp=8888',b'cp=56000') + LINE.replace(b'cp=888',b'cp=48000')
        def flags(a,b):
            return data.replace(b'posted=3500\n',b'posted=3500 change='+a+b'\n').replace(
                b'posted=27900\n',b'posted=27900 change='+b+b'\n')
        def test(source):
            with TemporaryDirectory() as tmp:
                run = Path(tmp)
                capture(run,source)
                (run/'logs/jobs.json').write_text(json.dumps(jobs.report(run)))
                return motion.report(run)
        self.assertNotIn('sampled_rgb',test(data))
        for a,b in ((b'0',b'1'),(b'1',b'1'),(b'2',b'1'),(b'0',b'0')):
            source = flags(a,b)
            diag = Counter()
            self.assertEqual(sum(k=='detail' for k,*_ in audit.records(source,diag)),2)
            self.assertFalse(diag['malformed_TL d'])
            sample = test(source)['sampled_rgb']
            self.assertEqual(sample['contact']['observations'],2)
            self.assertEqual(sample['contact']['changed'],int(a==b'1')+int(b==b'1'))
            self.assertEqual(sample['first_enqueue']['p50_us'],
                             9900 if a==b'1' else 34900 if (a,b)==(b'0',b'1') else None)
            self.assertEqual(sample['moving']['sampled_changes_per_s'],40 if b==b'1' else 0)
            self.assertEqual(sample['between_detections']['three_plus'],int(a==b==b'1'))
            if a==b'2':
                self.assertIsNone(sample['contact']['sampled_changes_per_s'])
                self.assertEqual(sample['first_new_begin']['incomplete'],1)

    def test_invalid_flag_and_echo(self):
        line = b'NX769J TL d n=3 enter=20 fenced=30 ready=40 posted=49'
        zero = line+b' change=0\n'
        self.assertEqual(motion.change_flags(zero+zero),{3:0})
        for row in (line+b' change=1\n',line+b'\n',line.replace(b'n=3',b'n=4')+b'\n'):
            with self.assertRaises(ValueError):
                motion.change_flags(zero+row)
        for suffix in (b' change=3\n',b' change=\n',b' change=10\n',b' change=1 extra=1\n'):
            self.assertIsNone(motion.fps.DETAIL.match(line+suffix))

    def test_fresh_begin_and_unknown_gap(self):
        rows=[motion.fps.Latch(i,10+i,200+i*100,0,0,0,190+i*100) for i in range(5)]
        clients={(7,r.swap):(7,r.n,r.swap-130) for r in rows}
        flags={0:1,1:1,2:2,3:0,4:1}
        out=motion.sampled_changes(7,100,620,rows,clients,[],flags)
        self.assertEqual(out['first_enqueue']['us'],100)
        self.assertEqual(out['first_new_begin']['us'],200)
        self.assertEqual(out['between_detections'],dict(single=1,double=0,three_plus=0))
        self.assertIsNone(out['contact']['sampled_changes_per_s'])
        del flags[1]
        with self.assertRaises(ValueError):
            motion.sampled_changes(7,100,620,rows,clients,[],flags)


if __name__ == '__main__':
    unittest.main()
