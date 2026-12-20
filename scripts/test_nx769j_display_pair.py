"""Check the actual Magic9 pair programming and the scanout sampling order."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = runpy.run_path(str(ROOT / "scripts/nx769j_legacy_direct.py"))
SCANOUT = (ROOT / "package/display/Nx769jScanout.inc").read_text(encoding="utf8")

FIXTURE = r"""
#include <cassert>
#include <cstdint>
#include <vector>
struct Reg {
    uint32_t data=0,change=0,index=0,reads=0,when=0;
    std::vector<uint32_t> *trace=nullptr;
    operator uint32_t() {
        if (++reads==when) data=change;
        return data;
    }
    void operator=(uint32_t value) {
        data=value;
        trace->push_back(index);
    }
    void alter(unsigned nth,uint32_t value) {reads=0;when=nth;change=value;}
};
struct Display {
    @CONSTANTS@
    struct Slot {uint32_t iova=0;} directSlots[3]{};
    static constexpr unsigned kDirectSlots=3;
    std::vector<uint32_t> trace;
    std::vector<Reg> words=std::vector<Reg>(0x37000/4);
    Reg *mdp=words.data();
    bool nxSplash=true,directBoot=false;
    int shownSlot=1,pendingSlot=0;
    uint32_t shownStride=0,nxPipeMask=3,native_legacy_direct[4]{};
    unsigned reports=0;
    uint64_t mach_absolute_time() const {return 42;}
    void nxRateComplete(uint64_t,uint32_t) {++reports;}
    void IOLog(const char *,...) {}
    void barrier() {trace.push_back(0xffffffff);}
    @MATCH@
    @FRAME@
    @LATCH@
    @FLIP@
    void start() {
        for(unsigned i=0;i<words.size();++i) {
            words[i].trace=&trace;
            words[i].index=i*4;
        }
        mdp[0x362b4/4].data=0x80000001;
        mdp[nxMdpFrame/4].data=102;
        mdp[0x5024/4].data=mdp[0x7024/4].data=kBootStride;
        directSlots[0].iova=0xe43d0000;
        flip(directSlots[0].iova,kBootStride);
        assert(nxSubmitFrame==102 && nxSubmitSource==nxMdpFrame);
        assert(trace==std::vector<uint32_t>({0x5014,0x7014,0xffffffff,kCtlFlush,0xffffffff}));
        assert(mdp[kCtlFlush/4].data==3);
    }
};
int main() {
    Display d;
    d.start();
    auto &flush=d.mdp[d.kCtlFlush/4];
    auto &left=d.mdp[0x5014/4],&right=d.mdp[0x7014/4];
    auto &pitch=d.mdp[0x7024/4],&mdp=d.mdp[d.nxMdpFrame/4];
    const uint32_t next=d.directSlots[0].iova;
    flush.data=0;
    assert(d.nxLatchPending(0,false)); // shadow-only read
    mdp.data=103;
    assert(d.nxLatchPending(1,false)); // previous sample still pending
    right.data=d.kBootIova;
    assert(d.nxLatchPending(0,false));
    right.data=next;
    left.alter(2,d.kBootIova); // one half changed between readbacks
    assert(d.nxLatchPending(0,false));
    left.data=next;
    pitch.data=0;
    assert(d.nxLatchPending(0,false));
    pitch.data=d.kBootStride;
    flush.data=2; // flush reasserted during the address reads
    assert(d.nxLatchPending(0,false));
    flush.data=0;
    mdp.alter(2,104);
    assert(d.nxLatchPending(0,false));
    d.mdp[0x362b4/4].alter(2,0); // counter epoch changed during proof
    assert(d.nxLatchPending(0,false));
    assert(!d.nxConfirmed && !d.reports && d.nxPairRejected==4 && d.nxPairCrossed==2);
    d.mdp[d.nxIntfFrame/4].data=9000;
    assert(d.nxLatchPending(0,false)); // changed source needs a new baseline
    d.mdp[d.nxIntfFrame/4].data++;
    assert(!d.nxLatchPending(0,false) && d.nxConfirmed==1 && d.reports==1);
    d.trace.clear();
    d.flip(d.kBootIova,d.kBootStride);
    d.nxBootPending=true;
    d.mdp[d.nxIntfFrame/4].data++;
    flush.data=0;
    right.data=next;
    assert(!d.nxBootLatched() && d.shownSlot==1);
    right.data=d.kBootIova;
    assert(d.nxBootLatched() && d.shownSlot==-1);
    // Non-paired geometry changes retain the original stride programming.
    d.trace.clear();d.nxSplash=false;d.nxPipeMask=1;
    d.flip(next,8192);
    assert(d.trace==std::vector<uint32_t>({0x5014,0x5024,0xffffffff,d.kCtlFlush,0xffffffff}));
    assert(d.mdp[0x5024/4].data==8192 && flush.data==1);
}
"""


class PairTest(unittest.TestCase):
    def test_program_and_latch(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        self.assertIsNotNone(compiler)

        def section(a, b):
            start = SCANOUT.index(a)
            return SCANOUT[start:SCANOUT.index(b, start)]

        flip = SCRIPT["NEW_FLIP"]
        barrier = '__asm__ volatile("dsb sy" ::: "memory");'
        self.assertEqual(flip.count(barrier), 2)
        text = FIXTURE.replace("@CONSTANTS@", SCRIPT["NEW_CONSTANTS"]).replace(
            "@MATCH@", section("    bool nxMatches(", "    uint64_t nxOffered=")).replace(
            "@FRAME@", section("    unsigned nxFrameSource(", "    // R71")).replace(
            "@LATCH@", section("    unsigned nxPairRejected=", "    bool nxReady()")).replace(
            "@FLIP@", flip.replace(barrier, "barrier();"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            src, exe = path/"test.cpp", path/"test.exe"
            src.write_text(text, encoding="utf8")
            subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(src), "-o", str(exe)], check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
