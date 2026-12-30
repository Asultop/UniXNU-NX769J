"""Replay the SID7 estimate gate. No gauge, PMIC or charger access."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CXX = os.getenv('CXX') or shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
CASES = r'''
#include "Nx769jLocalPower.h"
#include <cassert>
#include <cstdio>
using namespace nx_local_power;
static constexpr uint64_t tick = VoltageHold::Period;

struct Monitor {
    Window window{};
    nx769j_scpq::Snapshot power{};
    uint64_t now = 0;
    Monitor() {
        power.state=0x87; power.usb=0x29; power.dc=4; power.path=0xe2;
        power.plug=0x20; power.usbinRt=17; power.command=1; power.batifRt=0;
        assert(poll(3737)==Hold && poll(3737)==Hold && poll(3737)==Publish);
        assert(window.live && window.last.percent==30 && !window.last.charging);
    }
    Update poll(unsigned mv, uint64_t elapsed=tick) {
        now+=elapsed;
        return window.accept(mv,&power,now);
    }
    void nearThreshold() {
        assert(poll(3687)==Hold && poll(3687)==Publish);
        for(int i=0;i<11;i++) assert(poll(3687)==Hold);
        assert(window.last.percent==30);
    }
};

int main() {
    Monitor a;
    a.nearThreshold();
    assert(a.poll(3687,tick-1)==Hold);
    assert(a.poll(3687,1)==Publish && a.window.last.percent==29);
    assert(a.poll(3687,tick-1)==Hold);
    assert(a.poll(3687,1)==Publish && a.window.last.percent==28);
    // Do not take the twelfth sample as a minute or step on a rebound.
    Monitor rebound;
    rebound.nearThreshold();
    assert(rebound.poll(3737)==Hold && rebound.window.last.percent==30);
    assert(rebound.poll(3737)==Publish && rebound.window.last.percent==30);
    Monitor high;
    high.nearThreshold();
    assert(high.poll(3687)==Publish);
    assert(high.poll(3737)==Hold && high.window.last.percent==29);
    assert(high.poll(3737)==Publish && high.window.last.cellMv==3737);
    for (int i=0;i<11;i++) assert(high.poll(3737)==Hold);
    assert(high.poll(3687)==Hold && high.window.last.percent==29);
    assert(high.poll(3737)==Publish && high.window.last.percent==30);

    Monitor gap;
    gap.nearThreshold();
    assert(gap.poll(3687,2*tick)==Hold && gap.window.count==1 && gap.window.live);
    assert(gap.poll(3687)==Hold && gap.poll(3687)==Hold);
    assert(gap.window.last.percent==30);
    assert(gap.poll(3687,3*tick)==Withdraw && !gap.window.live);
    assert(gap.poll(3687)==Hold && gap.poll(3687)==Publish);
    assert(gap.window.last.percent==21);
    Monitor bad;
    bad.nearThreshold();
    assert(bad.poll(3687,0)==Hold && !bad.window.count && !bad.window.hold.votes);
    assert(bad.window.accept(3687,&bad.power,bad.now-1)==Hold && !bad.window.count);
    assert(bad.poll(3687)==Withdraw && !bad.window.live);
    Monitor invalid;
    invalid.nearThreshold();
    invalid.power.batifRt=2;
    assert(invalid.poll(3687)==Hold && !invalid.window.count && !invalid.window.hold.votes);
    invalid.power.batifRt=0;
    assert(invalid.poll(3687)==Hold && invalid.poll(3687)==Withdraw);
    assert(invalid.poll(3687)==Publish && invalid.window.last.percent==21);
    Monitor phase;
    phase.nearThreshold();
    phase.power.state=3;
    assert(phase.poll(3687)==Publish && phase.window.last.charging && phase.window.last.percent==30);
    assert(phase.poll(3440)==Hold);
    assert(phase.poll(3440)==Publish && phase.window.last.percent==3);
    Monitor disconnect;
    disconnect.nearThreshold();
    disconnect.power.usb=0; disconnect.power.usbinRt=0; disconnect.power.path=0; disconnect.power.plug=0;
    assert(disconnect.poll(3687)==Publish && !disconnect.window.last.external);
    assert(disconnect.window.last.percent==30 && disconnect.window.hold.votes==1);

    // Numbered SID7 samples 10 through 24 of R328. The first lower median
    // at n=12 and the rebound at n=23 are only 57,053,905 us apart.
    const unsigned samples[]={90781428,95945980,101128455,106319363,111510054,116695548,
        121885119,127071898,132253623,137445076,142630858,147817321,152999885,158181927};
    Monitor r328;
    r328.now=85606529ULL*1000;
    r328.window.lastPoll=r328.now;
    for(unsigned i=0;i<sizeof(samples)/sizeof(*samples);i++) {
        r328.poll(i<12 ? 3687 : 3737,samples[i]*1000ULL-r328.now);
        assert(r328.window.last.percent==30);
    }
    assert(r328.window.last.cellMv==3737);

    // R329 had a lower median through n=26, including two isolated outliers.
    const unsigned times[]={90381065,95557065,100733112,105919683,111102594,116282153,
        121471873,126651197,131839100,137018233,142207931,147396850,152582368,157768148,
        162948687,168130577};
    Monitor r329;
    r329.now=85199242ULL*1000;
    r329.window.lastPoll=r329.now;
    for(unsigned i=0;i<sizeof(times)/sizeof(*times);i++) {
        unsigned mv=i==5 ? 3637 : i==11 ? 3737 : 3687;
        r329.poll(mv,times[i]*1000ULL-r329.now);
        assert(r329.window.last.percent==(i<13 ? 30u : 42u-i));
    }
    puts("PASS one-minute SID7 estimate, recovery, source changes, critical voltage and R328/R329 sequences");
}
'''


@unittest.skipUnless(CXX, 'host C++ compiler required')
class VoltageHold(unittest.TestCase):
    def test_elapsed(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'gate.cpp'
            exe = Path(folder)/'gate.exe'
            source.write_text(CASES)
            subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            *shlex.split(os.environ.get('CXXFLAGS', '')), '-UNDEBUG',
                            '-I', ROOT/'package/drivers', source, '-o', exe], check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
