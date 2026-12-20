"""Exercise the production wait-result classification without an Apple SDK."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WaitResults(unittest.TestCase):
    def test_a750_recovery_order_and_refusals(self):
        compiler = shutil.which('clang++') or shutil.which('c++')
        if not compiler:
            self.skipTest('C++ compiler is unavailable')
        source = r'''
#include "Nx769jGpuRecovery.h"
#include <cassert>
using nx769j_gpu::restartSteps;
struct Io {
    unsigned fail = 0, last = 0, polls = 0, checks = 0;
    unsigned blocked = 0, badRead = 0;
    int read(unsigned reg, uint32_t *v) {
        if (reg == badRead) return 1;
        assert(reg == 0x23b10 || reg == 0x1f8d0 || reg == 0x23b13);
        if (reg == 0x23b10) ++checks;
        *v = (blocked == reg || (reg == 0x1f8d0 &&
              ((fail == 1 && checks == 1) || (fail == 3 && checks == 2)))) ? 1 : 0;
        return 0;
    }
    void delay() { ++polls; }
    bool step(unsigned previous, unsigned n) {
        assert(last == previous);
        last = n;
        return n != fail;
    }
    bool halt() { return step(0,2); }
    bool reset() { assert(checks == 2); return step(2,4); }
    bool configure() { assert(checks == 3); return step(4,5); }
    bool restartRing() { return step(5,6); }
    bool startCp() { return step(6,7); }
    bool restoreMode() { return step(7,8); }
};
int main() {
    Io ok;
    assert(!restartSteps(ok) && ok.last == 8);
    for (unsigned fail = 1; fail <= 8; ++fail) {
        Io io;
        io.fail = fail;
        assert(restartSteps(io) == fail && io.last <= fail);
    }
    unsigned regs[] = {0x1f8d0,0x23b13,0x23b10};
    for (unsigned reg : regs) {
        Io io;
        io.blocked = reg;
        assert(restartSteps(io) == 1 && io.last == 0);
        assert(io.polls == (reg == 0x23b10 ? 100u : 0u));
        io = {};
        io.badRead = reg;
        assert(restartSteps(io) == 1 && io.last == 0);
    }
}
'''
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / 'recover.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Werror', '-I', ROOT / 'package/gpu',
                            '-x', 'c++', '-', '-o', binary], input=source, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_pending_poll_and_expired_request_are_distinct(self):
        patch = (ROOT / 'patches/drivers/Adreno740/nx769j-ios27-wait-results.patch').read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        begin = added.index('static unsigned nx769j_note_wait_result(')
        body = added[begin:added.index('\n}', begin) + 2]
        source = '''
#include <cassert>
#include <cstdint>
using IOReturn = int;
constexpr int kIOReturnSuccess=0, kIOReturnTimeout=1;
volatile uint32_t nx769j_adreno_wait_outcome[5]{};
''' + body + '''
int main() {
    assert(nx769j_note_wait_result(0,0,0)==1);
    assert(nx769j_note_wait_result(1,0,100)==2);
    assert(nx769j_note_wait_result(1,1000,1000)==3);
    assert(nx769j_note_wait_result(1,1000,999)==4);
    assert(nx769j_note_wait_result(2,1000,100)==4);
    assert(nx769j_adreno_wait_outcome[0]==5);
    assert(nx769j_adreno_wait_outcome[1]==1);
    assert(nx769j_adreno_wait_outcome[2]==1);
    assert(nx769j_adreno_wait_outcome[3]==1);
    assert(nx769j_adreno_wait_outcome[4]==2);
}
'''
        compiler = shutil.which('clang++') or shutil.which('c++')
        if not compiler:
            self.skipTest('C++ compiler is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / 'wait-results.exe'
            subprocess.run([compiler, '-std=c++17', '-Werror', '-x', 'c++', '-', '-o', str(binary)],
                           input=source, text=True, check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
