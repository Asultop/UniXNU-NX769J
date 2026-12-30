#!/usr/bin/env python3
"""Run the NX769J stream and UVC frame checks without a camera device."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class CameraStreamTests(unittest.TestCase):
    def test_usb_request_lifetime(self):
        compiler = os.environ.get('CXX') or shutil.which('c++')
        self.assertTrue(compiler, 'C++17 compiler required')
        camera = Path(__file__).resolve().parents[1] / 'package/camera'
        text = (camera/'PadVirtualUvc.cpp').read_text()

        def part(first, stop):
            a = text.index(first)
            return text[a:text.index(stop, a)]

        types = part('constexpr uint32_t kUsbSpeedHigh', 'static uint64_t nowMicroframes()')
        types += part('struct QueuedReq {', 'static uint32_t gUvcStarted;')
        methods = part('    IOLock          *qLock', '    bool init(OSDictionary')
        methods += part('    IOService *HC_CREATE_DEVICE(', '    IOReturn HC_CREATE_PIPE_GATED(')
        methods += part('    uint32_t camForDevice(', '    IOReturn HC_ENABLE_STREAMS_GATED(')
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            (work/'UvcTypes.inc').write_text(types)
            (work/'UvcHandlers.inc').write_text(methods.replace(' override {', ' {'))
            flags = ['-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-UNDEBUG']
            if os.environ.get('NX769J_DRIVER_SANITIZERS') == '1':
                flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
            exe = work/'requests.exe'
            subprocess.run([compiler, *flags, '-I', work, camera/'tests/UvcRequests.cpp', '-o', exe],
                           check=True, timeout=45)
            for name in ('detach', 'length', 'race', 'endpoints'):
                with self.subTest(case=name):
                    subprocess.run([exe, name], check=True, timeout=10)

    def test_dma_completion_and_interleaved_transfers(self):
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
        self.assertTrue(compiler, "Camera stream checks require a C++17 compiler")
        source = Path(__file__).resolve().parents[1] / "package/camera/tests/StreamFrames.cpp"
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "frames.exe"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            source, "-o", exe], check=True)
            subprocess.run([exe], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
