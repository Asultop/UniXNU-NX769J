"""Host checks for the NX769J Turnip builder and its optional signed artifact."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BUILDER = (ROOT / 'scripts/build-nx769j-turnip-ios27.sh').read_text(encoding='utf-8')
VERIFY, REBASE, COMPAT, ADAPT = re.findall(r"<<'PY'\n(.*?)\nPY\n", BUILDER, re.DOTALL)
SIGNED = os.environ.get('NX769J_TURNIP_DYLIB')


class TurnipBuild(unittest.TestCase):
    def test_v58_patch_context(self):
        patches = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
        if not patches.is_dir():
            self.skipTest('optional NX789J reference tree is absent')
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            mesa = work / 'mesa'
            source = mesa / 'src/freedreno'
            (source / 'ir3').mkdir(parents=True)
            (source / 'vulkan').mkdir()
            (source / 'vulkan/tu_cmd_buffer.cc').write_text(
                '   dst->drawcall_count += src->drawcall_count;\n'
                '         cmd->state.rp.gmem_disable_reason = "Non-framebuffer-space barrier";\n')
            (source / 'vulkan/tu_cmd_buffer.h').write_text('   uint32_t drawcall_count;\n')
            cf = source / 'ir3/ir3_cf.c'
            cf.write_text('opc_t new_opc = opc;')
            normalized = work / 'normalized'
            normalized.mkdir()
            for prefix in ('g16-', 'g17-'):
                patch = next(patches.glob(prefix + '*.patch'))
                (normalized / patch.name).write_bytes(patch.read_bytes().replace(b'\r\n', b'\n'))
            subprocess.run([sys.executable, '-c', REBASE], cwd=mesa, check=True)
            self.assertEqual(cf.read_text(), 'opc_t new_opc = conv_src->opc;')
            barriers = next(normalized.glob('g17-*')).read_text()
            self.assertIn('by_region = true;', barriers)
            self.assertIn('input_attachment_read_barrier', barriers)
            self.assertIn('local_read_barriers', barriers)
            self.assertIn('dst->local_read_barriers += src->local_read_barriers;',
                          (source / 'vulkan/tu_cmd_buffer.cc').read_text())
            self.assertNotIn('vs_params_has_draw_id_offset', next(normalized.glob('g16-*')).read_text())
            self.assertIn('git apply --whitespace=nowarn ../normalized/g23-*', BUILDER)

    def test_compute_dispatch_slicing(self):
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('host C++ compiler unavailable')
        planner, dispatch = re.findall(r"(?:planner|dispatch) = r'''(.*?)'''", COMPAT, re.DOTALL)
        harness = r'''
#include <cstdint>
#include <cassert>
#include <algorithm>
#include <random>
#define MIN2 std::min
enum { A7XX = 7, TU_CS_MODE_GROW = 1 };
struct Info { uint32_t blocks[3], offsets[3], logical_axis, logical_groups; };
struct Cmd {
    struct CS { int mode, cond_stack_depth; } cs;
};
static unsigned ib, slices, covered;
static Info input;
static int debug_get_num_option(const char *, int value) { return value; }
static bool debug_get_bool_option(const char *, bool value) { return value; }
static void tu_cs_end(Cmd::CS *) { ++ib; }
static void tu_cs_begin(Cmd::CS *) { assert(ib == slices); }
template<int CHIP> static void tu_dispatch(Cmd *, Info *part) {
    assert(slices == ib);
    ++slices;
    for (unsigned i=0; i<3; ++i) {
        if (part->logical_groups && i == part->logical_axis) {
            assert(part->logical_groups == input.blocks[i]);
            assert(part->offsets[i] == input.offsets[i] + covered);
            assert(part->blocks[i] && part->blocks[i] <= input.blocks[i] - covered);
            covered += part->blocks[i];
        } else {
            assert(part->blocks[i] == input.blocks[i]);
            assert(part->offsets[i] == input.offsets[i]);
        }
    }
}
''' + planner + '\ntemplate<int CHIP> static void record(Cmd *cmd_buffer, Info info) {\n' + dispatch + r'''
}
int main() {
    std::mt19937 random(769);
    for (unsigned n=0; n<50000; ++n) {
        Cmd cmd = {{TU_CS_MODE_GROW, 0}};
        for (unsigned i=0; i<3; ++i) {
            input.blocks[i] = 1 + random() % 300;
            input.offsets[i] = random() % 64;
        }
        ib = slices = covered = 0;
        record<A7XX>(&cmd, input);
        unsigned axis;
        unsigned span = nx_dispatch_span(input.blocks, input.offsets, 16384, axis);
        assert(slices <= 32 && ib+1 == slices);
        assert(span ? covered == input.blocks[axis] : slices == 1);
    }
    input = {{65535,1,1},{0,0,0},0,0};
    Cmd cmd = {{TU_CS_MODE_GROW, 0}};
    ib = slices = covered = 0;
    record<A7XX>(&cmd, input);
    assert(slices == 4 && covered == 65535);
    ib = slices = covered = 0;
    cmd.cs.cond_stack_depth = 1;
    record<A7XX>(&cmd, input);
    assert(slices == 1 && ib == 0);
    unsigned axis;
    assert(nx_dispatch_span(input.blocks, input.offsets, 0, axis) == 0);
    input.offsets[0] = 1;
    assert(nx_dispatch_span(input.blocks, input.offsets, 1024, axis) == 0);
    input.blocks[0] = 0;
    assert(nx_dispatch_span(input.blocks, input.offsets, 1024, axis) == 0);
}
'''
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'dispatch.cpp'
            binary = Path(temp) / 'dispatch.exe'
            source.write_text(harness, encoding='ascii')
            subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(source), '-o', str(binary)], check=True, timeout=120)
            subprocess.run([str(binary)], check=True, timeout=30)

    def test_reject_wrong_kernel_abi_before_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'NativeAdrenoABI.h').write_text('enum { NativeAdrenoAbiVersion = 1 };')
            result = subprocess.run([sys.executable, '-c', VERIFY, temp, temp],
                                    cwd=temp, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unexpected input:', result.stderr)
            self.assertFalse((root / 'normalized').exists())

    def adapt(self, text):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'mesa/src/freedreno/vulkan/tu_knl_darwin.cc'
            source.parent.mkdir(parents=True)
            source.write_text(text)
            result = subprocess.run([sys.executable, '-c', ADAPT], cwd=temp,
                                    capture_output=True, text=True)
            return result, source.read_text()

    def test_a750_native_backend(self):
        source = ('const char *redwood = getenv("TU_DARWIN_REDWOOD");\n'
                  'if (info->chip_id == 0x43050a01)\n      device->dev_id.gpu_id = 740;')
        result, adapted = self.adapt(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('const char *redwood = "0";', adapted)
        chip_id = re.search(r'qcom,chipid = <(0x[0-9a-f]+)>',
                            (ROOT / 'dts/nx769j.dts').read_text(encoding='utf-8'))[1]
        self.assertIn('if (info->chip_id == ' + chip_id + ')\n      device->dev_id.gpu_id = 750;', adapted)
        self.assertEqual(adapted.count('gpu_id = 740;'), 1)

    def test_reject_drift_without_partial_edit(self):
        for count in (0, 2):
            original = ('const char *redwood = getenv("TU_DARWIN_REDWOOD");\n'
                        + 'device->dev_id.gpu_id = 740;\n' * count)
            result, after = self.adapt(original)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unexpected Darwin source:', result.stderr)
            self.assertEqual(after, original)

    @unittest.skipUnless(SIGNED, 'set NX769J_TURNIP_DYLIB to check the signed Apple build')
    def test_arm64e_dylib(self):
        blob = Path(SIGNED).read_bytes()
        magic, cpu, sub, kind, count, nbytes = struct.unpack_from('<6I', blob)
        self.assertEqual((magic, cpu, sub & 0xffffff, kind), (0xfeedfacf, 0x100000c, 2, 6))
        off = 32
        commands = {}
        for _ in range(count):
            cmd, size = struct.unpack_from('<II', blob, off)
            self.assertGreaterEqual(size, 8)
            commands[cmd] = blob[off:off + size]
            off += size
        self.assertEqual(off, 32 + nbytes)
        self.assertEqual(struct.unpack_from('<II', commands[0x32], 8), (2, 0x1a0500))
        self.assertIn(b'@loader_path/libvulkan_freedreno.dylib\0', commands[0x0d])
        sig, size = struct.unpack_from('<II', commands[0x1d], 8)
        self.assertEqual(sig + size, len(blob))
        self.assertEqual(blob[sig:sig + 4], bytes.fromhex('fade0cc0'))
        self.assertIn(b'IOAcceleratorES\0', blob)
        self.assertIn(b'_vkGetInstanceProcAddr\0', blob)
        self.assertIn(b'_vk_icdGetInstanceProcAddr\0', blob)


if __name__ == '__main__':
    unittest.main()
