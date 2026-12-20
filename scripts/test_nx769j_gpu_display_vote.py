"""Exercise the board display-wait vote policy without touching MMIO."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class VoteTests(unittest.TestCase):
    def test_transitions(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        source = r"""
#include "Nx769jDisplayVote.h"
#include <cassert>
using nx769j_gpu::DisplayVote;
int main() {
    unsigned sent[16]{}, count=0;
    auto ack=[&](unsigned level) {sent[count++]=level;return true;};
    DisplayVote v;
    assert(v.update(UINT64_MAX,true,ack) && count==0);
    assert(v.update(0,false,ack) && count==0);
    assert(v.update(0,true,ack) && count==1 && sent[0]==6);
    assert(v.update(249999999,true,ack) && count==1);
    assert(v.update(250000000,true,ack) && count==2 && sent[1]==1);
    assert(v.update(1,true,ack) && count==3 && sent[2]==6);
    assert(v.update(1,false,ack) && count==4 && sent[3]==1);
    auto rejectHigh=[&](unsigned level){sent[count++]=level;return level==1;};
    assert(!v.update(1,true,rejectHigh) && v.blocked && v.current==1);
    assert(count==6 && sent[4]==6 && sent[5]==1);
    assert(v.update(1,true,ack) && count==6 && v.current==1);
    DisplayVote lost;
    assert(lost.update(0,true,ack));
    assert(!lost.update(0,false,[](unsigned){return false;}));
    assert(lost.blocked && !lost.current);
    DisplayVote drag;
    count=0;
    assert(drag.update(UINT64_MAX,true,ack,0) && sent[0]==11);
    assert(drag.update(0,true,ack,179999999) && count==1);
    assert(drag.update(0,true,ack,180000000) && sent[1]==6);
    assert(drag.update(0,true,ack,0) && sent[2]==11);
    assert(drag.update(0,false,ack,0) && sent[3]==1);
    assert(drag.update(UINT64_MAX,true,ack,180000000) && count==4);
    assert(!drag.update(0,true,rejectHigh,5) && sent[4]==11 && sent[5]==1);
    assert(drag.update(0,true,ack,0) && count==6 && drag.blocked);
    DisplayVote tail;
    count=0;
    auto idle=[] {return true;};
    auto busy=[] {return false;};
    assert(tail.animationAge(300000000,true,idle)==300000000);
    assert(tail.update(0,true,ack,1) && tail.current==11);
    assert(tail.animationAge(300000000,false,idle)==300000000);
    assert(tail.animationAge(649999999,true,idle)==0);
    assert(tail.animationAge(650000000,true,idle)==0);
    assert(tail.animationAge(666000000,true,busy)==0);
    assert(tail.animationAge(682000000,true,idle)==0);
    assert(tail.animationAge(698000000,true,idle)==698000000);
    assert(tail.animationAge(949999999,true,busy)==0);
    assert(tail.animationAge(950000000,true,busy)==950000000);
    assert(tail.update(0,false,ack,tail.animationAge(500000000,true,idle)));
    assert(tail.current==1 && count==2);
}
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "test.cpp").write_text(source)
            include = Path(__file__).resolve().parents[1] / "package/gpu"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(include),
                            "test.cpp", "-o", "vote.exe"], cwd=root, check=True)
            subprocess.run([str(root / "vote.exe")], cwd=root, check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
