"""Exercise the ordered Adreno740 job patch with no kernel or GPU access."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / 'package/gpu'
TASK = 'nx769j-' + 'z' * 24 + '-ios27-presenter-task.patch'
PREFIX = 'nx769j-' + 'z' * 23 + '-ios27-bo-prefix.patch'
CLOSE = 'nx769j-' + 'z' * 22 + '-ios27-gop-close.patch'
PROFILE = dict(UNIXNU_DEVICE=str(ROOT), UNIXNU_IPSW_BUILD='24A446', XNU_RESIDENT_IO='1',
               XNU_RESIDENT_DRIVERS='1', NX769J_METAL_PROFILE='r272', NX769J_RESIDENT_DIRECT='1',
               NX769J_GPU_CACHE_RANGES='1', NX769J_GPU_PREPARED_RUNS='0', NX769J_ORDERLY_EDL='1')


def builder():
    target = types.SimpleNamespace(IOS_VERSION='27.0', TRIPLE='arm64e-apple-ios27.0', check_object=None)
    with patch.dict(os.environ, PROFILE), patch.dict(sys.modules, kernel_target=target), \
            patch.object(sys, 'path', sys.path.copy()):
        return runpy.run_path(str(ROOT / 'scripts/build-nx769j-gpu.py'))


HOST = r'''
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <type_traits>
#include "Nx769jGpuAccess.h"
#include "GpuJobOwners.h"
class NativeAdrenoVm;
static constexpr size_t NativeAdrenoSubmitMaxBuffers=128;
@OLD_JOB@
@JOB@
static_assert(sizeof(Job)==sizeof(OldJob) && alignof(Job)==alignof(OldJob));
static_assert(offsetof(Job,vm_next)==offsetof(OldJob,vm_next));
static_assert(offsetof(Job,replay_us)==offsetof(OldJob,replay_us));
static_assert(std::is_same<decltype(Job::nx_presenter),bool>::value);

static int pid=61, presenter=61;
static unsigned cp, published;
static bool submitting, sameTask=true, closed, admission;
static int32_t nx769j_presenter_pid() {return presenter;}
static bool nx769j_is_current_presenter() {assert(submitting);return sameTask && pid==presenter;}
static bool nx769j_producer_closed() {return closed;}
static bool nx769j_gpu_admission_closed() {return admission;}
static void proc_selfname(char *buf,int) {std::strcpy(buf,"backboardd");}
static void nx769j_cp_record(uint32_t,uint32_t,uint32_t,uint32_t,uint64_t,uint64_t) {++cp;}
static void nx769j_producer_record(uint32_t,uint32_t,uint32_t,uint64_t,uint64_t) {++published;}
static constexpr bool native_adreno_diag=true;
struct Driver {
    int32_t next_owner_=0;
    @NEXT_OWNER@
    int submit(Job *job,uint32_t *fence,bool accept) {
        constexpr int kIOReturnNotReady=9;
        @ADMISSION@
        @ISSUE@
        if(!accept)return 4;
        @SAVE@
        return 0;
    }
};
static void retire(Job &job,bool executed,uint32_t stamped) {
    struct Ring {unsigned lastSubmitted(){return 1;}} ring,*r=&ring;
    constexpr bool clock_now_=true;
    const uint64_t start=1,end=19300;
    @RETIRE@
    }
    job.reset();
}
int main() {
    Driver d;
    Job j;
    uint32_t fence=1;
    auto issue=[&](int owner,bool task) {
        submitting=true; sameTask=task;
        d.nextOwner(owner);
        assert(!d.submit(&j,&fence,true) && !d.next_owner_);
        submitting=false;
    };
    auto release=[&](bool expectCp,bool expectProducer,bool executed=true,unsigned stamp=31) {
        const auto before=cp, old=published;
        retire(j,executed,stamp);
        assert(cp==before+expectCp && published==old+expectProducer);
        assert(!j.nx_presenter && !j.owner && !j.active && j.nx_owner==0xff && j.priority==-1);
    };
    using nx769j_gpu::GpuJobOwners;
    assert(!j.nx_presenter);
    issue(61,true); assert(j.nx_presenter && j.nx_owner==GpuJobOwners::Backboardd);
    // A different thread retires the job. It must never query its own task.
    sameTask=false; pid=77; release(true,true);
    pid=61; issue(61,false); assert(!j.nx_presenter && j.nx_owner==GpuJobOwners::Unknown);
    sameTask=true; release(true,false);
    issue(88,true); release(true,false);
    issue(0,true); release(false,false);
    issue(61,true); j.plan.owned=true; release(true,false);
    issue(61,true); j.replays=1; release(false,false);
    issue(61,true); j.nx_suppressed=true; release(false,false);
    issue(61,true); release(false,false,false);
    issue(61,true); release(false,true,true,0); // producer clock can exist without CP evidence
    issue(61,true); presenter=81; release(true,false); presenter=61;
    submitting=true;
    d.nextOwner(61); admission=true;
    assert(d.submit(&j,&fence,true)==9 && !d.next_owner_ && !fence);
    admission=false; d.nextOwner(61);
    assert(d.submit(&j,&fence,false)==4 && !d.next_owner_ && !j.nx_presenter);
    assert(!d.submit(&j,&fence,true) && !j.nx_presenter && !j.owner);
    submitting=false; release(false,false);
    issue(61,true); closed=true; release(true,false);
    issue(61,true); assert(!j.nx_presenter); release(true,false);
}
'''


def section(text, start, end):
    at = text.index(start)
    return text[at:text.index(end, at)]


class PresenterTask(unittest.TestCase):
    def test_profile_and_order(self):
        build = builder()
        for enabled, prefix in (('0','0'),('0','1'),('1','0'),('1','1')):
            with patch.dict(os.environ, PROFILE, NX769J_GOP_CLIENT_CLOSE=enabled,
                            NX769J_GPU_BO_PREFIX=prefix), patch.object(subprocess, 'run') as run:
                build['patch_historical_adreno'](ROOT, False, True, True, True)
                names = [Path(call.args[0][-1]).name for call in run.call_args_list]
                self.assertEqual(names.count(TASK), int(enabled))
                self.assertEqual(names.count(CLOSE), int(enabled))
                self.assertEqual(names.count(PREFIX), int(prefix))
                if enabled == '1':
                    self.assertLess(names.index(CLOSE), names.index(TASK))
                    if prefix == '1':
                        self.assertLess(names.index(PREFIX), names.index(TASK))
        with patch.dict(os.environ, PROFILE, NX769J_GOP_CLIENT_CLOSE='0', NX769J_GPU_BO_PREFIX='0'):
            os.environ['XNU_RESIDENT_IO'] = '0'
            with patch.object(subprocess, 'run') as run:
                build['patch_historical_adreno'](ROOT, False)
                self.assertNotIn(TASK, [Path(c.args[0][-1]).name for c in run.call_args_list])
            os.environ['NX769J_GOP_CLIENT_CLOSE'] = '1'
            with self.assertRaises(ValueError):
                build['patch_historical_adreno'](ROOT, False)

    def test_pinned_issue_and_retirement(self):
        tree = Path(os.environ.get('NX769J_GPU_TREE', ROOT.parent/'UniXNU'))
        repo = (tree/'components.toml').resolve().parent/'drivers/Adreno740'
        if not repo.is_dir() and not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved driver tree')
        ref = json.loads((ROOT/'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        archive = subprocess.check_output(['git','-C',repo,'archive','--format=tar',ref])
        build = builder()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for enabled, prefix in (('0','0'), ('1','0'), ('1','1')):
                src = work / (enabled+prefix)
                with tarfile.open(fileobj=io.BytesIO(archive)) as files:
                    files.extractall(src, filter='data')
                with patch.dict(os.environ, PROFILE, NX769J_GOP_CLIENT_CLOSE=enabled,
                                NX769J_GPU_BO_PREFIX=prefix):
                    build['patch_historical_adreno'](src,False,True,True,True)
                h = (src/'NativeAdrenoSubmit.h').read_text()
                body = (src/'NativeAdrenoSubmit.cpp').read_text()
                job = section(h,'struct Job {','/* The jobs, grown')
                method = (src/'NativeAdrenoPublish.cpp').read_text()
                self.assertEqual('#define NX769J_PRESENTER_TASK 1' in method, enabled=='1')
                if enabled=='0':
                    self.assertNotIn('nx_presenter',job)
                    self.assertNotIn('nx769j_is_current_presenter',body)
                    old = job
                    continue
                self.assertEqual([line for line in job.splitlines() if 'nx_presenter' not in line],
                                 old.splitlines())
                self.assertEqual(body.count('next_owner_=0;'),2)
                self.assertIn('job->reset();++stats_.poisoned_jobs;',body)
                self.assertIn('job.reset();',body)
                issue = section(body,'const int32_t owner=next_owner_;','if(!fence)return')
                save = section(body,'job->owner=owner;','nx769j_gpu::gJobOwners.note') + '}'
                retire = section(body,'if(executed && !job.nx_suppressed && !job.replays && job.owner>0',
                                 'static nx769j_gpu::ProducerStats totals;')
                self.assertNotIn('nx769j_is_current_presenter',retire)
                self.assertNotIn('current_task()',retire)
                code = (HOST.replace('@OLD_JOB@',old.replace('Job','OldJob')).replace('@JOB@',job)
                        .replace('@NEXT_OWNER@',section(h,'void nextOwner(', '\n'))
                        .replace('@ADMISSION@',section(body,'if(nx769j_gpu_admission_closed()) {',
                                                      'nx769j_fence::Idle::Dispatch'))
                        .replace('@ISSUE@',issue).replace('@SAVE@',save).replace('@RETIRE@',retire))
                binary = work / ('job-'+prefix)
                subprocess.run([os.getenv('CXX','c++'),'-std=c++17','-O2','-Wall','-Wextra','-Werror',
                                '-DNX769J_RESIDENT_IO=1', *shlex.split(os.getenv('CXXFLAGS','')),
                                '-UNDEBUG','-I',GPU,'-x','c++','-','-o',binary],
                               input=code,text=True,check=True)
                subprocess.run([binary],check=True,timeout=10)


if __name__ == '__main__':
    unittest.main()
