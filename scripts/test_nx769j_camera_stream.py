#!/usr/bin/env python3
"""Run the NX769J stream and UVC frame checks without a camera device."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class CameraStreamTests(unittest.TestCase):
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
