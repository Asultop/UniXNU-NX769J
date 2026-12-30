"""Check NativeMetal's optional backboardd counters, packet ABI and patch replay."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT/'patches/nativemetal/ios27/main-24d15979'
COST = PATCHES/'0009-nx769j-frame-cost.patch'
REV = '24d15979cf470f90b312c2c5db42f41a80638e0b'
OBJC = Path('objc/NativeAdrenoMetalV2')
BASE = {
    'NativeAdrenoMetalV2.mm': 'b4195d215767fa0b86f8b3a4e9355d1e9332b59803fb48647d260f5701eeb740',
    'NativeGopScanout.h': '2e4402dbc590cec1283fd3da67a9383304b58f054f8aed1c047db531aa5b8f52',
}
CXX = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')


def apply(directory, patch, strict=False):
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(directory.parent))
    subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index',
                    '--whitespace=' + ('error' if strict else 'nowarn'), '-'],
                   input=patch.read_bytes().replace(b'\r\n', b'\n'), cwd=directory, env=env, check=True)


def header():
    data = COST.read_text(encoding='utf-8')
    hunk = data.split('+++ b/objc/NativeAdrenoMetalV2/NxFrameCost.h\n', 1)[1].split('\n--- ', 1)[0]
    return ''.join(line[1:] + '\n' for line in hunk.splitlines()[1:] if line.startswith('+'))


HOST = r"""
#include <cassert>
#include <cstring>
#include <thread>
#include <cstdint>
#include <cstddef>
static const char *process;
static uint64_t nanos = 100;
static unsigned clockCalls;
static uint64_t nm_v2_uptime_ns() { ++clockCalls; return nanos; }
#define getprogname() process
#include "NxFrameCost.h"
using namespace nx_frame_cost;
struct Mock {
    unsigned packets = 0;
    Report last{};
    unsigned invoke(uint32_t op, const void *data, size_t n, void *out, size_t size) {
        assert(op == 0x7001 && n == 48 && !out && !size);
        memcpy(&last, data, n);
        assert(last.magic == 0x4e584331u);
        ++packets;
        return 0xe00002c2u; // An older kernel need not understand this report.
    }
};
static_assert(offsetof(Report, sequence)==0 && offsetof(Report, magic)==8 &&
              offsetof(Report, metrics)==12 && sizeof(Report)==48);
int main(int argc, char **argv) {
    assert(argc == 3);
    process = strcmp(argv[1], "-") ? argv[1] : nullptr;
    Reporter r;
    Mock channel;
    count(AirQueries);
    compiled(10, 1350);
    compiled(5000, 4999);
    compiled(20, 680);
    { Scope a(CompilerLockNs); nanos += 3100; }
    { Scope a(QueueDrainNs); nanos += 4000; }
    { Scope a(ScheduledNs); nanos += 5000; }
    { Scope a(ShadowNs); nanos += 6000; }
    { Scope a(WriterDrainNs); nanos += 7000; }
    count(WriterTimeouts);
    r.sample(channel, 0, 1);
    assert(!channel.packets);
    r.sample(channel, UINT64_C(0x100000002), 1000);
    if (argv[2][0]=='0') {
        assert(!enabled() && !channel.packets && !clockCalls);
        for (const auto &n : totals) assert(!n.load());
        return 0;
    }
    assert(enabled() && channel.packets==1 && channel.last.sequence==UINT64_C(0x100000002));
    const uint32_t expected[9] = {1,3,2,3,4,5,6,7,1};
    assert(!memcmp(channel.last.metrics, expected, sizeof(expected)));
    for (unsigned i=2;i<=31;i++) r.sample(channel,i,1000*i);
    assert(channel.packets==1);
    r.sample(channel,32,32000);
    r.sample(channel,33,64000);
    assert(channel.packets==2 && channel.last.sequence==32);
    r.sample(channel,34,96001);
    assert(channel.packets==3 && channel.last.sequence==34);
    compiled(3000,4000);
    r.sample(channel,35,97000);
    count(WriterTimeouts);
    r.sample(channel,36,98000);
    assert(channel.packets==5 && channel.last.metrics[8]==2);
    totals[CompileNs].store((UINT64_C(1)<<32)*1000+999);
    totals[WriterTimeouts].store(UINT64_C(1)<<32);
    r.sample(channel,37,99000);
    assert(channel.packets==6 && channel.last.metrics[2]==0 && channel.last.metrics[8]==0);
    auto writer=[]{
        for (unsigned i=0;i<10000;i++) { count(AirQueries); compiled(100,1100); }
    };
    std::thread a(writer), b(writer), c(writer);
    for(unsigned i=0;i<500;i++) r.sample(channel,38+i,100000+i);
    a.join();b.join();c.join();
    r.sample(channel,600,200000);
    assert(channel.last.metrics[0]==30001 && channel.last.metrics[1]==30004 &&
           channel.last.metrics[2]==30000);
}
"""


class FrameCost(unittest.TestCase):
    def test_diagnostic_only(self):
        text = COST.read_text(encoding='utf-8')
        additions = '\n'.join(s[1:] for s in text.splitlines() if s.startswith('+'))
        for banned in ('printf(', 'NSLog(', 'os_log(', 'setenv(', 'waitUntilDate:', 'dispatch_async',
                       'nm_v2_wait_fence(', 'completionStatus(', 'c.complete(', '@catch', 'throw '):
            self.assertNotIn(banned, additions)
        self.assertEqual(additions.count('nx_frame_cost::compiled('), 2)
        self.assertEqual(additions.count('nx_frame_cost::finish(nx_frame_cost::CompilerLockNs'), 2)
        self.assertEqual(additions.count('nx_frame_cost::Scope nxShadowWait'), 10)
        self.assertIn('if (!result && !diagnostic) frameCost.sample(c, s.sequence, began);', additions)
        self.assertIn('uint64_t body[6]', additions)

    @unittest.skipUnless(CXX, 'C++17 compiler needed')
    def test_header_and_reporting(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/'NxFrameCost.h').write_text(header(), encoding='utf-8')
            source, exe = work/'cost.cpp', work/'cost.exe'
            source.write_text(HOST, encoding='ascii')
            for iphone, host in ((1, 0), (1, 1), (0, 0)):
                flags = [f'-DTARGET_OS_IPHONE={iphone}']
                if host:
                    flags.append('-DNM_V2_HOST_TEST=1')
                subprocess.run([CXX, '-std=c++17', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror',
                                *flags, source, '-o', exe], check=True)
                for proc in ('backboardd', 'backboardd-helper', 'WindowServer', 'SpringBoard', '-'):
                    with self.subTest(iphone=iphone, host=host, proc=proc):
                        active = iphone and not host and proc == 'backboardd'
                        subprocess.run([exe, proc, str(int(active))], check=True, timeout=10)

    def test_pinned_replay(self):
        repos = [os.getenv('NX769J_METAL_SOURCE'), ROOT/'out/r245-metal-shadow/NativeMetal',
                 ROOT/'.cache/nativemetal-ios27/nativemetal']
        repo = next((Path(p) for p in repos if p and (Path(p)/'.git').exists()), None)
        if not repo:
            self.skipTest('set NX769J_METAL_SOURCE to the local NativeMetal checkout')
        series = [next(PATCHES.glob(f'{i:04}-*.patch')) for i in range(1, 9)]
        paths = {name for patch in series for name in re.findall(
            r'^--- a/([^\s]+)$', patch.read_text(encoding='utf-8'), re.MULTILINE)}
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for path in sorted(paths):
                dest = work/path
                self.assertTrue(dest.resolve().is_relative_to(work.resolve()))
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(subprocess.check_output(['git', '-C', repo, 'show', REV+':'+path]))
            for patch in series:
                apply(work, patch)
            folder = work/OBJC
            for name, digest in BASE.items():
                self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(), digest)
            apply(work, COST, strict=True)
            self.assertEqual((folder/'NxFrameCost.h').read_text(), header())
            mm = (folder/'NativeAdrenoMetalV2.mm').read_text(encoding='utf-8')
            worker = (folder/'NativeGopScanout.h').read_text(encoding='utf-8')
            self.assertEqual(mm.count('[_shadowCond wait];'), 10)
            self.assertEqual(mm.count('ast = nm_air_compile('), 2)
            self.assertIn('const BOOL woke = [_queueCond waitUntilDate:limit];', mm)
            self.assertIn('if (!woke) {\n                nx_frame_cost::count(nx_frame_cost::WriterTimeouts);', mm)
            self.assertIn('8 + size, out, length ? &actual : nullptr', worker)
            self.assertLess(worker.index('const uint32_t diagnostic = c.invoke'), worker.index('frameCost.sample('))
            self.assertLess(worker.index('frameCost.sample('), worker.index('status = c.complete(s.sequence'))


if __name__ == '__main__':
    unittest.main()
