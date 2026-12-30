"""Run the board's real mapping and WC fast path on the software SMMU."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
HELPERS = runpy.run_path(str(HERE/'test_nx769j_gpu_presenter_task.py'))
ROOT = HERE.parent
PATCH = 'nx769j-zzz-ios27-wc-walk.patch'


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise ValueError('Changed driver fixture: '+old)
    return source.replace(old, new)


# Keep the pinned VM, memory and software register peer intact. Count a
# mapping when the real traversal would visit its slot, including holes.
BODY = r"""
static unsigned scansAtEntry;
static unsigned refreshed;
static bool injectFailure;
extern "C" bool nx769j_is_current_presenter() {return false;}
extern "C" IOReturn nx769j_bo_prepare_prefix_path(IOBufferMemoryDescriptor *,uint8_t *) {std::abort();}
extern "C" bool nx769j_gc_lease_pa(void*,uint64_t,uint64_t,uint64_t*) {return false;}
extern "C" bool nx769j_gc_pa_active(uint64_t) {return false;}
IOReturn NativeAdrenoMaintainSpans(const NativeAdrenoPhysicalSpan *s,size_t n,
                                  size_t,size_t bytes,NativeAdrenoCacheOperation) {
    CHECK(s && n && bytes);
    return kIOReturnSuccess;
}
int main() {
    Fixture s;
    uint32_t reset=17;
    CHECK(s.vm.reassertWriteCombined(nullptr)==kIOReturnBadArgument);
    CHECK(s.vm.reassertWriteCombined(&reset)==kIOReturnNotReady);
    for (unsigned attachment=0;attachment<2;++attachment) {
        CHECK(!exposed(s,128,32));
        NativeAdrenoMemory sys;
        CHECK(!object(s,1) && !sys.allocateSystem(4096,40,4096,true));
        CHECK(sys.system() && sys.writeCombined());
        uint64_t first=0,second=0;
        CHECK(!s.vm.map(&s.object,0,0x800000,3,0,2,&first));
        CHECK(!s.vm.map(&sys,0,0x801000,3,0,2,&second));
        CHECK(s.object.makeWriteCombined()==kIOReturnNotReady);
        CHECK(s.object.release()==kIOReturnBusy);
        scansAtEntry=slotsVisited;
        const auto before=reset;
        for (unsigned i=0;i<1000;++i)CHECK(!s.vm.reassertWriteCombined(&reset));
        CHECK(reset==before && scansAtEntry==slotsVisited);
        CHECK(!s.vm.unmap(first));
        CHECK(!s.object.makeWriteCombined());
        CHECK(!s.vm.map(&s.object,0,0x800000,3,0,2,&first));
        CHECK(!s.vm.reassertWriteCombined(&reset));
        CHECK(slotsVisited==scansAtEntry+2 && reset==before+1);
        CHECK(!s.vm.holdJob(first) && s.vm.unmap(first)==kIOReturnBusy);
        injectFailure=true;
        CHECK(s.vm.reassertWriteCombined(&reset)==kIOReturnIOError);
        CHECK(slotsVisited==scansAtEntry+3 && reset==before+1);
        injectFailure=false;
        CHECK(!s.vm.retireJobAfterCompletion(first));
        CHECK(!s.vm.unmap(first) && !s.object.release());
        CHECK(!s.vm.reassertWriteCombined(&reset));
        CHECK(slotsVisited==scansAtEntry+5 && reset==before+1);
        CHECK(!s.vm.unmap(second) && !sys.release() && !s.vm.detach());
        CHECK(!s.tables.release());
        // The simulated bank has retired the old arena. Reuse the VM
        // object with fresh tables and a new LivePrepare state.
        s.state={};
        CHECK(s.vm.reassertWriteCombined(&reset)==kIOReturnNotReady);
        CHECK(fixture.live.empty() && fixture.metadata.empty());
    }
    CHECK(refreshed==4 && slotsVisited==10);
    std::puts("PASS two attachments, 2000 empty WC walks, 10 fallback visits");
}
"""

class WcWalk(unittest.TestCase):
    def test_profile(self):
        build = HELPERS['builder']()
        for alias, ranges, version, expected in [('0',True,'24A446',False),
                ('1',True,'different',False), ('1',False,'24A446',False), ('1',True,'24A446',True)]:
            env = dict(HELPERS['PROFILE'], XNU_RESIDENT_IO=alias, UNIXNU_IPSW_BUILD=version,
                       NX769J_GPU_BO_PREFIX='0', NX769J_GOP_CLIENT_CLOSE='0')
            with patch.dict(os.environ, env), patch.object(subprocess, 'run') as run:
                build['patch_historical_adreno'](ROOT, False, ranges)
                names = [Path(c.args[0][-1]).name for c in run.call_args_list]
                self.assertEqual(names.count(PATCH), int(expected))

    def test_vm(self):
        tree = Path(os.environ.get('NX769J_GPU_TREE', ROOT.parent/'UniXNU'))
        unixnu = (tree/'components.toml').resolve().parent
        repo, kit = unixnu/'drivers/Adreno740', unixnu/'kits/ArmSmmu4K'
        if not repo.is_dir() and 'NX769J_GPU_TREE' not in os.environ:
            self.skipTest('set NX769J_GPU_TREE to the resolved driver tree')
        pin = json.loads((HERE/'data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        snapshot = subprocess.check_output(['git','-C',repo,'archive','--format=tar',pin])
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(snapshot)) as files:
                files.extractall(src,filter='data')
            with patch.dict(os.environ, HELPERS['PROFILE'], NX769J_GOP_CLIENT_CLOSE='1',
                            NX769J_GPU_BO_PREFIX='1'):
                HELPERS['builder']()['patch_historical_adreno'](src,False,True,True,True)
            for name in ('IOKit/IOTypes.h','IOKit/IOBufferMemoryDescriptor.h','IOKit/IOLib.h','kern/task.h'):
                (src/name).parent.mkdir(exist_ok=True)
                (src/name).touch()
            fixture = src/'HostWalk.h'
            fixture.write_text('#include "tests/XnuMemoryFixture.h"\ninline unsigned slotsVisited;\n'
                               'inline void IOLog(const char*,...) {}\n'
                               '#define __builtin_arm_dsb(x) __atomic_thread_fence(__ATOMIC_SEQ_CST)\n')
            vm = src/'NativeAdrenoVm.cpp'
            body = vm.read_text()
            start = body.index('IOReturn NativeAdrenoVm::reassertWriteCombined(')
            end = body.index('\n}', start)
            body = body[:start]+replace_one(body[start:end], 'const Mapping &m=mappings_[i];',
                                            '++slotsVisited;const Mapping &m=mappings_[i];')+body[end:]
            vm.write_text(body)
            smmu = src/'NativeAdrenoSmmuMemory.cpp'
            smmu.write_text(replace_one(smmu.read_text(), '__asm__ volatile("dsb st":::"memory");',
                                        '__atomic_thread_fence(__ATOMIC_RELEASE);'))
            test = (src/'tests/test_vm.cpp').read_text()
            test = test[:test.index('int main()')]+BODY+test[test.index('/* Physical-page maintenance'):]
            test = replace_one(test,'return spans && count && reset?kIOReturnSuccess:kIOReturnBadArgument;',
                               'CHECK(spans && count && reset);++refreshed;if(injectFailure)return kIOReturnIOError;'
                               '++*reset;return kIOReturnSuccess;')
            (src/'walk.cpp').write_text(test)
            cc, cxx = os.getenv('CC','cc'), os.getenv('CXX','c++')
            flags = ['-O1','-g','-UNDEBUG','-I',str(kit)]
            # The register peer supplies all MMIO hooks on the host.
            cores = sorted(p for p in kit.glob('ArmSmmu4K*.c') if p.name != 'ArmSmmu4KMmio.c')
            subprocess.run([cc,'-std=c11',*flags,'-c',*cores],
                           cwd=src,check=True,timeout=70)
            exe = src/'test'
            subprocess.run([cxx,'-std=c++17',*flags,*shlex.split(os.getenv('CXXFLAGS','')),
                            '-I.', '-Itests','-I',str(ROOT/'package/gpu'),'-include','cstdio','-include',str(fixture),
                            '-DNX769J_RESIDENT_IO=1','-DNX769J_GPU_WAIT_RESULTS=1','-DNX769J_GPU_BO_PREFIX=1',
                            'NativeAdrenoMemory.cpp','NativeAdrenoVm.cpp','NativeAdrenoSmmuMemory.cpp',
                            'tests/HostKernelHooks.cpp','walk.cpp',*sorted(src.glob('ArmSmmu4K*.o')),
                            '-o',exe],cwd=src,check=True,timeout=70)
            subprocess.run([exe],cwd=src,check=True,timeout=15)


if __name__ == '__main__':
    unittest.main()
