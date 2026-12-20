"""Check the production GMEM store selector against the run 15 IOSurface geometry."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RELATIVE = Path('cpp/pm4-a740/src/gmem_a740.cpp')


class ExactStore(unittest.TestCase):
    def test_padding_capacity_does_not_authorize_clear_overwrite(self):
        source = Path(os.environ.get('NX769J_NATIVEMETAL_SOURCE', ROOT /
            '.cache/nativemetal-review/NativeMetal-24d15979cf470f90b312c2c5db42f41a80638e0b'))
        if not (source / RELATIVE).is_file():
            self.skipTest('provide pinned NativeMetal source')
        compiler = shutil.which('clang++') or shutil.which('c++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++ compiler is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            subprocess.run(['git', 'init', '-q', str(work)], check=True)
            path = work / RELATIVE
            path.parent.mkdir(parents=True)
            shutil.copyfile(source / RELATIVE, path)
            patch = ROOT / 'patches/nativemetal/ios27/main-24d15979/0002-nx769j-store.patch'
            if patch.exists():
                subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--include=' + RELATIVE.as_posix(), str(patch)],
                               cwd=work, check=True)
            text = path.read_text(encoding='utf-8')
            start = text.index('static bool color_store_uses_cp_blit(')
            body = text[start:text.index('\n}', start) + 2]
            harness = r'''
#include <cassert>
#include <cstdint>
enum { NM_STORE_ACTION_STORE=1, NM_LOAD_ACTION_LOAD=2,
       NM_LOAD_ACTION_CLEAR=3, NM_LOAD_ACTION_DONT_CARE=0,
       NM_LAYOUT_LINEAR=1, NM_LAYOUT_TILED_6_3=2, NM_LAYOUT_UBWC_4=3,
       NM_A740_GMEM_ALIGN_W=16, NM_A740_GMEM_ALIGN_H=4, FMT6_NONE=0 };
enum a3xx_color_swap { WZYX };
struct NmRenderPassAttachmentDesc {
    uint64_t va=0x10000,size_bytes=16384;
    uint32_t store_action=NM_STORE_ACTION_STORE,layout=NM_LAYOUT_LINEAR,
        pixel_format=1,stride_bytes=320,load_action=NM_LOAD_ACTION_CLEAR,width=63,height=47;
};
uint32_t pixel_format_cpp(uint32_t fmt) { return fmt ? 4 : 0; }
uint32_t map_gmem_color_format(uint32_t fmt,a3xx_color_swap &,bool &) { return fmt; }
uint32_t align_up_u32(uint32_t v,uint32_t a) { return (v+a-1)&~(a-1); }
''' + body + r'''
int main() {
    NmRenderPassAttachmentDesc a;
    // Real IOSurface, with sufficient allocation slack for a 64x48 fast store.
    assert(color_store_uses_cp_blit(a,1,63,47));
    a.load_action=NM_LOAD_ACTION_DONT_CARE;
    assert(color_store_uses_cp_blit(a,1,63,47));
    a.load_action=NM_LOAD_ACTION_LOAD;
    assert(!color_store_uses_cp_blit(a,1,63,47));
    a.load_action=NM_LOAD_ACTION_CLEAR;
    assert(color_store_uses_cp_blit(a,0,63,47));
    // A row-aligned height still requires exact horizontal writes.
    a.height=48;
    assert(color_store_uses_cp_blit(a,1,63,48));
    a.width=64;
    assert(!color_store_uses_cp_blit(a,1,64,48));
    // Preserve the existing insufficient-capacity protection for Load.
    a.load_action=NM_LOAD_ACTION_LOAD;a.size_bytes=320*47;
    assert(color_store_uses_cp_blit(a,1,63,47));
    // MSAA, absent resources and non-store operations retain their paths.
    assert(!color_store_uses_cp_blit(a,4,63,47));
    a.va=0;assert(!color_store_uses_cp_blit(a,1,63,47));a.va=0x10000;
    a.store_action=0;assert(!color_store_uses_cp_blit(a,1,63,47));
    a.store_action=NM_STORE_ACTION_STORE;a.load_action=NM_LOAD_ACTION_CLEAR;
    a.layout=NM_LAYOUT_TILED_6_3;a.width=63;a.height=47;
    assert(!color_store_uses_cp_blit(a,1,63,47));
    a.width=64;a.height=48;
    assert(color_store_uses_cp_blit(a,1,63,47));
}
'''
            binary = work / 'exact-store.exe'
            subprocess.run([compiler, '-std=c++17', '-Werror', '-x', 'c++', '-', '-o', str(binary)],
                           input=harness, text=True, check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
