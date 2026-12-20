"""Run the real IR3 cache and A750 tile emitter against synthetic inputs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27/0027-ios27-shader-cache.patch"
SOURCE = Path(os.environ.get("NX769J_SHADER_CACHE_SOURCE", "/mnt/d/Unixnu-build/native71/src"))
CXX = shutil.which("clang++")
GMEM = r"""#include <cassert>
#include <cstdio>
#include "native_metal/command_batch.h"
#include "pm4_a740/ib_writer.hpp"
#include "pm4_a740/gmem_a740.h"
#include "pm4_a740/ubwc_a740.h"

int main() {
    NmRenderPassBeginPayload rp{};
    rp.color_count = rp.has_depth_stencil = rp.sample_count = 1;
    rp.render_mode = NM_RENDER_MODE_GMEM;
    rp.render_width = 1115;
    rp.render_height = 2479;
    auto &color = rp.colors[0];
    color.va = 0x180000000ULL;
    color.width = 1120;
    color.height = 2480;
    color.stride_bytes = 4480;
    color.size_bytes = color.stride_bytes * color.height;
    color.pixel_format = NM_FMT_BGRA8_UNORM;
    color.layout = NM_LAYOUT_LINEAR;
    color.load_action = NM_LOAD_ACTION_CLEAR;
    color.store_action = NM_STORE_ACTION_STORE;
    auto &ds = rp.depth_stencil;
    ds = color;
    ds.va += 0x2000000;
    ds.pixel_format = NM_FMT_DEPTH32_FLOAT;
    NmA740Ubwc4Layout depth{};
    assert(nm_a740_compute_ubwc4_layout(ds.width, ds.height, ds.pixel_format, 1, 1, 1, &depth) == NM_EMIT_OK);
    ds.layout = NM_LAYOUT_UBWC_4;
    ds.stride_bytes = depth.pixel_pitch;
    ds.size_bytes = depth.total_bo_bytes;
    NmA740GmemTilePlan plan{};
    assert(nm_a740_plan_gmem_tiles_mrt_for_chip(0x43051401, &rp, nullptr, 0, &plan) == NM_EMIT_OK);
    assert(plan.tile_count_x >= 2 && plan.tile_count_y >= 2);
    unsigned spared = 0;
    for (auto load : {NM_LOAD_ACTION_CLEAR, NM_LOAD_ACTION_LOAD, NM_LOAD_ACTION_DONT_CARE}) {
        ds.load_action = load;
        for (unsigned y=0; y<plan.tile_count_y; ++y) for (unsigned x=0; x<plan.tile_count_x; ++x) {
            nm::pm4::IbLimits limits{};
            limits.emit_ib1_preamble = false;
            nm::pm4::IbWriter w(limits);
            assert(w.ensure_budget(4096, 0, 0, NM_IB_SEG_CONTAINS_RENDER_PASS) == NM_EMIT_OK);
            assert(nm::pm4::emit_gmem_tile_begin(w, rp, plan, x, y) == NM_EMIT_OK);
            assert(nm::pm4::emit_gmem_tile_end(w, rp, plan) == NM_EMIT_OK);
            nm::pm4::SegmentedBatch b{};
            assert(w.finish(b) == NM_EMIT_OK);
            unsigned loads=0, clears=0, stores=0;
            for (size_t i=0; i<b.words.size();) {
                unsigned hdr=b.words[i], type=hdr>>28;
                unsigned count = hdr & (type==4 ? 0x7Fu : 0x7FFFu);
                if(type==4) for(unsigned j=0; j<count; ++j) {
                    if (((hdr>>8) & 0x3ffffu)+j != REG_A6XX_RB_RESOLVE_OPERATION) continue;
                    auto op = (b.words.at(i+1+j) & A6XX_RB_RESOLVE_OPERATION_TYPE__MASK) >>
                              A6XX_RB_RESOLVE_OPERATION_TYPE__SHIFT;
                    loads += op==BLIT_EVENT_LOAD;
                    clears += op==BLIT_EVENT_CLEAR;
                    stores += op==BLIT_EVENT_STORE;
                }
                i+=1+count;
            }
            bool interior = (x+1)*plan.bin_w <= rp.render_width && (y+1)*plan.bin_h <= rp.render_height;
            bool skip = load==NM_LOAD_ACTION_CLEAR && interior;
            assert(loads == (skip ? 0u : 1u));
            assert(clears == 1u+(load==NM_LOAD_ACTION_CLEAR));
            assert(stores == 1u);
            spared += skip;
        }
    }
    assert(spared > 0);
    printf("A750 GMEM padded depth clear: %u of %u preload packets avoided\n", spared, plan.total_tiles);
}
"""
CACHE = r"""#include <cassert>
#include <filesystem>
#include <cstdio>
#include <thread>
#include "air_cache.cpp"
extern "C" const char *nm_air_compiler_revision(void) {return "test-compiler";}
extern "C" uint32_t nm_air_compiler_chip_id(const NmAirCompiler *) {return NM_AIR_CHIP_ADRENO_750;}
extern "C" NmAirStatus nm_air_compile(NmAirCompiler *, const NmAirCompileRequest *, NmAirCompiledShader *) {
    std::abort();
}
FREE_FUNCTION
static void drain() {
#ifdef __APPLE__
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    nx_queue(done, [](void *p){ dispatch_semaphore_signal((dispatch_semaphore_t)p); });
    assert(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5LL*NSEC_PER_SEC))==0);
#endif
}
static NmAirCacheKey make(unsigned n) {
    NmAirCacheKey k{};
    for(unsigned i=0;i<4;++i) k.bytes[i]=uint8_t(n>>(8*i));
    for(unsigned i=0;i<32;++i) std::snprintf(k.hex+2*i,3,"%02x",k.bytes[i]);
    return k;
}
int main(int argc, char **argv) {
    assert(argc==3);
    const char *dir=argv[1];
    auto key=make(33);
    NmAirCompiledShader out{};
    constexpr auto chip=NM_AIR_CHIP_ADRENO_750;
    if(!std::strcmp(argv[2],"seed")) {
        std::vector<uint8_t> code(1024, 0x5a);
        uint32_t imm=0xabcdef01;
        NmAirCompiledShader shader{};
        shader.ir3_bytes=code.data();
        shader.ir3_byte_count=shader.reflection.binary_bytes=code.size();
        shader.reflection.chip_id=chip;
        shader.reflection.imm_words=&imm;
        shader.reflection.imm_word_count=1;
        nm_air_cache_remember(dir,&key,&shader);
        nm_air_cache_remember(nullptr,&key,&shader);
        imm=0;
        code[33]=0;
        drain();
        assert(nm_air_cache_load(dir,chip,&key,&out)==NM_AIR_CACHE_HIT);
        assert(out.ir3_bytes[33]==0x5a && *out.reflection.imm_words==0xabcdef01);
        nm_air_shader_free(&out);
        assert(nm_air_cache_lookup_recent(nullptr,chip,&key,&out)==NM_AIR_CACHE_HIT);
        out.ir3_bytes[33]=1;
        nm_air_shader_free(&out);
        assert(nm_air_cache_lookup_recent(nullptr,chip,&key,&out)==NM_AIR_CACHE_HIT);
        assert(out.ir3_bytes[33]==0x5a);
        nm_air_shader_free(&out);
        assert(nm_air_cache_lookup_recent(nullptr,chip+1,&key,&out)==NM_AIR_CACHE_ERR_MISMATCH);
        for(unsigned i=0;i<160;++i) {
            auto k=make(i+100);
            nm_air_cache_remember(nullptr,&k,&shader);
        }
        assert(nx_cache().entries.size()==128 && nx_cache().bytes<=kNXResidentBytes);
        assert(!nx_lookup(nx_key(nullptr,key)));
        assert(nx_cache().queued==0 && nx_cache().pending==0);
    } else {
        auto path=cache_entry_path(dir,key);
        bool bad=!std::strcmp(argv[2],"corrupt");
        if(bad) {
            int fd=open(path.c_str(),O_WRONLY);
            assert(fd>=0 && pwrite(fd,"?",1,127)==1);
            close(fd);
        }
        nm_air_cache_prewarm(dir,chip);
        drain();
        assert(bool(nx_lookup(nx_key(dir,key)))==!bad);
        assert(!unlink(path.c_str()));
        auto status=nm_air_cache_lookup_recent(dir,chip,&key,&out);
        assert(status==(bad?NM_AIR_CACHE_MISS:NM_AIR_CACHE_HIT));
        if(!bad)assert(out.ir3_bytes[33]==0x5a && *out.reflection.imm_words==0xabcdef01);
        nm_air_shader_free(&out);
    }
}
"""


class ShaderRoutingTests(unittest.TestCase):
    def test_capture_and_overrides_keep_explicit_policy(self):
        text = PATCH.read_text("utf-8")
        self.assertIn("!captureDebug && nx_live_air_cache()", text)
        for opt in ("NATIVE_METAL_DISABLE_DISK_CACHE", "NATIVE_METAL_AIR_CACHE_ONLY", "NATIVE_METAL_CACHE_DIR"):
            self.assertIn(opt, text)
        self.assertIn("nm_air_cache_prewarm(nm_v2_air_cache_dir()", text)
        self.assertIn("if (tryDir(metalDir, metalSandboxPrefix, YES))", text)
        self.assertIn("if (ast == NM_AIR_OK && haveKey && runtimeCache)", text)

    def test_conservative_padding(self):
        text = PATCH.read_text("utf-8")
        self.assertIn("!clip && load_act == NM_LOAD_ACTION_CLEAR", text)
        self.assertIn("x2 < rp.render_width && y2 < rp.render_height", text)
        self.assertIn("!(att.flags & NM_ATT_FLAG_HAS_SEPARATE_STENCIL)", text)


@unittest.skipUnless(CXX and (SOURCE / "cpp/air-to-nir/src/air_cache.cpp").exists(),
                     "requires clang++ and NX769J_SHADER_CACHE_SOURCE")
class ShaderBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        td = tempfile.TemporaryDirectory()
        cls.addClassCleanup(td.cleanup)
        cls.d = Path(td.name)
        for path in ("cpp/air-to-nir/src/air_cache.cpp", "cpp/air-to-nir/include/air_to_nir/air_cache_cabi.h",
                     "cpp/pm4-a740/src/gmem_a740.cpp"):
            out = cls.d / path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes((SOURCE / path).read_bytes())
        if "nm_air_cache_prewarm(" not in (cls.d / "cpp/air-to-nir/src/air_cache.cpp").read_text():
            subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--include=cpp/*", str(PATCH)],
                           cwd=cls.d, check=True)

    def build(self, name, code, headers, sources):
        path = self.d / (name + ".cpp")
        path.write_text(code)
        exe = self.d / name
        args = [CXX, "-std=c++20", "-pthread", "-O0", "-w"]
        args += ["-I" + str(directory) for directory in headers]
        subprocess.run(args + [str(path)] + [str(s) for s in sources] + ["-o", str(exe)],
                       cwd=self.d, check=True, timeout=100)
        return exe

    def test_warm_restart_cold_miss_and_corrupt_entry(self):
        base = SOURCE / "cpp/air-to-nir"
        staged = self.d / "cpp/air-to-nir"
        abi = (base / "src/air_to_nir_cabi.cpp").read_text(encoding="utf-8")
        start = abi.index("void nm_air_shader_free(")
        body = abi[start:abi.index("\n}", start)+2]
        exe = self.build("test-cache", CACHE.replace("FREE_FUNCTION", body),
                         [staged / "src", staged / "include", base / "include"],
                         [base / "src/mtlb_parser.cpp"])
        for dirname in ("ordinary", "com.apple.metal/nx769j"):
            directory = self.d / dirname
            directory.mkdir(parents=True)
            for mode in ("seed", "warm", "seed", "corrupt"):
                subprocess.run([str(exe), str(directory), mode], cwd=self.d, check=True, timeout=15)

    def test_real_pm4_clear_load_and_discard(self):
        pm = SOURCE / "cpp/pm4-a740"
        regs = pm / "third_party/mesa-registers/generated"
        exe = self.build("test-gmem", GMEM, [pm / "include", SOURCE / "schema/include", regs],
                         [self.d / "cpp/pm4-a740/src/gmem_a740.cpp"] +
                         [pm / "src" / s for s in ("ib_writer.cpp", "ubwc_a740.cpp", "descriptors_a740.cpp",
                                                   "sysmem_3d.cpp")])
        subprocess.run([str(exe)], cwd=self.d, check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
