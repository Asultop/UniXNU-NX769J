#!/usr/bin/env python3
"""Static contract checks for the opt-in NativeGOPPresenter handoff."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DisplayGpuHandoffTests(unittest.TestCase):
    def test_builder_links_one_presenter(self):
        builder = (ROOT / 'scripts/build-gop-legacy-display-27.py').read_text(encoding='utf-8')
        self.assertIn("presenter = gop / 'NativeGOPPresenter.cpp'", builder)
        self.assertIn("compile_cpp(converted_presenter, presenter_obj", builder)
        self.assertIn("Nx769jGpuPresenter.inc", builder)
        self.assertIn("presenter_late = OUT / 'NativeGOPPresenter.late.o'", builder)
        self.assertIn("presenter_late, OUT / 'LegacyDisplayProbe.o'", builder)
        self.assertNotIn("compile_cpp(presenter, OUT / 'NativeGOPPresenter.o'", builder)
        self.assertIn("6260912583decf8c4374085c5021cffa2f59898fd5c2873d75871196839dab66", builder)
        self.assertIn("6e28d74dbf9c4a3df7fcf497e308830b45a7e7fa5d316be13e8af35324d3d3ec", builder)

    def test_presenter_is_gated_and_created_once(self):
        probe = (ROOT / 'package/display/LegacyDisplayProbe.cpp').read_text(encoding='utf-8')
        self.assertIn('PE_parse_boot_argn("sheng-fb-gpu", &gpuHandoff', probe)
        self.assertIn('PE_parse_boot_argn("fb-gpu", &gpuOffer', probe)
        self.assertIn('gpuRequested = gpuHandoff == 1 || (direct == 2 && gpuOffer == 1);', probe)
        self.assertIn('PE_parse_boot_argn("fb-gpu", &gpuOffer', probe)
        self.assertIn('native_gop_presenter_static_init();', probe)
        self.assertEqual(probe.count('native_gop_presenter_static_init();'), 1)
        self.assertNotIn('gpuRequested = gpu == 1;', probe)
        self.assertNotIn('|| gpu ||', probe)
        self.assertEqual(probe.count('presenterAttempted = true;'), 1)
        self.assertLess(probe.index('const bool started = root && nub && startDisplay'),
                        probe.index('presenterAttempted = true;'))
        self.assertIn('native_gop_presenter_set_source(presenter, nub);', probe)
        self.assertLess(probe.index('native_gop_presenter_set_source(presenter, nub);'),
                        probe.index('bool initialized = presenter && presenter->init();'))
        self.assertIn('presenterStarted = attached && presenter->start(home);', probe)
        self.assertIn('gpuPresenter = presenter;', probe)
        self.assertIn('native_gop_gpu_offer(gpuPresenter, display, memory, stride, width, height, format)', probe)
        self.assertIn('return gpuPresenter &&', probe)
        self.assertIn('#include "Nx769jScanoutMode.h"', probe)
        self.assertIn('const unsigned direct = nx769j_scanout_mode();', probe)
        self.assertIn('const unsigned directMode = nx769j_scanout_mode();', probe)
        self.assertNotIn('PE_parse_boot_argn("dpu-scanout"', probe)
        self.assertIn('directMode == 2 && nx769j_dpu_qualify_probe()', probe)
        self.assertIn('#include <libkern/c++/OSBoolean.h>', probe)
        self.assertIn('attached && nx769j_scanout_mode() == 2', probe)
        self.assertIn('display->setProperty("IOMFBYUVSupportKey", kOSBooleanFalse);', probe)
        self.assertIn('display->setProperty("IOMFBRGBMultiPlaneSupportKey", kOSBooleanFalse);', probe)
        self.assertLess(probe.index('display->setProperty("IOMFBYUVSupportKey"'),
                        probe.index('bool started = attached && display->start(nub);'))
        mode = (ROOT / 'package/display/Nx769jScanoutMode.cpp').read_text(encoding='utf-8')
        self.assertEqual(mode.count('PE_parse_boot_argn("dpu-scanout"'), 1)
        self.assertIn('unsigned mode = kNx769jScanoutDefault;', mode)
        self.assertIn('kNx769jScanoutDefault = 0',
                      (ROOT / 'package/display/Nx769jScanoutMode.h').read_text(encoding='utf-8'))
        self.assertNotIn('if (ok && !checked) {\n        checked = true;\n        if (nx769j_dpu_qualify_probe()', probe)

    def test_gpu_stubs_are_weak_fallbacks(self):
        stubs = (ROOT / 'package/gpu/GpuKernelStubs.cpp').read_text(encoding='utf-8')
        self.assertRegex(stubs, r'__attribute__\(\(weak\)\) IOReturn\s+native_gop_handoff_call')
        self.assertRegex(stubs, r'__attribute__\(\(weak\)\) IOMemoryDescriptor \*\s+native_gop_handoff_memory')
        self.assertIn('return kIOReturnUnsupported;', stubs)
        self.assertIn('return nullptr;', stubs)

    def test_board_isolates_dpu_staging_from_gpu_presenter(self):
        board = (ROOT / 'board.toml').read_text(encoding='utf-8')
        self.assertIn('"nx769j-gpu=11", "sheng-gpu-addon=1"', board)
        self.assertNotIn('"sheng-fb-gpu=1", "fb-gpu=1"', board)
        # The parser defaults to zero when the optional argument is omitted.
        self.assertTrue(all(mode == '0' for mode in re.findall(r'"dpu-scanout=([^"]*)"', board)))

    def test_gpu_response_waits_for_latch_and_drops_late_replies(self):
        patch = (ROOT / 'scripts/nx769j_legacy_direct.py').read_text(encoding='utf-8')
        self.assertIn('if(nxDraining && !gpuRequest)', patch)
        self.assertIn('if(nxSplash && !nxDraining && fenceTimer && nx769j_gc_target()', patch)
        self.assertIn('request!=pendingSwapRequest() || !isValidated(request)', patch)
        self.assertIn('nxShowResult(request)', patch)
        direct = (ROOT / 'package/display/Nx769jDirectTarget.inc').read_text(encoding='utf-8')
        self.assertIn('nxPresentPixels(request,target,kBootStride,1116,2480,false)', direct)
        self.assertIn('finishGpuSwap(kIOReturnTimeout)', patch)
        wrapper = (ROOT / 'package/display/Nx769jGpuPresenter.inc').read_text(encoding='utf-8')
        self.assertIn('native_gop_handoff_memory(void) { return nullptr; }', wrapper)
        self.assertIn('task!=__atomic_load_n(&compositor', wrapper)
        self.assertIn('kIOMemoryKernelUserShared', wrapper)


if __name__ == '__main__':
    unittest.main()
