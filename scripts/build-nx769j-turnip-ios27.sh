#!/bin/bash
# Build the NX769J iOS 27 arm64e Turnip sibling of NativeAdrenoMetal.
# Usage: build-nx769j-turnip-ios27.sh MESA_GIT ABI_DIR NX789J_PATCHES NEW_OUT [release|small]
# MESA_GIT is an existing local Mesa checkout. ABI_DIR holds the kernel's
# NativeAdrenoABI.h. NX789J_PATCHES is nx789j-hakios-ios26/patches/gpu2.
# Provide Meson, Ninja, glslangValidator, Bison and Mako on PATH.
set -euo pipefail

if [[ $# -lt 4 || $# -gt 5 ]]; then
    echo "usage: $0 MESA_GIT ABI_DIR NX789J_PATCHES NEW_OUT [release|small]" >&2
    exit 2
fi
mode=${5:-release}
case "$mode" in
    release) opts=() ;;
    small) opts=(-Doptimization=s) ;;
    *) echo "expected release or small" >&2; exit 2 ;;
esac
manifest_patch=$(cd "$(dirname "$0")/../patches/turnip-r52" && pwd -P)/0001-nx769j-obs3.patch
source_dir=$(cd "$1" && pwd -P)
abi=$(cd "$2" && pwd -P)
patches=$(cd "$3" && pwd -P)
pin=85fda3b36405bcaea8bffc64aa4f2651dc90770d

# Verify the source closure before invoking any compiler. No in-place patches.
git -C "$source_dir" cat-file -e "$pin^{commit}"
mkdir "$4"
cd "$4"
export PYTHONDONTWRITEBYTECODE=1
python3 - "$patches" "$abi" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys

def verified(path, digest):
    data = path.read_bytes().replace(b'\r\n', b'\n')
    if sha256(data).hexdigest() != digest:
        raise SystemExit(f"unexpected input: {path}")
    return data

abi = verified(Path(sys.argv[2]) / 'NativeAdrenoABI.h',
               'd1c8a27d6e61787073c2c56a779ff4d5c43d86f2d23ac0c0fba0368af8dcdeae')
Path('abi').mkdir()
Path('abi/NativeAdrenoABI.h').write_bytes(abi)
Path('normalized').mkdir()
for name, digest in (
    ('mesa-from-85fda3b-full.patch', 'e68b05bd932cb1c9af2f111f6a1ccdcf9fe64c8ed54ba9e5c5454dfdc3ef7e39'),
    ('t120-turnip-host-selective.patch', '39af226e3a4807f1234bf70170f97dfc1eebcf1691bc4fbd0d1813495c0d7915'),
    ('t135-turnip-darwin-conn-refcount.patch', 'c5522b82da57e7068402b83b122705baa2e2b12ae3fefb8d9b5fa7fed2568576'),
    ('g1-turnip-opt-nx789j.patch', 'a3d65f9577bc0c73d396a4a41874242614ac42fa1a8b0ac5886a1752e75c9a64'),
    ('g2-turnip-a830-upstream-t6.patch', '1b19f031d9fe4434113d367fd361ed88a053f08cbb310fe4625e5630da56cbbe'),
    ('g3-turnip-a830-g4.patch', '5af7201eb1275150794a9d35b89bb8393d8598f0b41a3e7a378ff942dfd6ea1c'),
    ('g10-turnip-sync-wait-nx789j.patch', '9a9dc43e039d0e5ed33d2b4f7a604537c29b0a68dc115994af03d2cf79c14ac7'),
    ('g16-v58-turnip-upstream-sync.patch', '6a6871e4e72f37edcdd976f8adafff5648b8604ed9674e7d01f9aa088f0287fb'),
    ('g17-v58-turnip-a8xx-subpass-fdl64.patch', 'fe0d8fe28a334670436486948917a8cc7419fa04ae3ff59f568bfb5eabe5ee86'),
    ('g18-v58-turnip-a8xx-lrz-fc.patch', '3ccb4e0646b1eca6cfd95f6606f488550d98012a48b9d3264a9c9bb9edf0c53f'),
    ('g20-v58-turnip-a8xx-preempt-zpass-cf.patch', '2f9257b2e9eed0472052b25d27c57c84cdb674d913c3edc9fb2b29f47d5ceb50'),
    ('g19-v58-turnip-ir3-sched-preamble.patch', '7f72cdf4787b6ace5ec105acd49ee6b48492e7efad9b31ed572b23d56d336a50'),
    ('g23-v58-turnip-bda-preamble-ir3.patch', '07a0ce7749b8a540f619633505e3a400a80f8faae761da9c77e4d9836496ca93'),
):
    (Path('normalized') / name).write_bytes(verified(Path(sys.argv[1]) / name, digest))
PY
mkdir mesa
git -C "$source_dir" archive "$pin" | tar -xf - -C mesa
(
    cd mesa
    git apply --whitespace=nowarn ../normalized/mesa*.patch
    git apply --whitespace=nowarn ../normalized/t120* ../normalized/t135*
    # G22 is reconstructed below. G10 supersedes G9 on the
    # same Darwin backend base. Keep the native A750 service.
    for change in ../normalized/g{1,2,3,10}-*.patch; do
        git apply --whitespace=nowarn "$change"
    done
    python3 - <<'PY'
from pathlib import Path

def replace_once(text, old, new):
    if text.count(old) != 1:
        raise SystemExit(f'expected one context: {old}')
    return text.replace(old, new)

# G16 changes a pointer use in a helper absent from the exported baseline.
directory = Path('../normalized')
patch = next(directory.glob('g16-*'))
text = patch.read_text()
if 'vs_params_has_draw_id_offset(' in Path('src/freedreno/vulkan/tu_cmd_buffer.cc').read_text():
    raise SystemExit('unexpected draw ID implementation')
start = text.index('@@ -8895,7 +8915,7 @@')
end = text.index('--- a/src/freedreno/vulkan/tu_pipeline.cc', start)
patch.write_text(text[:start] + text[end:])

# Reconstruct the missing G13 counters at the two published G17 anchors,
# so the full G17 patch applies without dropping its GMEM statistics.
header = Path('src/freedreno/vulkan/tu_cmd_buffer.h')
header.write_text(replace_once(header.read_text(), '   uint32_t drawcall_count;\n',
    '   uint32_t drawcall_count;\n'
    '   /* G13/v27 (OPT-LOCAL-READ-GMEM): in-pass BY_REGION barriers targeting\n'
    '    * input attachments. Include secondary render passes. */\n'
    '   uint32_t local_read_barriers;\n'))
cmd = Path('src/freedreno/vulkan/tu_cmd_buffer.cc')
s = replace_once(cmd.read_text(), '   dst->drawcall_count += src->drawcall_count;',
    '   dst->drawcall_count += src->drawcall_count;\n'
    '   dst->local_read_barriers += src->local_read_barriers;')
anchor = '         cmd->state.rp.gmem_disable_reason = "Non-framebuffer-space barrier";'
s = replace_once(s, anchor, anchor + '''
      } else if (dst_flags & TU_ACCESS_UCHE_READ_GMEM) {
         /* G13/v27 (OPT-LOCAL-READ-GMEM): count GMEM-safe BY_REGION local-read barriers. */
         cmd->state.rp.local_read_barriers++;''')
cmd.write_text(s)

# G20 and G23 carry the same ir3_cf.c change. Restore the original
# source opcode for each independent use before applying it once.
source = Path('src/freedreno/ir3/ir3_cf.c')
source.write_text(replace_once(source.read_text(), 'opc_t new_opc = opc;',
                               'opc_t new_opc = conv_src->opc;'))
PY
    for change in ../normalized/g{16,17,18,19}-*.patch; do
        git apply --whitespace=nowarn "$change"
    done
    git apply --whitespace=nowarn --exclude=src/freedreno/ir3/ir3_cf.c ../normalized/g20-*
    git apply --whitespace=nowarn ../normalized/g23-*
    git apply --reverse --check --include=src/freedreno/ir3/ir3_cf.c ../normalized/g20-*
    # Reconstruct the absent Darwin dispatch slicing against the A750
    # NativeAdreno command ABI. Avoid the A830-specific preemption commands.
    python3 - <<'PY'
from pathlib import Path

def edit(path, changes):
    source = Path('src/freedreno/vulkan') / path
    text = source.read_text()
    for old, new in changes:
        if text.count(old) != 1:
            raise SystemExit(f'unexpected {path} context: {old}')
        text = text.replace(old, new)
    source.write_text(text)

# A direct Vulkan dispatch can be emitted as smaller DispatchBase regions.
# NIR already lowers WorkgroupId and GlobalInvocationId with base offsets.
# NumWorkgroups must continue to describe the original dispatch.
planner = r'''
static inline unsigned
nx_dispatch_span(const uint32_t *groups, const uint32_t *base,
                 uint32_t budget, unsigned &axis)
{
   axis = 0;
   if (!budget)
      return 0;
   for (unsigned i = 0; i < 3; ++i) {
      if (!groups[i] || groups[i] > 65535u || base[i] > 65535u - groups[i])
         return 0;
      if (groups[i] > groups[axis])
         axis = i;
   }
   const uint32_t plane = groups[(axis + 1) % 3] * groups[(axis + 2) % 3];
   uint32_t span = budget / plane;
   // Cap command expansion even for a deliberately small debug budget.
   const uint32_t min_span = (groups[axis] + 31) / 32;
   if (span < min_span)
      span = min_span;
   return span < groups[axis] ? span : 0;
}
'''
dispatch = r'''
   static const int64_t budget = debug_get_num_option("TU_DARWIN_CS_SLICE_BUDGET", 16384);
   static const bool split = debug_get_bool_option("TU_DARWIN_CS_SLICE_IB_SPLIT", true);
   unsigned axis;
   const unsigned span =
      CHIP == A7XX && split && budget > 0 && budget <= UINT32_MAX &&
      cmd_buffer->cs.mode == TU_CS_MODE_GROW && !cmd_buffer->cs.cond_stack_depth
         ? nx_dispatch_span(info.blocks, info.offsets, (uint32_t)budget, axis) : 0;
   if (!span) {
      tu_dispatch<CHIP>(cmd_buffer, &info);
      return;
   }
   const uint32_t total = info.blocks[axis], base = info.offsets[axis];
   info.logical_axis = axis;
   info.logical_groups = total;
   for (uint32_t start = 0; start < total; start += span) {
      info.blocks[axis] = MIN2(span, total - start);
      info.offsets[axis] = base + start;
      tu_dispatch<CHIP>(cmd_buffer, &info);
      if (start + span < total) {
         tu_cs_end(&cmd_buffer->cs);
         tu_cs_begin(&cmd_buffer->cs);
      }
   }
'''

# CP_DRAW_INDIRECT_MULTI already supplies the indexed ID itself. Direct
# multi-draw emits each logical index with IR3_DP_VS(draw_id) instead of
# adding a second shader parameter that this compiler revision lacks.
has_id = r'''
static bool
vs_params_has_draw_id_offset(struct tu_cmd_buffer *cmd)
{
   const struct tu_program_descriptor_linkage *link =
      &cmd->state.program->link[MESA_SHADER_VERTEX];
   const struct ir3_const_state *const_state = &link->const_state;
   return const_state->num_driver_params > IR3_DP_VS(draw_id) &&
          ir3_const_can_upload(&const_state->allocs,
                               IR3_CONST_ALLOC_DRIVER_PARAMS, link->constlen);
}
'''
edit('tu_cmd_buffer.cc', [
    ('#include "tu_cmd_buffer.h"', '#include "tu_cmd_buffer.h"\n#include "util/u_debug.h"'),
    ('struct tu_dispatch_info\n{', planner + '\nstruct tu_dispatch_info\n{\n   uint32_t logical_groups, logical_axis;'),
    *[(f'.num_work_groups_{c} = info->blocks[{i}],',
       f'.num_work_groups_{c} = info->logical_groups && info->logical_axis == {i} ? info->logical_groups : info->blocks[{i}],')
      for i, c in enumerate('xyz')],
    ('   tu_dispatch<CHIP>(cmd_buffer, &info);\n}\nTU_GENX(tu_CmdDispatchBase);',
     dispatch + '}\nTU_GENX(tu_CmdDispatchBase);'),
    ('static void\ntu6_emit_vs_params(', has_id + '\nstatic void\ntu6_emit_vs_params('),
    ('(offset == 0 || draw_id == cmd->state.last_vs_params.draw_id)',
     '(offset == 0 || draw_id == cmd->state.last_vs_params.draw_id || !vs_params_has_draw_id_offset(cmd))'),
])
edit('tu_knl_darwin.cc', [
    ('uint32_t attempt = 0u;\n      for (;;) {',
     'static const bool optimized = debug_get_bool_option("TU_DARWIN_SYNC_OPT", true);\n'
     '      uint32_t attempt = 0u;\n      for (;;) {'),
    ('uint64_t slice_us = attempt < 4u ?', 'uint64_t slice_us = !optimized ? 250u : attempt < 4u ?'),
])
PY
)
python3 - <<'PY'
from pathlib import Path
source = Path('mesa/src/freedreno/vulkan/tu_knl_darwin.cc')
s = source.read_text()
# The NX769J service uses NativeAdreno ABI 2. Host pages are imported by
# address. Never pass a Redwood surface ID to the kernel.
for old, new in (
    ('const char *redwood = getenv("TU_DARWIN_REDWOOD");', 'const char *redwood = "0";'),
    ('device->dev_id.gpu_id = 740;',
     'device->dev_id.gpu_id = 740;\n   if (info->chip_id == 0x43051401)\n      device->dev_id.gpu_id = 750;'),
):
    if s.count(old) != 1:
        raise SystemExit(f'unexpected Darwin source: {old}')
    s = s.replace(old, new)
source.write_text(s)
PY

# Bind the optional job-aware transport to the source and cache identity.
# Restore the unified diff prefix on empty context lines for a stable ID.
tr -d '\r' < "$manifest_patch" | sed 's/^$/ /' > normalized/obs3.patch
echo '6df7672bb039975518ea5b73483cd9fd9fec4bc01b1e5aeb75be5bc95f842b64  normalized/obs3.patch' | shasum -a 256 -c -
git -C mesa apply --whitespace=nowarn ../normalized/obs3.patch

sdk=$(xcrun --sdk iphoneos --show-sdk-path)
tool() { xcrun --sdk iphoneos --find "$1"; }
flags="['-target', 'arm64e-apple-ios26.5', '-isysroot', '$sdk', '-fstack-protector-strong']"
link_flags="$flags"
if [[ "$mode" == small ]]; then
    link_flags="${flags%?}, '-Wl,-dead_strip']"
fi
cat >ios.cross <<EOF
[binaries]
c = '$(tool clang)'
cpp = '$(tool clang++)'
objc = '$(tool clang)'
ar = '$(tool ar)'
strip = '$(tool strip)'
pkg-config = '/usr/bin/false'
[host_machine]
system = 'darwin'
cpu_family = 'aarch64'
cpu = 'arm64e'
endian = 'little'
[properties]
needs_exe_wrapper = true
[built-in options]
c_args = $flags
cpp_args = $flags
objc_args = $flags
c_link_args = $link_flags
cpp_link_args = $link_flags
objc_link_args = $link_flags
EOF
id=$(shasum -a 256 normalized/*.patch \
    mesa/src/freedreno/vulkan/tu_cmd_buffer.{cc,h} mesa/src/freedreno/vulkan/tu_knl_darwin.cc | shasum -a 256 | cut -c1-40)
meson setup build mesa --cross-file ios.cross --wrap-mode=nodownload \
    -Dgallium-drivers= -Dvulkan-drivers=freedreno -Dfreedreno-kmds=darwin "-Dtu-darwin-abi-dir=$PWD/abi" \
    -Dplatforms=macos -Dglx=disabled -Degl=disabled -Dgbm=disabled -Dopengl=false -Dgles1=disabled \
    -Dgles2=disabled -Dllvm=disabled -Dshared-glapi=disabled -Dxmlconfig=disabled -Dshader-cache=enabled \
    -Dtools= -Dbuild-tests=false -Dvideo-codecs= -Dvulkan-layers= -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dvalgrind=disabled -Dexpat=disabled -Dzstd=disabled -Dbuildtype=release -Db_ndebug=true \
    -Dtu-builtin-source-id="$id" -Dtu-builtin-pack-header= -Dtu-build-id="$id" ${opts[@]+"${opts[@]}"}
lib=libvulkan_freedreno.dylib
ninja -C build -j "${JOBS:-6}" "src/freedreno/vulkan/$lib"
cp "build/src/freedreno/vulkan/$lib" "$lib"
xcrun install_name_tool -id "@loader_path/$lib" "$lib"
xcrun strip -x "$lib"
codesign -s - -f --timestamp=none "$lib"
codesign --verify --strict "$lib"
test "$(xcrun lipo -archs "$lib")" = arm64e
xcrun vtool -show-build "$lib" >platform.txt
grep -q 'platform IOS$' platform.txt
grep -q 'minos 26.5$' platform.txt
xcrun nm -gU "$lib" >exports.txt
grep -q ' T _vkGetInstanceProcAddr$' exports.txt
grep -q ' T _tu_darwin_supports_submit_manifest$' exports.txt
grep -q ' T _vk_icdGetInstanceProcAddr$' exports.txt
xcrun nm -m -u "$lib" >imports.txt
if grep 'dynamically looked up' imports.txt | grep -v 'weak external'; then
    echo "unexpected strong dynamic reference" >&2
    exit 1
fi
shasum -a 256 "$lib"
