"""Exercise CP record pairing, rollover and CDC parsing."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
READ = runpy.run_path(str(ROOT/"scripts/nx769j_display_rate.py"))["summarize"]


class Timing(unittest.TestCase):
    def test_counter(self):
        cc = shutil.which("clang++") or shutil.which("g++")
        if not cc:
            self.skipTest("requires a C++17 compiler")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"clock.exe"
            subprocess.run([cc, "-std=c++17", "-O2", "-Wall", "-Werror", "-I",
                            str(ROOT/"package/display"), "-x", "c++", "-", "-o", out],
                           check=True, text=True, input=r"""
#include <cassert>
#include "Nx769jCpTiming.h"
int main() {
    nx769j_cp::Slots c{};
    assert(!c.get(1,61,18));
    c.put(1,61,18,18,31,100,19300);
    assert(c.get(1,61,18)==1000);
    assert(!c.get(2,61,18) && !c.get(1,60,18) && !c.get(1,61,82));
    c.put(2,61,82,83,31,200,392);
    assert(c.get(2,61,82)==10 && !c.get(1,61,18));
    for(unsigned status=0;status<31;++status) {
        c.put(3,61,146,146,status,100,19300);
        assert(!c.get(3,61,146));
    }
    c.put(4,61,0xfffffffe,1,31,1,97);
    assert(c.get(4,61,0xfffffffe)==5);
    c.put(5,61,45,109,31,1,97);
    assert(!c.get(5,61,45));
    c.put(6,61,46,46,31,0,97);
    c.put(6,61,47,47,31,97,1);
    c.put(6,61,48,48,31,1,192000002);
    assert(!c.get(6,61,46) && !c.get(6,61,47) && !c.get(6,61,48));
}
""")
            subprocess.run([out], check=True, timeout=8)

    def test_new_counters(self):
        data = (b"NX769J GPU CP timing enabled=1 state=5 hz=19200000\n"
                b"NX769J OWNED phase=1 n=128 ranges=5 owned_kib=1024\r\n"
                b"NX769J WAKE n=64 source=1 arms=17 lock=2 fence=3 timer=6 stale=1\n")
        d = READ(data*2 + data[:-2])
        self.assertEqual(d["cp_clock"], [dict(enabled=True, state=5, hz=19200000)])
        self.assertEqual(len(d["wake"]),1)
        self.assertEqual(d["wake"][0]["fence"],3)
        self.assertEqual(d["owned"][0]["mean_kib"],8)
        self.assertFalse(READ(data.replace(b"ranges=5", b"ranges=61"))["owned"])
