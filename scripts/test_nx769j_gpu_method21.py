"""Run the mainline Method 21 timing split with a mocked XNU clock."""
from pathlib import Path
import os
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / 'package/gpu'
PATCH = ROOT / 'patches/drivers/Adreno740/main-9bf91609/0011-method21.patch'
FIXTURE = runpy.run_path(str(ROOT / 'scripts/test_nx769j_gpu_methods.py'))['HOST']
HOST = FIXTURE[:FIXTURE.index('static void dispatch(')]

CASES = r'''
constexpr unsigned NativeAdrenoMethodSubmitManifestFlex=21;
static unsigned sleeps;
static void waitRetireIdleLocked() { ++sleeps; now+=6250000; }
static void retry(unsigned method,uint64_t *lockWait) {
    // RETIRE
}
static void submit(unsigned method, uint64_t us, uint64_t lock, uint64_t held,
                   uint64_t retire, bool failed=false) {
    const uint64_t clocks[LockClockWords]={lock*1000,held*1000,0,retire*1000};
    const uint64_t start=now;
    now+=1000*us;
    inside=true;
    nx769j_methods::completed(method,nullptr,0,start,clocks,failed);
    inside=false;
}
static void begin(unsigned id) {
    rows.clear();
    gesture=id;
    busy=true;
    nx769j_gpu_methods_tick(false);
}
static unsigned close(const char *expected=nullptr) {
    busy=false;
    nx769j_gpu_methods_tick(false);
    nx769j_gpu_methods_tick(false);
    unsigned n=0;
    for (const auto &row:rows) if (!row.compare(0,11,"NX769J M21 ")) {
        ++n;
        assert(expected && row==expected);
    }
    return n;
}
int main() {
    // The lock is dropped for each sleep. Accumulate both retries without
    // instrumenting other methods or the mailbox's untimed dispatcher.
    uint64_t clocks[LockClockWords]={};
    retry(21,nullptr); retry(19,clocks);
    assert(sleeps==2 && !clocks[LockRetire]);
    retry(21,clocks); retry(21,clocks);
    assert(sleeps==4 && clocks[LockRetire]==12500000);
    assert(!clocks[LockWaited] && !clocks[LockHeld] && !clocks[LockSince]);
    now=1000000000;
    begin(358009);
    submit(21,23468,4000,18100,clocks[LockRetire]/1000);
    submit(21,22000,5000,11000,8000);
    submit(6,30000,0,0,0);
    submit(19,32000,0,0,0);
    sameTask=false; submit(21,37000,0,0,0); sameTask=true;
    closed=true; submit(21,40000,0,0,0); closed=false;
    assert(rows.empty());
    assert(close("NX769J M21 id=358009 us=1000000 dt=23468 lock=4000 retire=12500 "
                 "dispatch=5600 other=1368 fail=0 drop=0\n")==1);
    begin(1); submit(21,8333,0,500,500); assert(!close());
    begin(2); submit(21,8334,0,500,500,true);
    assert(close("NX769J M21 id=2 us=1192801 dt=8334 lock=0 retire=500 "
                 "dispatch=0 other=7834 fail=1 drop=0\n")==1);
    begin(0); submit(21,40000,0,30000,5000); assert(!close());
    begin(3); submit(21,12000,0,2000,2001); assert(!close());
    begin(4); submit(21,12000,8000,4001,0); assert(!close());
    begin(5); submit(21,12000,12001,0,0); assert(!close());
    begin(6); submit(21,12000,0,12000,0);
    // The current window ends only once. A later non-submit cannot inherit its peak.
    busy=false; nx769j_gpu_methods_tick(true);
    begin(7); submit(6,40000,0,0,0); assert(!close());
    assert(!nx769j_methods::meter.active());
#if NX769J_GPU_SYSTEM_SPANS
    // M2 and M21 have their own timestamps. The CPU records must keep
    // the original GM start even after the two peak reports.
    now=4000000000; begin(8);
    nx769j_swap_edge(false,10,0);
    now+=20000000; touch=now;
    nx769j_swap_edge(true,11,now);
    NativeAdrenoBoTrace bo{};
    bo.entered=now; bo.kib=256; bo.flags=14; bo.spans=64; bo.create_us=100;
    assert(nx769j_methods::spanActive());
    nx769j_methods::spanTrace(bo,now+100000,0);
    submit(2,100,0,0,0);
    submit(21,11000,500,10000,0);
    nx769j_swap_edge(false,11,0);
    assert(close("NX769J M21 id=8 us=4020100 dt=11000 lock=500 retire=0 "
                 "dispatch=10000 other=500 fail=0 drop=0\n")==1);
    assert(rows.size()==6);
    assert(rows[1].find("NX769J M2 id=8 p=1 us=4020000 dt=100 ")==0);
    assert(rows[3].find("NX769J GCPU id=8 v=1 p=0 us=4000000 ")==0);
    assert(rows[4].find("NX769J GCPU id=8 v=1 p=1 us=4000000 ")==0);
#endif
}
'''


class Method21(unittest.TestCase):
    def test_pinned_wait(self):
        patch = PATCH.read_text()
        self.assertIn('if(!retry_retire_busy || rc!=kIOReturnBusy || !g.retire_in_flight', patch)
        self.assertEqual(patch.count('waitRetireIdleLocked();'), 1)
        self.assertNotIn('-                waitRetireIdleLocked();', patch)

    def test_one_peak_per_gesture(self):
        cc = os.environ.get('CXX') or shutil.which('g++') or shutil.which('clang++')
        if not cc:
            self.skipTest('requires a C++17 compiler')
        flags = ['-DNX769J_GPU_MAINLINE=1', '-DNX769J_RESIDENT_IO=1', '-DNX769J_PRESENTER_TASK=1']
        lines = [s[1:] for s in PATCH.read_text().splitlines() if s.startswith((' ', '+'))]
        enum = next(s for s in lines if s.startswith('enum {LockWaited'))
        host = HOST.replace('enum { LockWaited, LockHeld, LockSince, LockPauses, LockExtended, LockClockWords };',
                            enum)
        source = '\n'.join(lines)
        retry = source[source.index('const bool timed='):source.index('if(freeing && connection->live_)')]
        cases = CASES.replace('// RETIRE', retry)
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'method21.exe'
            for spans in (0, 1):
                subprocess.run([cc, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                                '-Wno-unused-parameter', '-Wno-unused-function',
                                *flags, f'-DNX769J_GPU_SYSTEM_SPANS={spans}',
                                *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG',
                                '-I', GPU, '-x', 'c++', '-', '-o', exe],
                               input=host + cases, text=True, cwd=tmp, check=True)
                subprocess.run([exe], check=True, cwd=tmp, timeout=10)


if __name__ == '__main__':
    unittest.main()
