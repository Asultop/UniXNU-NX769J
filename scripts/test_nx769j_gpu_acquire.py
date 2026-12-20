"""Run the pinned VM completion loop against cache ownership test doubles."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class CompletionTests(unittest.TestCase):
    def test_retire_writable_system_and_imported_buffers(self):
        source = os.environ.get('NX769J_ADRENO_VM')
        if not source:
            self.skipTest('set NX769J_ADRENO_VM to the staged NativeAdrenoVm.cpp')
        cpp = Path(source).read_text()
        start = cpp.index('IOReturn NativeAdrenoVm::acquireImported()')
        body = cpp[start:cpp.index('\n}', start) + 2]
        harness = r"""
#include "Nx769jGpuCoherence.h"
#include <cassert>
#include <cstddef>
using IOReturn = int;
constexpr int kIOReturnSuccess=0, kIOReturnNotReady=1, ArmSmmu4KIoError=2;
constexpr unsigned ArmSmmu4KWrite=2, NativeAdrenoPhaseComplete=3;
unsigned native_adreno_coherent_skips[4]{};
struct Buffer {
    bool imp=false, sys=false, wc=false;
    int imports=0, cleans=0, error=0;
    bool system() const { return sys; }
    bool imported() const { return imp; }
    bool writeCombined() const { return wc; }
    bool ownerUncached() const { return wc; }
    size_t bytes() const { return 8192; }
    int acquireDeviceWrites(size_t off,size_t n,unsigned phase) {
        assert(imp && !off && n==bytes() && phase==3);
        ++imports;
        return error;
    }
    int publishForDevice(size_t off,size_t n,bool write,bool force,unsigned phase) {
        assert(sys && !wc && !off && n==bytes() && write && !force && phase==3);
        ++cleans;
        return error;
    }
};
struct NativeAdrenoVm {
    struct Mapping { Buffer *memory; unsigned permissions, writeback, shareability=3; };
    bool attached_=true, poisoned_=false;
    Mapping mappings_[8]{};
    size_t high_=8;
    bool coherentMapping(const Mapping &m) const { return nx769j_coherence::skip(m,1); }
    IOReturn fail(int status) { return status; }
    IOReturn acquireImported();
};
""" + body + r"""
int main() {
    NativeAdrenoVm vm;
    Buffer sys{false,true}, imp{true}, wc{false,true,true}, kernel{}, ro{false,true}, coherent{false,true};
    vm.mappings_[0]={&sys,3,0};
    vm.mappings_[1]={&imp,3,0};
    vm.mappings_[2]={&wc,3,0};
    vm.mappings_[3]={&kernel,3,0};
    vm.mappings_[4]={&ro,1,0};
    vm.mappings_[5]={&coherent,1,1};
    assert(vm.coherentMapping(vm.mappings_[5]));
    assert(vm.acquireImported()==0 && imp.imports==1 && sys.cleans==1);
    assert(!wc.cleans && !kernel.cleans && !ro.cleans && !coherent.cleans);
    // WB alone must not exempt GPU writes or any imported mapping.
    vm.mappings_[5].permissions=3;
    vm.mappings_[1].writeback=1;
    assert(!vm.coherentMapping(vm.mappings_[5]) && !vm.coherentMapping(vm.mappings_[1]));
    assert(vm.acquireImported()==0 && coherent.cleans==1 && imp.imports==2);
    assert(!native_adreno_coherent_skips[3]);
    sys.error=1;
    assert(vm.acquireImported()==ArmSmmu4KIoError);
    vm.poisoned_=true;
    assert(vm.acquireImported()==kIOReturnNotReady);
}
"""
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / 'retire.exe'
            subprocess.run([shutil.which('clang++') or shutil.which('g++') or 'c++', '-std=c++17', '-Wall',
                            '-Werror', '-I', str(Path(__file__).resolve().parents[1] / 'package/gpu'),
                            '-x', 'c++', '-', '-o', exe],
                           input=harness, text=True, check=True)
            subprocess.run([exe], check=True, cwd=work)


if __name__ == '__main__':
    unittest.main()
