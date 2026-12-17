#!/usr/bin/env python3
"""Compile and run the NativeMetal render-worker scheduling fixture."""
from __future__ import annotations

import os
import posixpath
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'package/gpu/metal/bridge/render_worker_scheduling_host.cpp'


def compiler() -> tuple[list[str], str] | None:
    if os.name == 'nt':
        wsl = shutil.which('wsl')
        if wsl:
            for candidate in ('clang++', 'g++'):
                probe = subprocess.run([wsl, '--exec', 'sh', '-lc', f'command -v {candidate}'],
                                       capture_output=True, text=True)
                if probe.returncode == 0:
                    return [wsl, '--exec', candidate], 'wsl'
    for candidate in ('clang++', 'g++', 'c++'):
        found = shutil.which(candidate)
        if found:
            return [found], 'native'
    return None


class RenderWorkerTests(unittest.TestCase):
    def test_scheduling_policy(self):
        selected = compiler()
        if selected is None:
            self.skipTest('C++ compiler required')
        command, host = selected
        with tempfile.TemporaryDirectory(prefix='nx769j-render-worker-') as temporary:
            room = Path(temporary)
            if host == 'wsl':
                wsl = command[0]
                def wsl_path(path: Path) -> str:
                    return subprocess.check_output([wsl, '--exec', 'wslpath', '-a', str(path)], text=True).strip()
                binary = posixpath.join(wsl_path(room), 'render-worker')
                source = wsl_path(SOURCE)
                runner = [wsl, '--exec', binary]
            else:
                binary = str(room / 'render-worker')
                source = str(SOURCE)
                runner = [binary]
            subprocess.run([*command, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-UNDEBUG', source, '-o', binary], check=True)
            subprocess.run(runner, check=True, timeout=10)
        print('NX769J render-worker host test passed')


if __name__ == '__main__':
    unittest.main()
