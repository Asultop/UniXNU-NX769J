"""Report what the shader path needs and what this machine actually has.

The rotation kernel arrives as LLVM IR with an Apple triple, so it can be consumed two ways: Apple
metal/llc produce AIR for Metal, or a translator lowers it to SPIR-V for the Adreno. Both need a
tool this machine may not have, and assuming otherwise is how a build gets planned around a compiler
that is not there.
"""
import argparse
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHADER = ROOT / 'package/gpu/metal/shaders/rotate_surface.ll'

AIR_TOOLS = ('xcrun', 'metal', 'llc', 'clang')
SPIRV_TOOLS = ('glslangValidator', 'spirv-as', 'spirv-val', 'spirv-cross', 'dxc')

TRIPLE = re.compile(r'target triple = "([^"]+)"')


def triple_of(path):
    match = TRIPLE.search(Path(path).read_text(encoding='utf-8', errors='replace'))
    return match.group(1) if match else None


def air_version(triple):
    """The air64_vNN prefix, or None when the triple is not an AIR target."""
    match = re.match(r'air64_v(\d+)-', triple or '')
    return int(match.group(1)) if match else None


def present(tools):
    return [name for name in tools if shutil.which(name)]


def judge(triple, air_tools, spirv_tools):
    """Return (rows, verdict) where rows are (check, ok, detail)."""
    version = air_version(triple)
    rows = []
    rows.append(('triple is an AIR target', version is not None, triple or 'missing'))
    rows.append(('AIR toolchain present', bool(air_tools),
                 ', '.join(air_tools) if air_tools else 'none of ' + ', '.join(AIR_TOOLS)))
    rows.append(('SPIR-V toolchain present', bool(spirv_tools),
                 ', '.join(spirv_tools) if spirv_tools else 'none of ' + ', '.join(SPIRV_TOOLS)))
    if air_tools and version is not None:
        verdict = 'AIR can be built here for air64_v%d' % version
    elif spirv_tools and version is not None:
        verdict = 'the kernel can be lowered to SPIR-V here'
    else:
        verdict = 'no shader tool here: air64_v%d cannot be built on this machine' % (version or 0)
    return rows, verdict


def selftest():
    rows, verdict = judge('air64_v28-apple-macosx26.0.0', [], [])
    assert air_version('air64_v28-apple-macosx26.0.0') == 28
    assert rows[0][1] is True
    assert rows[1][1] is False and rows[2][1] is False
    assert verdict.startswith('no shader tool here'), verdict

    rows, verdict = judge('air64_v28-apple-macosx26.0.0', ['clang'], [])
    assert rows[1][1] is True
    assert verdict == 'AIR can be built here for air64_v28', verdict

    rows, verdict = judge('air64_v28-apple-macosx26.0.0', [], ['glslangValidator'])
    assert verdict == 'the kernel can be lowered to SPIR-V here', verdict

    rows, verdict = judge('x86_64-pc-windows-msvc', [], [])
    assert rows[0][1] is False, rows
    assert air_version('') is None
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    triple = triple_of(SHADER)
    rows, verdict = judge(triple, present(AIR_TOOLS), present(SPIRV_TOOLS))
    failed = 0
    for name, ok, detail in rows:
        print('%-26s %-6s %s' % (name, 'ok' if ok else 'gap', detail))
        failed += 0 if ok else 1
    print(verdict)
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
