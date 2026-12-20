"""Validate measured compositor intervals and the kernel time domains."""
import shutil
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from nx769j_display_rate import summarize
from nx769j_ui_run import producer_cost


class Producer(unittest.TestCase):
    def test_means(self):
        a = b"NX769J PRODUCER n=1 scoped=0 issue_us=50 observe_us=10 retire_us=10 cp_us=0 valid=0\n"
        b = b"NX769J PRODUCER n=33 scoped=32 issue_us=32050 observe_us=64010 retire_us=8010 cp_us=24000 valid=16\n"
        self.assertEqual(producer_cost(a+a+b),dict(jobs=32,scoped=32,valid=16,issue_ms=1,
                                                  observe_ms=2,retire_ms=.25,cp_ms=1.5))
        self.assertIsNone(producer_cost(a+b[:-1]))
        self.assertIsNone(producer_cost(a+b+b.replace(b"32050",b"111")))
        self.assertIsNone(producer_cost(a+b.replace(b"valid=16",b"valid=33")))
        self.assertEqual(summarize(a+b)["producer"][-1]["cp_ms"],1.5)
        self.assertIsNone(summarize(a)["producer"][0]["cp_ms"])

    def test_kernel_stats(self):
        compiler=shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++17 compiler required")
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"stats.exe"
            subprocess.run([compiler,"-std=c++17","-Wall","-Werror","-x","c++",
                            "-I",ROOT/"package/gpu","-","-o",path],text=True,check=True,input=r"""
#include <cassert>
#include "Nx769jProducerStats.h"
int main(){
    nx769j_gpu::ProducerStats s;
    assert(!s.add(true,2,1,3,4,31,22,22,1,19201) && !s.jobs);
    assert(s.add(true,1,4,9,10,31,22,22,1,19201));
    assert(s.issue==3 && s.observed==5 && s.retire==1 && s.valid==1 && s.gpu==1000);
    assert(!s.add(false,4,7,7,10,31,22,86,1,19201) && s.valid==1);
    assert(!s.add(false,4,7,7,10,31,22,23,10,8) && s.valid==1);
    assert(!s.add(true,4,7,7,10,7,22,23,1,19201) && s.valid==1);
    assert(s.jobs==4 && s.bounded==2);
}
""")
            subprocess.run([path],check=True,timeout=12)
