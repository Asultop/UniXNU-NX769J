"""Exercise the panel pass predicate compiled from the production patch."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/nativemetal/ios27/experiments/0032-ios27-panel-pass.patch"
CODE = "\n".join(x[1:] for x in PATCH.read_text(encoding="utf-8").splitlines()
                 if x.startswith("+") and not x.startswith("+++"))
FIXTURE = """
#include <cassert>
#include <cstdint>
enum { NM_FMT_RGBA16_FLOAT=10, NM_LAYOUT_LINEAR=2, NM_STORE_ACTION_STORE=1 };
struct NmRenderPassBeginPayload {
    unsigned color_count=1, has_depth_stencil=0, sample_count=1, render_width=1116, render_height=2480;
    struct { unsigned pixel_format=10, layout=2;
        uint64_t va=0x2000000, width=1116, height=2480, stride_bytes=8960, size_bytes=8960*2480;
        unsigned store_action=1; } colors[1];
};
@TEST@
int main() {
    NmRenderPassBeginPayload r{};
    assert(nxPanelPass(r,false,72));
    assert(!nxPanelPass(r,true,4) && !nxPanelPass(r,false,0));
    for(unsigned i=0;i<14;++i) {
        auto p=r;
        auto &a=p.colors[0];
        switch(i) {
            case 0: p.color_count=2;break;
            case 1: p.has_depth_stencil=1;break;
            case 2: p.sample_count=2;break;
            case 3: --p.render_width;break;
            case 4: --p.render_height;break;
            case 5: ++a.pixel_format;break;
            case 6: ++a.layout;break;
            case 7: a.va=0;break;
            case 8: ++a.va;break;
            case 9: --a.width;break;
            case 10: --a.height;break;
            case 11: a.stride_bytes=4464;break;
            case 12: --a.size_bytes;break;
            case 13: a.store_action=0;break;
        }
        assert(!nxPanelPass(p,false,4));
    }
}
"""


class PanelRoute(unittest.TestCase):
    def test_counter_restart(self):
        delta = runpy.run_path(str(ROOT/"scripts/nx769j_display_rate.py"))["pass_delta"]
        rows = [dict(seq=32, eligible=30), dict(seq=64, eligible=52)]
        self.assertEqual(delta(rows), dict(first=32, last=64, counts=dict(eligible=22)))
        self.assertIsNone(delta(rows[:1]))
        self.assertIsNone(delta([*rows, dict(seq=96, eligible=41)]))

    def test_verified_reports(self):
        parse = runpy.run_path(str(ROOT/"scripts/nx769j_display_rate.py"))["panel_passes"]
        line = b"NX769J PASS seq=32 eligible=21 changed=20 draws=259 tiles=240 gmem=7 sysmem=33\n"
        proofs = [dict(seq=32, status="match")]
        self.assertEqual(parse(line*2, proofs), [dict(seq=32, eligible=21, changed=20, draws=259,
                                                       tiles=240, gmem=7, sysmem=33)])
        for data in (line[:-1], line.replace(b"259", b"1"), line+line.replace(b"21", b"22"),
                     line.replace(b"seq=32", b"seq=33"), line.replace(b"240", b"39")):
            self.assertEqual(parse(data, proofs), [])
        self.assertEqual(parse(line, [dict(seq=32, status="unpaired")]), [])

    def test_panel_only(self):
        start = CODE.index("static bool nxPanelPass")
        policy = CODE[start:CODE.index("\n}", start)+2]
        cxx = shutil.which("clang++") or shutil.which("g++")
        self.assertIsNotNone(cxx)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "check.cpp").write_text(FIXTURE.replace("@TEST@", policy))
            subprocess.run([cxx, "-std=c++20", "-Wall", "-Wextra", "-Werror", "check.cpp",
                            "-o", "check.exe"], cwd=folder, check=True)
            subprocess.run([str(Path(folder) / "check.exe")], cwd=folder, check=True)
        self.assertIn("panel = is_a750_chip && plan.total_tiles > 1u", CODE)
        self.assertIn("&& nxPhoneCompositor()", CODE)
        self.assertIn('!std::strcmp(name, "backboardd")', CODE)
