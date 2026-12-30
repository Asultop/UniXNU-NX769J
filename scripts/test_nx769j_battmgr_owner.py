#!/usr/bin/env python3
"""Check standalone and combined SMEM and DRV2 ownership without device I/O.

The default test links independent host translation units. To exercise the
real sources use --tree with the prepared 24A446 tree and --ld with ld64.
The optional cross-check writes only temporary objects and a partial link.
"""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
TRANSPORT = ROOT / 'package/battery/transport'
PIL = TRANSPORT / 'PilService.cpp'
Q6 = ROOT / 'package/drivers/Nx769jResidentQ6.cpp'
POWER = ROOT / 'package/drivers/Nx769jPowerOwner.cpp'
BUILDER = ROOT / 'scripts/build-nx769j-battery.py'

DRV2_HOST = r"""
#include <cassert>
#include <cstdio>
#include <cstdint>
void IODelay(unsigned);
#include "ProxyBus.h"

int main() {
    using namespace nx769j_power;
    (void)&probePas;
    uint32_t word = 0;
    RailBus bus{};
    bus.regs = &word;
    AdspVotes unused{};
    assert(appsDrv2.acquire(Drv2::Touch));
    assert(!bus.acquire(unused));
    assert(appsDrv2.finishTouch(0x41600));
    assert(bus.acquire(unused) && bus.touchAddress() == 0x41600);
    assert(appsDrv2.owned(Drv2::Adsp) && !appsDrv2.acquire(Drv2::Wcn));
    bus.release();
    assert(appsDrv2.owned(Drv2::Free) && !word);
}
"""

PIL_HOST = r"""
#include "PilService.cpp"
extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t) {
    assert(false);
    return 0;
}
unsigned *pil_owner() { return &nx769j_smem::localOwner; }
bool pil_enter() { return nx769j_smem::enter(nx769j_smem::Charger); }
void pil_leave() { nx769j_smem::leave(); }
"""

STANDALONE = r"""
#include <cassert>
unsigned *pil_owner();
bool pil_enter();
void pil_leave();
int main() {
    assert(*pil_owner() == 0 && pil_enter() && *pil_owner() == 2);
    pil_leave();
    assert(*pil_owner() == 0);
}
"""

CLIENT = r"""
#include "SmemArbiter.h"
#include <thread>
unsigned *pil_owner();
bool pil_enter();
void pil_leave();
using namespace nx769j_smem;

int main() {
    assert(!preempt && !localOwner && pil_owner() == &localOwner);
    assert(pil_enter() && preempt && localOwner == Charger);
    std::thread survey([] { assert(!enter(Survey) && !preempt && localOwner == Charger); });
    survey.join();
    pil_leave();
    assert(!preempt && !localOwner);
    assert(enter(Survey) && preempt && *pil_owner() == Survey);
    std::thread charger([] { assert(!pil_enter() && !preempt && *pil_owner() == Survey); });
    charger.join();
    leave();
    assert(!preempt && !*pil_owner());
}
"""


class SharedOwner(unittest.TestCase):
    def test_standalone_survey_and_board_owner(self):
        with patch.dict(sys.modules, kernel_target=Mock()), patch.object(sys, 'path', sys.path.copy()):
            builder = runpy.run_path(str(BUILDER))
        sources = [ROOT / src.relative_to(builder['DEVICE']) for src in builder['SOURCES']]
        self.assertEqual(sources.count(POWER), 1)
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / 'survey.cpp'
            client.write_text(DRV2_HOST, encoding='utf-8')
            exe = Path(tmp) / 'drv2.exe'
            subprocess.run([cxx, '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror',
                            '-I', str(TRANSPORT.parent / 'adsp'), str(client), str(POWER),
                            '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=5)

    def test_real_pil_and_separate_client(self):
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('C++ compiler required')
        declarations = re.findall(r'^namespace nx769j_smem \{ unsigned localOwner; \}$',
                                  Q6.read_text(encoding='utf-8'), re.M)
        self.assertEqual(len(declarations), 1)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            flags = [cxx, '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread',
                     '-I', str(TRANSPORT / 'tests/host'), '-I', str(TRANSPORT)]

            def compile_unit(name, text):
                source = work / (name + '.cpp')
                obj = work / (name + '.o')
                source.write_text(text, encoding='utf-8')
                subprocess.run([*flags, '-c', str(source), '-o', str(obj)], check=True)
                return str(obj)

            pil = compile_unit('pil', PIL_HOST)
            standalone = compile_unit('standalone', STANDALONE)
            client = compile_unit('client', CLIENT)
            q6 = compile_unit('q6-owner', declarations[0])
            exe = str(work / 'owner.exe')
            cases = [('standalone', [pil, standalone]), ('pil_first', [pil, q6, client]),
                     ('q6_first', [q6, pil, client])]
            # MinGW cannot resolve a separate strong reference to a COFF weak
            # fallback. The target check below links the real Survey reader.
            if sys.platform != 'win32':
                cases.append(('standalone_reader', [pil, client]))
            for name, objects in cases:
                with self.subTest(link=name):
                    subprocess.run([cxx, '-pthread', *objects, '-o', exe], check=True)
                    subprocess.run([exe], check=True, timeout=5)


def arm64e_check(tree, ld, nm):
    """Use the same compiler recipe and adapter options as the resident build."""
    os.environ.setdefault('UNIXNU_XNU_ARCH', 'arm64e')
    os.environ.setdefault('UNIXNU_IOS_VERSION', '27.0')
    sys.path.insert(0, str(tree / 'scripts'))
    script = runpy.run_path(str(BUILDER))
    if script['TRIPLE'] != 'arm64e-apple-ios27.0':
        raise ValueError('Expected the 24A446 arm64e kernel target')
    relative = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    recipe = json.loads((tree / relative).read_text().strip().rstrip(','))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)

        def build(source, name, resident):
            obj = work / (name + '.o')
            args = script['compile_command'](recipe, obj, source, tree)
            if resident:
                args += ['-I', str(Q6.parent), '-mgeneral-regs-only', '-mstrict-align',
                         '-DNX769J_RESIDENT_IO=1', '-Wno-missing-field-initializers']
            elif source.name in ('Survey.cpp', 'Nx769jBattery.cpp'):
                args.append('-Oz')
            subprocess.run(args, cwd=recipe['directory'], check=True)
            script['check_object'](obj.read_bytes(), obj.name)
            return str(obj)

        def check(name, objects, weak, drv2=False):
            linked = work / (name + '.o')
            subprocess.run([ld, '-Z', '-r', '-arch', 'arm64e', '-platform_version', 'ios', '27.0', '27.0',
                            '-o', str(linked), *objects], cwd=work, check=True)
            symbols = subprocess.check_output([nm, '-m', str(linked)], text=True).splitlines()
            owners = [s for s in symbols if s.endswith(' __ZN11nx769j_smem10localOwnerE')]
            if (len(owners) != 1 or '(__DATA,' not in owners[0] or
                    ' external ' not in owners[0] or (' weak ' in owners[0]) != weak):
                raise ValueError(f'{name} expected exactly one owner, weak={weak}, found {owners}')
            if drv2:
                power = [s for s in symbols if s.endswith(' __ZN12nx769j_power8appsDrv2E')]
                if (len(power) != 1 or '(__DATA,' not in power[0] or
                        ' external ' not in power[0] or ' weak ' in power[0]):
                    raise ValueError(f'{name} expected exactly one strong DRV2 owner, found {power}')
                print(name, power[0])
            print(name, owners[0])

        q6 = build(Q6, 'resident', True)
        pil = build(PIL, 'pil', True)
        sources = [ROOT / src.relative_to(script['DEVICE']) for src in script['SOURCES']]
        standalone = [build(src, src.stem, False) for src in sources]
        archive = work / 'libNX769JBattery.a'
        script['write_archive'](archive, standalone)
        power = build(POWER, 'resident-power', True)
        clients = [obj for src, obj in zip(sources, standalone) if src != POWER]
        check('standalone', [standalone[sources.index(PIL)]], True)
        check('battery_service', ['-force_load', archive], True, drv2=True)
        check('resident_only', [q6, power], False, drv2=True)
        check('pil_first', [pil, q6], False)
        check('q6_first', [q6, pil], False)
        check('battery_with_q6', ['-force_load', archive, q6], False, drv2=True)
        check('resident_first', [power, q6, *clients], False, drv2=True)
        check('survey_first', [*clients, q6, power], False, drv2=True)


if __name__ == '__main__':
    if '--tree' in sys.argv[1:]:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--tree', required=True, type=Path)
        parser.add_argument('--ld', required=True)
        parser.add_argument('--nm', default='llvm-nm')
        options = parser.parse_args()
        arm64e_check(options.tree.resolve(), options.ld, options.nm)
    else:
        unittest.main()
