"""Exercise the optional BoFree lock observation using the board method meter."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/drivers/Adreno740/main-9bf91609/0012-free-spans.patch'
PHASES = PATCH.with_name('0013-free-phases.patch')
HOST = runpy.run_path(str(ROOT / 'scripts/test_nx769j_gpu_method21.py'))['HOST']


CASES = r'''
constexpr unsigned NativeAdrenoMethodSubmitManifestFlex=21;
static unsigned sleeps;
static void waitRetireIdleLocked() { ++sleeps; now+=6250000; }
static void retry(unsigned method,uint64_t *lockWait) {
    const bool freeing=method==4;
    // RETIRE
}
static void start(unsigned id,uint64_t us=170506300) {
    now=us*1000;
    rows.clear();
    pid=38;
    gesture=id;
    busy=true;
    nx769j_gpu_methods_tick(false);
}
static void finish(unsigned method,uint64_t dt,uint64_t lock,uint64_t take,
                   uint64_t give,uint64_t retire,uint64_t bytes=0,unsigned source=0,
                   uint64_t metadata=0,bool failed=false) {
    const uint64_t entered=now;
    const uint64_t clocks[LockClockWords]={lock*1000,(give-take)*1000,entered+take*1000,retire,
                                          entered+give*1000,bytes,source,metadata};
    now+=dt*1000;
    inside=true;
    nx769j_methods::completed(method,nullptr,0,entered,clocks,failed);
    inside=false;
}
static void stop(const char *expected=nullptr) {
    assert(rows.empty());
    busy=false;
    nx769j_gpu_methods_tick(false);
    nx769j_gpu_methods_tick(false);
    unsigned count=0;
    for(const auto &row:rows)if(!row.compare(0,10,"NX769J M4 ")) {
        ++count;
        assert(expected && row==expected);
    }
    assert(count==unsigned(expected!=nullptr));
}
static void concurrent() {
    using namespace nx769j_methods;
    Meter meter{};
    Summary report{};
    assert(!meter.poll(10,true,123,false,report));
    std::vector<std::thread> workers;
    for(unsigned i=1;i<=8;++i)workers.emplace_back([i,&meter]() {
        const uint64_t t=100*i;
        for(unsigned n=0;n!=2048;++n) {
            FreeClock c{t+2,t+12,4096*i,48*i,1};
            meter.note(10,false,4,false,t,t+20+i,1,10,false,false,0,0,0,0,&c);
        }
    });
    for(auto &worker:workers)worker.join();
    assert(meter.poll(1000,true,124,false,report));
    assert(report.owner[0].calls[Lifetime]+report.dropped==8*2048);
    const auto &f=report.freePeak;
    assert(f.elapsed && f.elapsed==report.owner[0].longest && f.entered==100*(f.elapsed-20));
    assert(f.clock.take==f.entered+2 && f.clock.give==f.entered+12 && f.post==f.elapsed-12);
    assert(f.clock.bytes==4096*(f.elapsed-20) && f.clock.metadata==48*(f.elapsed-20));
    FreeClock c{1002,1012,4096,48,1};
    meter.note(10,false,4,false,1000,1022,1,10,false,false,0,0,0,0,&c);
    meter.note(1000,false,4,false,999,1022,1,10,false,false,0,0,0,0,&c);
    assert(meter.poll(1100,false,0,false,report));
    assert(report.gesture==124 && !report.freePeak.entered);
}
int main() {
    uint64_t clocks[LockClockWords]={};
    retry(4,nullptr);retry(19,clocks);
    assert(sleeps==2 && !clocks[LockRetire]);
    retry(4,clocks);retry(4,clocks);
    assert(sleeps==4 && clocks[LockRetire]==12500000);
    retry(21,clocks);
    assert(sleeps==5 && clocks[LockRetire]==18750000);
    start(361009);
    finish(4,90155,600,617,70000,12500000,67108864,1,786432);
    finish(4,90155,50,60,300,0);  // Ties keep the first completed sample.
    finish(4,400,0,1,105,0,8192,2,48);
    finish(2,96000,1,2,80000,0);
    pid=61;
    finish(4,92000,0,1,100,0);
    sameTask=false;
    finish(4,93000,0,1,100,0);
    sameTask=true;pid=45;closed=true;
    finish(4,94000,0,1,100,0);
    closed=false;
    stop("NX769J M4 id=361009 us=170506300 dt=90155 take=170506917 give=170576300 "
         "lock=600 retire=12500 post=20155 bo=67108864 src=1 meta=786432 fail=0 drop=0\n");
    start(7,4294967297ull);
    finish(4,82,2,3,72,20,8192,2,48);
    stop("NX769J M4 id=7 us=4294967297 dt=82 take=4294967300 give=4294967369 "
         "lock=2 retire=1 post=10 bo=8192 src=2 meta=48 fail=0 drop=0\n");
    start(8);
    finish(4,82,2,3,73,0,8192,3,0);
    stop("NX769J M4 id=8 us=170506300 dt=82 take=170506303 give=170506373 "
         "lock=2 retire=0 post=9 bo=8192 src=3 meta=0 fail=0 drop=0\n");
    start(9);
    finish(4,15,0,1,7,0,0,0,0,true);
    stop("NX769J M4 id=9 us=170506300 dt=15 take=170506301 give=170506307 "
         "lock=0 retire=0 post=8 bo=0 src=0 meta=0 fail=1 drop=0\n");
    start(0);
    finish(4,10000,10,21,9000,0);
    stop();
    start(10);
    finish(4,10000,50,21,9000,0);
    finish(4,10000,10,21,10100,0);
    finish(4,10000,10,21,9000,8980000);
    finish(4,10000,10,9000,21,0);
    stop();
    concurrent();
}
'''


PHASE_CASES = r'''
static void measure(unsigned mode, bool shorter=false) {
    uint64_t start=now,dt=shorter?15000000:24191000;
    uint64_t clocks[LockClockWords]={0,dt,start,0,start+dt,85983232,1,1007616,
                                     19521,3200999,8432000,161000};
    if(mode==1)clocks[LockFreeCache]=0;
    if(mode==2)clocks[LockFreeTable]=0;
    if(mode==3)clocks[LockFreeOwner]=0;
    if(mode==4)clocks[LockFreeSpans]=0;
    if(mode==5)clocks[LockFreeSpans]=20993;
    if(mode==6)clocks[LockFreeMeta]=0;
    if(mode==7)clocks[LockFreeSource]=2;
    if(mode==8)clocks[LockRetire]=1;
    if(mode==9)clocks[LockFreeOwner]=UINT64_MAX;
    if(mode==10)clocks[LockFreeTable]=dt;
    if(mode==11)clocks[LockFreeCache]=dt;
    if(mode==12)clocks[LockFreeOwner]=dt;
    if(mode==13)clocks[LockFreeSpans]=UINT64_MAX;
    if(mode==14)pid=61;
    now+=dt+1000000;
    inside=true;
    nx769j_methods::completed(4,nullptr,0,start,clocks,mode==15);
    inside=false;
    pid=38;
}
int main() {
    for(unsigned mode=0;mode<=15;++mode) {
        rows.clear();now=2000000000;pid=38;busy=true;gesture=9;
        nx769j_gpu_methods_tick(false);
        measure(mode);
        // A shorter valid sample cannot donate its phases to the longer call.
        if(mode!=14)measure(0,true);
        assert(rows.empty());
        busy=false;
        nx769j_gpu_methods_tick(false);
        nx769j_gpu_methods_tick(false);
        unsigned lines=0;
        for(const auto &row:rows)if(!row.compare(0,11,"NX769J M4P ")) {
            ++lines;
            assert(row=="NX769J M4P id=9 us=2000000 spans=19521 cache=3200 table=8432 owner=161\n");
        }
        assert(lines==unsigned(mode==0));
    }
}
'''


class Method4(unittest.TestCase):
    def test_free_clock(self):
        self.run_cases(False)

    def test_phase_pairing(self):
        self.run_cases(True)

    def run_cases(self, phases):
        cc = os.environ.get('CXX') or shutil.which('g++') or shutil.which('clang++')
        if not cc:
            self.skipTest('requires a C++17 compiler')
        lines = [s[1:] for s in PATCH.read_text().splitlines() if s.startswith((' ', '+'))]
        enum = next(s for s in lines if s.startswith('enum {LockWaited') and 'LockReleased' in s)
        host = HOST.replace('enum { LockWaited, LockHeld, LockSince, LockPauses, LockExtended, LockClockWords };', enum)
        source = '\n'.join(lines)
        retry = source[source.index('#if defined(NX769J_GPU_FREE_TRACE)', source.index('if(freeing)connection')):
                       source.index('if(freeing && connection->live_)collect();')]
        flags = ['-DNX769J_GPU_MAINLINE=1', '-DNX769J_RESIDENT_IO=1', '-DNX769J_PRESENTER_TASK=1',
                 '-DNX769J_GPU_FREE_TRACE=1']
        cases = CASES.replace('// RETIRE', retry)
        if phases:
            timed = next(s[1:] for s in PHASES.read_text().splitlines() if s.startswith('+enum {LockWaited'))
            host = host.replace(enum, timed)
            flags.extend(['-DNX769J_GPU_FREE_SPANS=1', '-DNX769J_GPU_FREE_PHASES=1'])
            cases = PHASE_CASES
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'method4.exe'
            subprocess.run([cc, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2', '-pthread',
                            '-Wno-unused-parameter', '-Wno-unused-function',
                            *flags, *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG',
                            '-I', ROOT/'package/gpu', '-x', 'c++', '-', '-o', exe],
                           input=host+cases, text=True, check=True, cwd=tmp)
            subprocess.run([exe], cwd=tmp, timeout=10, check=True)


if __name__ == '__main__':
    unittest.main()
