"""Exercise the resident shadow disk against a read-only deterministic base."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = r"""
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <vector>
#include <utility>

static int calls, fail_at;
static size_t live;
static void *IOMallocData(size_t n) {
    if (++calls == fail_at) return nullptr;
    auto *p = std::malloc(n);
    assert(p);
    live += n;
    return std::memset(p, 0xa5, n);
}
static void IOFreeData(void *p, size_t n) {
    assert(p && n <= live);
    live -= n;
    std::free(p);
}
#include "Nx769jHfsShadow.h"
using nx_shadow::Disk;
using Run = std::pair<uint64_t,uint32_t>;
static constexpr uint64_t B = 4096;
static_assert(sizeof(Disk) < 128, "keep the page table out of BSS");
static_assert(Disk::Limit == (1ULL<<30), "one GiB ceiling");

int main() {
    std::vector<Run> runs;
    auto base = [&](uint64_t b, uint32_t n, void *p) {
        assert(n && b < NX_HFS_BLOCKS && n <= NX_HFS_BLOCKS - b);
        runs.emplace_back(b,n);
        for (unsigned i=0; i<n; ++i)
            std::memset(static_cast<uint8_t *>(p)+i*B, int((b+i)%251), B);
        return true;
    };
    uint8_t src[8*B], dst[12*B];
    for (unsigned i=0; i<8; ++i) std::memset(src+i*B, 200+i, B);
    Disk d;
    assert(d.init());
    assert(d.write(1023, 3, src) && d.write(1028, 1, src+3*B));
    assert(d.write(1024, 1, src+4*B));
    assert(d.read(1020, 12, dst, base));
    assert((runs == std::vector<Run>{{1020,3},{1026,2},{1029,3}}));
    const int expect[] = {16,17,18,200,204,202,22,23,203,25,26,27};
    for (unsigned i=0; i<sizeof(dst); ++i) assert(dst[i] == expect[i/B]);
    assert(d.read_blocks == 12 && d.written_blocks == 5 && d.dirty_blocks == 4);
    assert(d.base_blocks == 8 && d.allocated_bytes == live);
    runs.clear();
    for (uint64_t b : {0ULL, NX_HFS_BLOCKS-8}) {
        assert(d.write(b, 8, src));
        assert(d.read(b, 8, dst, base) && !std::memcmp(src, dst, sizeof(src)));
    }
    assert(runs.empty());
    d.destroy();
    d.destroy();
    assert(!live && !d.init() && !d.read(0,1,dst,base));

    for (int which=0; which<10; ++which) {
        Disk disk;
        assert(disk.init());
        bool ok = true;
        switch(which) {
        case 0: ok = disk.read(UINT64_MAX, 1, dst, base); break;
        case 1: ok = disk.write(NX_HFS_BLOCKS-1, 2, src); break;
        case 2: ok = disk.read(NX_HFS_BLOCKS, 1, dst, base); break;
        case 3: ok = disk.write(0, UINT32_MAX, src); break;
        case 4: ok = disk.write(0, 0, src); break;
        case 5: ok = disk.read(0, 1, nullptr, base); break;
        case 6: ok = disk.write(0, 1, nullptr); break;
        case 7: ok = disk.init(); break;
        case 8: ok = disk.read(0, 0, dst, base); break;
        case 9: ok = disk.read(0, 1, dst, [](uint64_t,uint32_t,void*) {return false;}); break;
        }
        assert(!ok && disk.failed && !disk.read(1,1,dst,base) && !disk.write(0,1,src));
        assert(!disk.read_blocks && !disk.written_blocks && runs.empty());
        disk.destroy();
        assert(!live);
    }
    // Fail each allocation across a directory boundary, including the last
    // slab. A rejected request must never publish a partial write.
    for (int i=1; i<=5; ++i) {
        calls = 0;
        fail_at = i;
        Disk disk;
        assert(!(disk.init() && disk.write(1023, 5, src)));
        assert(disk.failed && !disk.dirty_blocks && !disk.written_blocks);
        assert(!disk.read(0,1,dst,base) && runs.empty());
        disk.destroy();
        assert(!live);
    }
    fail_at = 0;
    Disk cap;
    assert(cap.init() && cap.write(0,4,src));
    // Simulate the other slabs already charged without allocating a GiB.
    cap.allocated_bytes = Disk::Limit - 4*B;
    assert(cap.write(4,1,src) && cap.allocated_bytes == Disk::Limit);
    assert(cap.write(5,3,src) && cap.dirty_blocks == 8);
    int before = calls;
    assert(!cap.write(8,1,src) && cap.frozen && !cap.failed && calls == before);
    assert(!cap.write(0,1,src+B) && !cap.availableBlocks());
    assert(cap.read(0,1,dst,base) && !std::memcmp(src,dst,B));
    assert(cap.read(8,1,dst,base) && dst[0] == 8);
    assert(!cap.read(9,1,dst,[](uint64_t,uint32_t,void*) {return false;}));
    assert(cap.failed && !cap.read(0,1,dst,base));
    cap.destroy();
    assert(!live);

    // Count both page tables across a directory boundary. The rejected
    // reservation must not publish or allocate the prefix.
    for (unsigned shortfall : {0u,1u}) {
        Disk edge;
        assert(edge.init());
        edge.allocated_bytes = Disk::Limit - (4*B+2*B) + shortfall;
        before = calls;
        assert(edge.reserve(1023,2) == !shortfall);
        assert(!edge.failed && edge.frozen == bool(shortfall));
        assert(calls == before + (shortfall ? 0 : 3));
        assert(!edge.written_blocks && !edge.dirty_blocks);
        if (!shortfall) {
            assert(edge.remaining() == 0 && edge.write(1023,2,src));
            assert(calls == before + 3);
        }
        edge.destroy();
        assert(!live);
    }

    // Reserve a real-sized journal. Replay still sees the base until
    // each log block is first overwritten. The log survives budget pressure.
    Disk log;
    assert(log.init() && log.availableBlocks()*B > (930ULL<<20));
    auto initial = log.availableBlocks();
    assert(log.prime({25,26,2048,4096,true}));
    assert(!log.dirty_blocks && !log.written_blocks && log.allocated_bytes == live);
    assert(log.availableBlocks() == initial - 2051);
    assert(log.read(26,1,dst,base) && dst[0] == 26);
    log.allocated_bytes = Disk::Limit;
    assert(!log.availableBlocks());
    before = calls;
    for (uint64_t page : {0ULL,25ULL,26ULL,2073ULL,NX_HFS_BLOCKS-1}) {
        assert(log.write(page,1,src) && log.read(page,1,dst,base));
        assert(!std::memcmp(src,dst,B));
    }
    assert(calls == before && !log.frozen);
    log.destroy();
    assert(!live);

    // Widely separated logical blocks share one slab. The first slot
    // is freed last in directory order. Overwrites retain the same slot.
    Disk scatter;
    assert(scatter.init());
    const uint64_t start = live;
    const uint64_t blocks[] = {NX_HFS_BLOCKS-1, 1024, 512, 0};
    initial = scatter.availableBlocks();
    for (unsigned i=0; i<4; ++i) {
        assert(scatter.write(blocks[i],1,src+i*B));
        assert(scatter.availableBlocks()==initial-i-1);
        assert(scatter.write(blocks[i],1,src+(4+i)*B));
    }
    assert(scatter.dirty_blocks==4 && scatter.written_blocks==8);
    assert(live==start+4*B+4*B && live==scatter.allocated_bytes);
    for (unsigned i=0; i<4; ++i) {
        assert(scatter.read(blocks[i],1,dst,base));
        assert(!std::memcmp(dst,src+(4+i)*B,B));
    }
    scatter.destroy();
    assert(!live);
}
"""


class HfsShadow(unittest.TestCase):
    def test_disk(self):
        compiler = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        self.assertTrue(compiler, 'C++14 compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'shadow.cpp'
            exe = source.with_suffix('.exe' if os.name == 'nt' else '')
            source.write_text(FIXTURE, encoding='utf-8')
            for flags in ([], ['-DNX769J_HFS_16G=1']):
                with self.subTest(flags=flags):
                    subprocess.run([compiler, '-std=c++14', '-Wall', '-Wextra', '-Werror',
                                    '-fno-exceptions', '-fno-rtti', '-I', str(ROOT / 'package/storage'),
                                    *flags, str(source), '-o', str(exe)], check=True)
                    subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
