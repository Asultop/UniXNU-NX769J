"""Exercise the R68 texture intervals and whole-surface Metal blit rules."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/nativemetal/ios27/0024-ios27-blit-api.patch"
ADDED = "\n".join(s[1:] for s in PATCH.read_text(encoding="utf-8").splitlines()
                  if s.startswith("+") and not s.startswith("+++"))
HELPERS = ADDED[ADDED.index("static bool nx_layer_interval"):
                ADDED.index("// End NX769J Metal image intervals.")]
CASES = r"""
#include <cassert>
#include <cstdint>
#include <algorithm>
#include <initializer_list>
@HELPERS@

static uint64_t mip(uint64_t n, unsigned level) {
    while (level-- && n > 1) n /= 2;
    return n;
}

static void verify_mips() {
    // NPOT, mip-limited, volumetric, rectangular, array and cube cases.
    for (uint64_t x : {1u, 3u, 6u, 64u, 1116u}) {
        for (uint64_t y : {1u, 5u, 2480u}) {
            for (uint64_t z : {1u, 17u}) {
                for (uint64_t otherX : {1u, 3u, 32u, 558u, 1116u}) {
                    for (uint64_t otherY : {1u, 2u, 1240u, 2480u}) {
                        for (uint64_t otherZ : {1u, 8u, 17u}) {
                            NxMipShape a{x,y,z,5,12,1,80}, b{otherX,otherY,otherZ,4,6,1,80};
                            uint64_t source = 99, dest = 99;
                            const bool got = a.align(b, source, dest);
                            bool possible = false;
                            for (unsigned i = 0; i < a.levels; ++i)
                                for (unsigned j = 0; j < b.levels; ++j)
                                    possible |= (!i || !j) && mip(x,i) == mip(otherX,j) &&
                                        mip(y,i) == mip(otherY,j) && mip(z,i) == mip(otherZ,j);
                            assert(got == possible);
                            if (!got) continue;
                            assert((!source || !dest) && source < a.levels && dest < b.levels);
                            const auto levels = std::min(a.levels-source, b.levels-dest);
                            for (unsigned i = 0; i < levels; ++i)
                                assert(a.matches(source+i, b, dest+i));
                            assert(a.fits(source, levels, 6, 6) && b.fits(dest, levels, 0, 6));
                            assert(!b.fits(dest, levels, 1, 6));
                        }
                    }
                }
            }
        }
    }
    NxMipShape a{1116,2480,1,12,1,1,115}, b{279,620,1,4,1,1,115};
    uint64_t s, d;
    assert(a.align(b,s,d) && s == 2 && d == 0);
    assert(b.align(a,s,d) && s == 0 && d == 2);
    b.format = 80;
    assert(!a.align(b,s,d));
    b.format = 115; b.samples = 4;
    assert(!a.align(b,s,d));
    b.samples = 1; b.h = 619;
    assert(!a.align(b,s,d));
    b.h = 620; a.levels = 2;
    assert(!a.align(b,s,d));
    assert(!a.fits(1, UINT64_MAX, 0, 1));
    assert(!a.fits(0, 1, UINT64_MAX, 1));
    assert(!a.fits(0, 1, 0, UINT64_MAX));
    assert(!a.fits(0, 0, 0, 1));
    assert(!a.fits(0, 1, 0, 0));
    assert(NxMipShape::extent(UINT64_MAX, 64) == 1);
    a.levels = UINT64_MAX;
    assert(!a.fits(0, 1, 0, 1) && !a.align(b,s,d));
}

static void verify_layers() {
    // Independently compare every view with the interval of its parent.
    for (uint64_t total=1; total<=24; ++total) {
        for (uint64_t tail : {1u, 175u, 4096u}) {
            const uint64_t size = (total-1)*4096 + tail;
            for (uint64_t first=0; first<=total; ++first)
                for (uint64_t count=0; count<=total+1; ++count) {
                    uint64_t off=0, len=0;
                    bool ok = nx_layer_interval(size,4096,total,first,count,off,len);
                    assert(ok == (count && first+count <= total));
                    if (!ok) continue;
                    assert(off == first*4096 && len == std::min(count*4096,size-off));
                    for (uint64_t index=0; index<count; ++index) {
                        uint64_t sub = UINT64_MAX, span = UINT64_MAX;
                        assert(nx_layer_interval(len,4096,count,index,1,sub,span));
                        assert(off+sub == (first+index)*4096);
                        assert(span == ((first+index+1 == total) ? tail : 4096));
                    }
                }
        }
    }
    uint64_t off, bytes;
    assert(!nx_layer_interval(4096,4096,2,0,1,off,bytes));
    assert(!nx_layer_interval(100,0,1,0,1,off,bytes));
    assert(!nx_layer_interval(UINT64_MAX,4096,UINT64_MAX,1,1,off,bytes));
    assert(!nx_layer_interval(8192,4096,2,1,UINT64_MAX,off,bytes));
    assert(nx_layer_interval(UINT64_MAX,UINT64_MAX-1,2,1,1,off,bytes));
    assert(off == UINT64_MAX-1 && bytes == 1);
}

static void verify_bc() {
    // A 13x7 BC3 level has two block rows, followed by a smaller level.
    // The second level must retain its original sentinel bytes.
    uint8_t src[256] = {}, dst[256] = {};
    std::fill_n(src, 256, 0x9c);
    std::fill_n(dst, 256, 0x45);
    uint64_t n = nx_bc_copy_bytes(64, 2, 64, 128, 128);
    assert(n == 128);
    std::copy_n(src, n, dst);
    for (unsigned i=0; i<256; ++i) assert(dst[i] == (i < 128 ? 0x9c : 0x45));
    assert(nx_bc_copy_bytes(64, 2, 32, 128, 96) == 96);
    assert(!nx_bc_copy_bytes(64, 2, 32, 95, 128));
    assert(!nx_bc_copy_bytes(64, 2, 32, 128, 95));
    assert(!nx_bc_copy_bytes(64, 0, 32, 128, 128));
    assert(!nx_bc_copy_bytes(0, 2, 32, 128, 128));
    assert(!nx_bc_copy_bytes(64, UINT64_MAX, 32, UINT64_MAX, UINT64_MAX));
}

int main() { verify_mips(); verify_layers(); verify_bc(); }
"""


class TextureBlitAPI(unittest.TestCase):
    def test_geometry_and_mip_selection(self):
        compiler = shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / "fixture.cpp", Path(tmp) / "fixture.exe"
            src.write_text(CASES.replace("@HELPERS@", HELPERS), encoding="utf-8")
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
                            str(src), "-o", str(exe)], check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_blit_and_view_call_sites(self):
        self.assertIn("if (!src.align(dst, sourceLevel, destinationLevel))", ADDED)
        self.assertIn("sourceSlice:0 sourceLevel:sourceLevel", ADDED)
        self.assertIn("destinationSlice:0 destinationLevel:destinationLevel", ADDED)
        self.assertIn("!dst.fits(destinationLevel, levelCount, destinationSlice, sliceCount)", ADDED)
        self.assertIn("nx_layer_interval(_res.size_bytes", ADDED)
        self.assertIn("nx_layer_interval(parentRes.size_bytes", ADDED)
        self.assertIn("bufferDelta = sliceRange.location * _bufShadowSrcSliceStride", ADDED)
        self.assertIn("view->_bufShadowDstSliceStride = _bufShadowDstSliceStride", ADDED)
        self.assertIn("if (![self isShareable]) return nil;", ADDED)
        self.assertIn("return cur == self ? nil : cur;", ADDED)
        self.assertIn("if (!_parentBuffer) return 0;", ADDED)
        self.assertIn("if (isMsaaOrDsCopy && !linearBC", ADDED)
        self.assertIn("if (isFullLevel0Slice0 && !linearBC", ADDED)
        self.assertIn("d->_res.token_kind, d->_res.token_flags, dstBase, size", ADDED)

    @unittest.skipUnless(os.environ.get("NX769J_R65_OBJC"), "requires patched R65 NativeMetal source")
    def test_applies_to_r65(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
            dest.parent.mkdir(parents=True)
            shutil.copyfile(os.environ["NX769J_R65_OBJC"], dest)
            subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
