"""Exercise the production wait-result classification without an Apple SDK."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WaitResults(unittest.TestCase):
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
