#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run each governor scenario with fresh kernel globals and simulated MMIO."""
from pathlib import Path
import subprocess
import sys
import tempfile


SCENARIOS = ('late-governor', 'fixed-late', 'fixed-disabled', 'secondary-failed',
             'report-only', 'no-delta', 'thermal-hold', 'thermal-late')


def main(compiler):
    source = Path(__file__).resolve().with_name('CpuDvfsSmp.cpp')
    with tempfile.TemporaryDirectory(prefix='nx769j-cpu-smp-') as tmp:
        binary = Path(tmp) / 'cpu-dvfs-smp'
        subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        str(source), '-o', str(binary)], check=True)
        for scenario in SCENARIOS:
            subprocess.run([str(binary), scenario], check=True)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'c++')
