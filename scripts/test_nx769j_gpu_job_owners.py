"""Check the fixed job owner and outcome counters without a GPU."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


INCLUDE = Path(__file__).resolve().parents[1] / 'package/gpu'
CXX = next((path for cmd in ('c++', 'g++', 'clang++') if (path := shutil.which(cmd))), None)
FIXTURE = r'''
#include "GpuJobOwners.h"
#include <cassert>

int main()
{
    using nx769j_gpu::GpuJobOwners;
    GpuJobOwners owners;
    const auto springboard = GpuJobOwners::classify("SpringBoard");
    const auto backboardd = GpuJobOwners::classify("backboardd");
    const auto vktest = GpuJobOwners::classify("vktest");
    const auto mtltest = GpuJobOwners::classify("mtltest");
    assert(springboard == GpuJobOwners::SpringBoard && backboardd == GpuJobOwners::Backboardd);
    assert(vktest == GpuJobOwners::VkTest && mtltest == GpuJobOwners::MtlTest);
    for (const char *unknown : {"", "backboard", "backboardd-debug", "unknown"})
        assert(GpuJobOwners::classify(unknown) == GpuJobOwners::Count);

    owners.property(backboardd, false);
    owners.property(backboardd, true);
    owners.property(GpuJobOwners::Count, false);
    owners.driverReturn(backboardd, 1, 0xe00002c7, false);
    owners.driverReturn(backboardd, 0x4147, 0, false);
    owners.driverReturn(backboardd, 0x4147, 0xe00002d5, false);
    owners.driverReturn(mtltest, 0x4147, 0, true);
    owners.driverReturn(GpuJobOwners::Count, 0x4147, 0, true);
    const auto client = owners.discovery(backboardd);
    assert(client.nameReads == 1 && client.classReads == 1);
    assert(client.pluginRequests == 2 && !client.pluginCreated && client.lastPluginStatus == 0xe00002d5);
    assert(client.otherRequests == 1 && client.lastOtherType == 1);
    assert(owners.discovery(mtltest).pluginCreated == 1);
    assert(!owners.discovery(springboard).pluginRequests);
    assert(!owners.read(mtltest, GpuJobOwners::Submitted).count);

    owners.note(GpuJobOwners::Count, GpuJobOwners::Submitted, 3, 20);
    owners.note(backboardd, GpuJobOwners::Submitted, 55, 0); // no accepted fence
    owners.note(backboardd, GpuJobOwners::Submitted, 0, 20); // no process
    const auto absent = owners.read(backboardd, GpuJobOwners::Submitted);
    assert(!absent.count && !absent.pid && !absent.fence);

    owners.note(springboard, GpuJobOwners::Submitted, 71, 23);
    owners.note(springboard, GpuJobOwners::Dropped, 71, 23);
    owners.note(mtltest, GpuJobOwners::Submitted, 81, 24);
    owners.note(mtltest, GpuJobOwners::Retired, 81, 24);
    for (unsigned i = 0; i < 64; ++i) {
        owners.note(vktest, GpuJobOwners::Submitted, 100+i, 25+i);
        owners.note(vktest, GpuJobOwners::Retired, 100+i, 25+i);
    }
    const auto dropped = owners.read(springboard, GpuJobOwners::Dropped);
    assert(dropped.count == 1 && dropped.pid == 71 && dropped.fence == 23);
    assert(owners.read(springboard, GpuJobOwners::Retired).count == 0);
    assert(owners.read(mtltest, GpuJobOwners::Retired).count == 1);
    const auto last = owners.read(vktest, GpuJobOwners::Retired);
    assert(last.count == 64 && last.pid == 163 && last.fence == 88);
}
'''


class JobOwners(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_ownership_and_outcome(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'owners.cpp'
            source.write_text('#include <initializer_list>\n' + FIXTURE, encoding='ascii')
            exe = Path(temp) / 'owners.exe'
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(INCLUDE),
                            str(source), '-o', str(exe)], check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
