"""Host checks for the R60 NativeMetal private texture region fast path."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27/0020-ios27-linear-blit.patch"
ADDED = "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                  if line.startswith("+") and not line.startswith("+++"))
HELPER = ADDED[ADDED.index("static bool nx_linear_blit_offset"):].split("\n}", 1)[0] + "\n}"
FIXTURE = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
@HELPER@
int main() {
    uint64_t out = 0;
    constexpr uint64_t n = 8960ull * 2480;
    assert(nx_linear_blit_offset(4096, n, 0, 8960, 1116, 2480, 8, 1, 1108, 2479, 8, &out));
    assert(out == 8960 + 64);
    assert(!nx_linear_blit_offset(4096, n - 33, 0, 8960, 1116, 2480, 8, 1, 1108, 2479, 8, &out));
    assert(!nx_linear_blit_offset(4096, n, 0, 4464, 1116, 2480, 0, 0, 1116, 10, 4, &out));
    assert(!nx_linear_blit_offset(UINT64_MAX - 255, 512, 0, 64, 16, 4, 0, 0, 16, 1, 4, &out));
    assert(!nx_linear_blit_offset(4096, n, UINT64_MAX, 64, 1, 1, 0, 0, 1, 1, 4, &out));
    assert(!nx_linear_blit_offset(4096, n, 0, 64, 16, 4, 0, 0, UINT64_MAX, 1, 4, &out));
    assert(!nx_linear_blit_offset(4096, n, 0, 64, 16, 4, 0, UINT64_MAX, 1, 1, 4, &out));
    assert(!nx_linear_blit_offset(4096, n, 0, 64, 16, 4, 0, 0, 1, 1, 2, &out));
    for (uint64_t bpp : {4, 8}) {
        std::vector<uint8_t> src(8192), dst(8192, 0xa5), expect(dst);
        for (size_t i = 0; i < src.size(); ++i) src[i] = uint8_t(i * 7);
        const uint64_t pitch = 48 * bpp;
        uint64_t srcOff = 0, dstOff = 0;
        assert(nx_linear_blit_offset(0x40000, src.size(), 128, pitch, 44, 12, 16, 2, 11, 7, bpp, &srcOff));
        assert(nx_linear_blit_offset(0x50000, dst.size(), 64, 512, 55, 14, 32, 4, 11, 7, bpp, &dstOff));
        for (unsigned y = 0; y < 7; ++y) {
            memcpy(&dst[dstOff + 512 * y], &src[srcOff + pitch * y], 11 * bpp);
            for (unsigned i = 0; i < 11 * bpp; ++i)
                expect[64 + 512 * (y + 4) + 32 * bpp + i] = src[128 + pitch * (y + 2) + 16 * bpp + i];
        }
        assert(dst == expect);
        for (uint64_t x = 0; x < 49; ++x) {
            for (uint64_t y = 0; y < 16; ++y) {
                for (uint64_t w = 0; w < 49; ++w) {
                    uint64_t addr = UINT64_MAX;
                    bool valid = x + w <= 44 && w && y + 3 <= 12 && !(x * bpp % 64);
                    assert(nx_linear_blit_offset(4096, src.size(), 128, pitch, 44, 12, x, y, w, 3, bpp, &addr) == valid);
                    assert(addr == (valid ? 128 + pitch * y + x * bpp : UINT64_MAX));
                }
            }
        }
    }
}
"""


class LinearBlit(unittest.TestCase):
    def test_bounds_and_padded_rows(self):
        cxx = shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
        self.assertIsNotNone(cxx)
        with tempfile.TemporaryDirectory() as temp:
            src, exe = Path(temp) / "check.cpp", Path(temp) / "check.exe"
            src.write_text(FIXTURE.replace("@HELPER@", HELPER), encoding="utf-8")
            subprocess.run([cxx, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(src), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_lifetimes_and_alias_exclusions(self):
        for guard in ("MTLStorageModePrivate", "NM_LAYOUT_LINEAR", "!t->_parentTexture",
                      "!t->_parentBuffer", "!t->_aliasable", "!t->_iosurface", "!t->_heap",
                      "!t->_smallSlab", "!t->_iosurfaceShadowRoot", "!t->_isBufferShadow",
                      "!d->_gpuReadOnly", "s->_res.token_id != d->_res.token_id"):
            self.assertIn(guard, ADDED)
        self.assertEqual(ADDED.count("nm_v2_append_texture_accesses(acc,"), 2)
        self.assertEqual(ADDED.count("_retainedObjects addObject:"), 2)
        self.assertLess(ADDED.index("_recordCommandAccesses:"), ADDED.index("nm_v2_batch_blit_copy_texture_to_buffer("))
        self.assertLess(ADDED.index("if (rc != NM_V2_OK)"), ADDED.index("_hasGpuCommands = YES"))


if __name__ == "__main__":
    unittest.main()
