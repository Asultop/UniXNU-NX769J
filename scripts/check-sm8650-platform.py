#!/usr/bin/env python3
"""Compile and run the SM8650 shared platform kits against register models.

The production files in 3rds/UniXNU-sm8650-common/kits/Sm8650Platform are
compiled unchanged. Sm8650Gcc.c is built against a minimal host IOKit lock
declaration so its kernel-side compile path and both exported votes run.
ArmSmmu4K.h/.c come from the UniXNU core tree when UNIXNU_TREE is set, from a
sibling UniXNU checkout, or from the archived reference copy in this workspace.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The submodule is authoritative; 3rds/ is the reference snapshot kept beside
# it for audit. Prefer the submodule so the check validates what ships.
SOC = ROOT / 'drivers/Unixnu-sm8650-common'
if not (SOC / 'kits/Sm8650Platform').is_dir():
    SOC = ROOT / '3rds/UniXNU-sm8650-common'
NX769J = Path(__file__).resolve().parents[1]
KITS = SOC / 'kits/Sm8650Platform'
TESTS = ROOT / 'package/tests'


def compiler() -> list[str] | None:
    raw = os.environ.get('CC')
    candidates = [raw] if raw else ['clang', 'gcc', 'cc']
    for candidate in candidates:
        if not candidate:
            continue
        argv = shlex.split(candidate)
        if shutil.which(argv[0]):
            return argv
    return None


def cxx_compiler(cc: list[str]) -> list[str] | None:
    """A C++ driver for the header-only units, derived from the chosen C one."""
    names = {'gcc': 'g++', 'clang': 'clang++', 'cc': 'c++'}
    guess = names.get(Path(cc[0]).name, cc[0] + '++')
    for candidate in (guess, 'c++', 'g++', 'clang++'):
        if shutil.which(candidate):
            return [candidate, *cc[1:]]
    return None


def arm_smmu_dir() -> Path:
    candidates: list[Path] = []
    for env in ('UNIXNU_TREE', 'UNIXNU'):
        value = os.environ.get(env)
        if value:
            candidates.append(Path(value) / 'kits/ArmSmmu4K')
            candidates.append(Path(value) / 'kits/arm-smmu-4k')
    candidates += [
        ROOT.parent / 'UniXNU/kits/ArmSmmu4K',
        Path('/opt/unixnu/kits/ArmSmmu4K'),
        ROOT / '3rds/UniXNU-houji-lonzzi/archive/native/gpu/xnu/native-vm-runtime',
    ]
    for candidate in candidates:
        if (candidate / 'ArmSmmu4K.h').is_file() and (candidate / 'ArmSmmu4K.c').is_file():
            return candidate
    raise SystemExit('ArmSmmu4K.h/.c not found; set UNIXNU_TREE to the UniXNU checkout')


def build_and_run(cc: list[str], name: str, sources: list[str], includes: list[Path],
                  room: Path, header_dir: Path | None = None, standard: str = 'c11',
                  link_flags: list[str] | None = None) -> None:
    exe = room / name
    base = [*cc, '-std=' + standard, '-Wall', '-Wextra', '-Werror', '-O1', '-g']
    if header_dir is not None:
        base += ['-I', str(header_dir)]
    for include in includes:
        base += ['-I', str(include)]
    for sanitize in (True, False):
        flags = list(base)
        if sanitize:
            flags += ['-fsanitize=address,undefined']
        done = subprocess.run(flags + (link_flags or []) + sources + ['-o', str(exe)],
                              capture_output=True, text=True)
        if done.returncode == 0:
            break
        if sanitize:
            continue
        sys.stderr.write(done.stdout + done.stderr)
        raise SystemExit(f'compile failed: {name}')
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    sys.stderr.write(run.stderr)
    print(run.stdout.strip())
    if run.returncode != 0 or 'PASS' not in run.stdout:
        raise SystemExit(f'host test failed: {name}')


def main() -> int:
    cc = compiler()
    if not cc:
        raise SystemExit('No C compiler found (set CC to clang or gcc)')
    arm = arm_smmu_dir()
    with tempfile.TemporaryDirectory(prefix='sm8650-platform-') as tmp:
        room = Path(tmp)
        build_and_run(
            cc, 'sm8650-platform-tests',
            [
                str(TESTS / 'Sm8650PlatformTests.c'),
                str(KITS / 'Sm8650AppsSmmu.c'),
                str(KITS / 'Sm8650GeniUart.c'),
                str(KITS / 'Sm8650QupDma.c'),
                str(arm / 'ArmSmmu4K.c'),
            ],
            [KITS, arm], room,
        )
        build_and_run(
            cc, 'sm8650-video-tests',
            [str(TESTS / 'Sm8650VideoCcTests.c'), str(KITS / 'Sm8650VideoCc.c')],
            [KITS], room,
        )
        build_and_run(
            cc, 'sm8650-boot-reset-tests',
            [str(TESTS / 'Sm8650BootResetTests.c')],
            [TESTS], room, link_flags=['-pthread'],
        )
        build_and_run(
            cc, 'sm8650-smmu-bypass-tests',
            [str(TESTS / 'Sm8650SmmuBypassTests.c')],
            [TESTS], room,
        )
        stub = room / 'IOKit'
        stub.mkdir()
        (stub / 'IOLocks.h').write_text(
            '/* Host test declaration for the production kernel lock calls. */\n'
            '#ifndef IOKIT_IOLOCKS_H\n#define IOKIT_IOLOCKS_H\n'
            'typedef struct IOLock IOLock;\n'
            'IOLock *IOLockAlloc(void);\n'
            'void IOLockFree(IOLock *);\n'
            'void IOLockLock(IOLock *);\n'
            'void IOLockUnlock(IOLock *);\n'
            '#endif\n'
        )
        build_and_run(
            cc, 'sm8650-gcc-tests',
            [str(TESTS / 'Sm8650GccTests.c'), str(KITS / 'Sm8650Gcc.c')],
            [KITS], room, header_dir=room,
        )
        # Sm8650SmmuInherit reads a register model, so its fixture runs here too.
        build_and_run(
            cc, 'sm8650-smmu-inherit-tests',
            [str(KITS / 'tests/Sm8650SmmuInherit.c'), str(KITS / 'Sm8650SmmuInherit.c')],
            [KITS], room,
        )
        cxx = cxx_compiler(cc)
        if cxx is None:
            raise SystemExit('No C++ compiler found for the header-only kits (set CC)')
        # Sm8650Watchdog.h is header-only, so its fixture is the compile check.
        build_and_run(cxx, 'sm8650-watchdog-tests',
                      [str(KITS / 'tests/Sm8650Watchdog.cpp')], [KITS], room, standard='c++17')
        # The DPU qualifier consumes Sm8650Mdss.h, so it proves the catalogue maps
        # into a real layout and that the gate refuses every deviation it names.
        build_and_run(cxx, 'nx769j-dpu-qualify-tests',
                      [str(NX769J / 'package/tests/DpuQualify.cpp')], [KITS], room, standard='c++17')
    print('PASS: sm8650 shared platform host checks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
