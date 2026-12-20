# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the production MPSS worker with platform calls and media stubbed."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'package'
BASEBAND = PACKAGE / 'baseband'


class MpssWorkerTests(unittest.TestCase):
    def test_modem_power(self):
        compiler = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++17 compiler required')
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / 'power.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            PACKAGE / 'tests/Nx769jMpssPower.cpp', '-o', exe], check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=10)

    def test_worker(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('requires C11, C++17 and pthreads')
        source = (PACKAGE / 'storage/Nx769jMpssWorker.cpp').read_text(encoding='utf8')
        # Strip XNU includes. Substitute a host fence for the ARM64 load barrier.
        body = re.sub(r'^#include <[^>]+>$', '', source, flags=re.MULTILINE)
        arm = '__asm__ volatile("dmb oshld" ::: "memory");'
        self.assertEqual(body.count(arm), 1)
        body = body.replace(arm, '__atomic_thread_fence(__ATOMIC_ACQUIRE);')
        self.assertIn('#include "Nx769jMpssReader.h"', body)
        self.assertIn('#include "Nx769jMpssHandoff.h"', body)
        out = ROOT / 'out/r33-mpss'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp)
            env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp)
            (work / 'Worker.inc').write_text(body, encoding='utf8')
            # The harness supplies Reader. The actual handoff, observer, GLINK,
            # router and QMI code compile unchanged.
            (work / 'Nx769jMpssReader.h').write_text('#pragma once\n', encoding='utf8')
            (work / 'Nx769jMpssTarget.h').write_text('#pragma once\n', encoding='utf8')
            flags = ['-Wall', '-Wextra', '-Werror', '-O1', '-pthread',
                     '-I', work, '-I', PACKAGE / 'storage', '-I', BASEBAND / 'include',
                     '-I', PACKAGE / 'battery/transport/tests/host']
            objects = []
            for stem in ('Nx769jBaseband', 'Nx769jMpssLink', 'redwood_qrtr', 'redwood_qmi'):
                obj = work / (stem + '.o')
                subprocess.run([cc, '-std=gnu11', *flags, '-c', BASEBAND / (stem + '.c'),
                                '-o', obj], cwd=work, env=env, check=True, timeout=30)
                objects.append(obj)
            exe = work / 'worker.exe'
            subprocess.run([cxx, '-std=c++17', *flags, PACKAGE / 'tests/Nx769jMpssWorker.cpp',
                            *objects, '-o', exe], cwd=work, env=env, check=True, timeout=30)
            log = subprocess.check_output([exe], cwd=work, env=env, text=True, timeout=15)
            self.assertIn('PASS: MPSS worker lifecycle', log)
            self.assertIn('NX769J MPSS retired grant retained', log)
            self.assertIn('NX769J MPSS smem n=1 valid=1', log)
            self.assertIn('NX769J MPSS inventory status=0 family=1', log)
            self.assertIn('ready=1 channel=1 dms=1', log)


if __name__ == '__main__':
    unittest.main()
