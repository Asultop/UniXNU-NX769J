#!/usr/bin/env python3
"""Compile the NX769J DPU gate fixture and check its boot-path wiring."""
from nx769j_soc import soc_root
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CXX = next((p for name in ('c++', 'g++', 'clang++') if (p := shutil.which(name))), None)


class DpuQualifyTests(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_host_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / 'DpuQualify.exe'
            subprocess.run([
                CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                '-I', str(soc_root(ROOT) / 'kits/Sm8650Platform'),
                str(ROOT / 'package/tests/DpuQualify.cpp'), '-o', str(program),
            ], check=True, timeout=120)
            result = subprocess.run([str(program)], check=True, capture_output=True,
                                    text=True, timeout=30)
        self.assertIn('matching                 ok               reads=24', result.stdout)
        self.assertRegex(result.stdout, r'dual VIG 558\+558\s+ok\s+reads=31 frames=6 rate=120000')
        self.assertIn('display AHB off          display-ahb      reads= 1', result.stdout)
        self.assertIn('display core off         display-core     reads= 2', result.stdout)
        self.assertRegex(result.stdout, r'R44b command TE\s+ok\s+reads=37 frames=3 rate=60000')
        self.assertIn('refuses 23 deviations', result.stdout)

    def test_boot_path_requires_live_handoff(self):
        probe = (ROOT / 'package/display/dpu/DpuQualifyProbe.cpp').read_text(encoding='utf-8')
        display = (ROOT / 'package/display/LegacyDisplayProbe.cpp').read_text(encoding='utf-8')
        builder = (ROOT / 'scripts/build-gop-legacy-display-27.py').read_text(encoding='utf-8')
        self.assertIn('PE_parse_boot_argn("nx769j-dpu"', probe)
        gate = display.index('if (directMode == 2 && nx769j_dpu_qualify_probe())')
        self.assertLess(gate, display.index('if (nx769j_dpu_pipe_mask() == 3)'))
        paired = display.index('if(!nx769j_paired_refresh_start())return false;')
        start = display.index('nx769j_display_dpu_start();')
        backend = display.index('nx769j_dpu10_backend_probe();')
        self.assertLess(paired, start)
        self.assertIn('native_legacy_refresh_hz()==120', display[paired:start])
        self.assertIn('nx769j_display_dpu_state', display[start:backend])
        self.assertNotIn('else if (nx769j_panel_refresh_start())', display)
        self.assertLess(display.index('if (ok && !checked)'), gate)
        self.assertLess(gate, display.index('    nx769j_display_dpu_start();'))
        self.assertIn("DpuQualifyProbe.o", builder)
        self.assertIn("Sm8650Mdss.h", builder)

    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_probe_syntax(self):
        stubs = {
            'IOKit/IODeviceMemory.h': r'''
#include <stdint.h>
#include <stdio.h>
enum { kIOMapAnywhere = 1u, kIOMapInhibitCache = 2u };
struct IOMemoryMap {
    void *getVirtualAddress();
    void release();
};
struct IODeviceMemory {
    static IODeviceMemory *withRange(uint64_t, uint64_t);
    IOMemoryMap *map(uint32_t);
    void release();
};
#define OSSafeReleaseNULL(object) do { if (object) { (object)->release(); (object) = nullptr; } } while (0)
''',
            'IOKit/IOLib.h': '#pragma once\nvoid IOSleep(unsigned);\n',
            'pexpert/pexpert.h': '#pragma once\nbool PE_parse_boot_argn(const char *, void *, unsigned);\n',
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in stubs.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding='ascii')
            subprocess.run([
                CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-c',
                '-I', str(root), '-I', str(ROOT / 'package/display/dpu'),
                '-I', str(soc_root(ROOT) / 'kits/Sm8650Platform'),
                str(ROOT / 'package/display/dpu/DpuQualifyProbe.cpp'),
                '-o', str(root / 'DpuQualifyProbe.o'),
            ], check=True, timeout=120)


if __name__ == '__main__':
    import sys
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('selftest ok: DPU power, register gate and gated boot wiring')
    sys.exit(not result.result.wasSuccessful())
