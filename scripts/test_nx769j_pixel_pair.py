from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
parse=runpy.run_path(str(ROOT/"scripts/nx769j_display_rate.py"))["pixel_proofs"]


class ProofTests(unittest.TestCase):
    def test_pairing_requires_three_consistent_reports(self):
        src=b"NX769J PIXEL seq=7 slot=2 samples=2790 bad=0 x=4294967295 y=4294967295 src=abc dst=def expect=def\n"
        before=b"NX769J SCAN seq=7 slot=2 latched=0 hash=def equal=1\n"
        after=before.replace(b"latched=0",b"latched=1")
        data=src+before+after
        self.assertEqual(parse(data*2)[0]["status"],"match")
        self.assertEqual(parse(src+before+after.replace(b"7",b"6"))[0]["status"],"unpaired")
        self.assertEqual(parse(src+before+after.replace(b"def",b"123"))[0]["status"],"at_latch")
        self.assertEqual(parse(data.replace(b"bad=0",b"bad=7"))[0]["status"],"conversion")
        self.assertEqual(parse(data+src.replace(b"bad=0",b"bad=1"))[0]["status"],"conflict")

    def test_wire_and_stride(self):
        cc=shutil.which("clang++") or shutil.which("g++")
        if not cc:
            self.skipTest("needs C++17")
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/"proof.exe"
            subprocess.run([cc,"-std=c++17","-x","c++","-I",ROOT/"package/display","-","-o",exe],
                           text=True,check=True,input=r"""
#include "Nx769jPixelProof.h"
#include <cassert>
int main() {
    nx769j_pixel::Proof p{1,2,2790,0,UINT32_MAX,UINT32_MAX,1,2,2};
    assert(p.valid(1,3,3,1) && !p.valid(1,2,3,1) && !p.valid(2,3,3,1));
    ++p.mismatches;
    assert(!p.valid(1,3,3,1));
    p.firstX=1104;p.firstY=2464;
    assert(p.valid(1,3,3,1));
    static uint32_t pixels[1116*2480];
    uint32_t h=nx769j_pixel::digest(pixels);
    pixels[2464*1116+1104]=0x123456;
    assert(h!=nx769j_pixel::digest(pixels));
    uint32_t a=2166136261u;
    for(unsigned i=0;i<2789;i++)a*=16777619u;
    assert(((a^0x123456u)*16777619u)==nx769j_pixel::digest(pixels));
}
""")
            subprocess.run([exe],check=True,timeout=10)
