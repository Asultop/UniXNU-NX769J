#!/usr/bin/env python3
"""Only the D94AP fileset needs the shared RELEASE layout reference."""
import os
from pathlib import Path
import subprocess
import sys


if __name__ == '__main__':
    if os.environ['XNU_KERNEL_CHAINED_FIXUPS'] == '1':
        reference = Path(__file__).with_name('build-fileset-release-reference.py')
        subprocess.run([sys.executable, reference, '--tree', '.', '--lto'], check=True)
    else:
        print('Standalone kernel uses threaded starts. No fileset reference required.')
