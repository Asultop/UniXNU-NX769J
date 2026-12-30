"""Exercise candidate geometry in memory and reject it in device builds."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CXX = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
SOURCE = ROOT / 'package/tests/Nx769jHfsGeometry.cpp'
NON_FIXTURE = ([], ['-DKERNEL=1', '-DNX_HFS_HOST_GEOMETRY=1'],
               ['-ffreestanding', '-DNX_HFS_HOST_GEOMETRY=1'])


def compile_probe(flags, probe):
    return subprocess.run([CXX, '-std=c++17', '-fsyntax-only', *flags,
                           '-I', str(ROOT / 'package/storage'), '-x', 'c++', '-'],
                          input=probe, text=True, capture_output=True)


@unittest.skipUnless(CXX, 'C++17 compiler required')
class HfsGeometry(unittest.TestCase):
    def test_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'geometry.exe'
            subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(SOURCE), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=20)

    def test_candidate_rejected_outside_host_fixture(self):
        for flags in NON_FIXTURE:
            with self.subTest(flags=flags):
                probe = """#include "Nx769jHfsWindow.h"
void test() {
    nx_hfs::Journal journal{};
    auto read=[](uint64_t,uint8_t *) { return false; };
    nx_hfs::checkJournal<4194304>(read,nullptr,0,1,2,journal);
}
"""
                result = compile_probe(flags, probe)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('only the resident HFSX geometry is permitted', result.stderr)

    def test_transfer_excluded_from_device(self):
        probe = """#include "Nx769jOwnerDisk.h"
struct Media {
    bool read(uint64_t,uint32_t,void *);
    bool write(uint64_t,uint32_t,void *);
};
struct Buffer {
    uint64_t read(uint64_t,void *,uint64_t);
    uint64_t copy(uint64_t,void *,uint64_t);
};
uint64_t test(Media &disk,Buffer &buf,uint8_t *stage) {
    return nx_owner::transfer(disk,buf,false,0,4096,stage);
}
"""
        for flags in NON_FIXTURE:
            with self.subTest(flags=flags):
                normal = compile_probe(flags, probe)
                self.assertEqual(normal.returncode, 0, normal.stderr)
                widened = compile_probe(flags, probe.replace(
                    'nx_owner::transfer(', 'nx_owner::detail::transferBounded<4194304>('))
                self.assertNotEqual(widened.returncode, 0)
                self.assertIn('only the existing OwnerData transfer is permitted', widened.stderr)
                host = compile_probe(flags, '#include "Nx769jHfsHostTransfer.h"\n')
                self.assertNotEqual(host.returncode, 0)
                self.assertIn('HFSX migration simulation is host-only', host.stderr)


if __name__ == '__main__':
    unittest.main()
