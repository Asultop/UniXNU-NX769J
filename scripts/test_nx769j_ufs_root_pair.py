"""Run the paired reader against the selected ShengUfs command implementation."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-sheng-ufs.py'))


class PairTransport(unittest.TestCase):
    @unittest.skipUnless(os.getenv('SHENG_UFS_SOURCE') and shutil.which('c++'),
                         'set SHENG_UFS_SOURCE to the pinned driver tree and install a C++ compiler')
    def test_controller_and_recovery(self):
        source = Path(os.environ['SHENG_UFS_SOURCE']).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            BUILD['stage_source'](source, work)
            commands = work / 'RootCommands.h'
            commands.write_text(BUILD['resident_commands'](commands.read_text()))
            # Use the catalog's MMIO, polling and DMA shim up to its public
            # wrappers. Only the bridge lacks the production dmaBytes field.
            bridge = (source/'tests/RootCommandsBridge.cpp').read_text()
            bridge = bridge[:bridge.index('#include "../RootCommands.h"')]
            self.assertIn('void *lock; };', bridge)
            bridge = bridge.replace('void *lock; };','void *lock; uint32_t dmaBytes; };')
            (work/'Bridge.h').write_text(bridge.replace('#include "../','#include "'))
            exe = work / 'pair'
            flags = shlex.split(os.getenv('CXXFLAGS',''))
            subprocess.run([os.getenv('CXX','c++'), '-std=c++17', '-O2', '-Wall', '-Werror',
                            '-Wno-unused-function', '-Wno-unused-variable', '-I',work,'-I', source,
                            '-DNX769J_UFS_ROOT_PAIR=1', *flags, '-UNDEBUG',
                            ROOT/'package/tests/Nx769jRootPair.cpp', '-o',exe], check=True)
            subprocess.run([exe],check=True,timeout=20)


if __name__=='__main__':
    unittest.main()
