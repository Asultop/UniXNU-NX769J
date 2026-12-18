"""Run the production wireless worker against host VFS and scheduler fixtures."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import nx769j_wifi_payload as payload


class WifiWorkerTests(unittest.TestCase):
    def test_worker(self):
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('requires a C++17 compiler')
        source = (ROOT / 'package/WifiWorker.cpp').read_text(encoding='utf8')
        # Preserve every statement and the actual platform, network and file includes.
        body, count = re.subn(r'^#include <[^>]+>$', '', source, flags=re.MULTILINE)
        self.assertEqual(count, 10)
        fixtures = {name: bytes([i]) * (16 + i)
                    for i, name in enumerate(('amss.bin', 'm3.bin', 'board.bin', 'regdb.bin'), 1)}
        sizes = {name: len(data) for name, data in fixtures.items()}
        pins = {name: hashlib.sha256(data).hexdigest() for name, data in fixtures.items()}
        with patch.dict(payload.SIZES, sizes), patch.dict(payload.PINS, pins):
            manifest = payload.firmware_header()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'Worker.inc').write_text(body, encoding='utf8')
            (work / 'Nx769jWifiFiles.inc').write_text(manifest, encoding='utf8')
            # Unused transport geometry. There is no PCIe or hardware interaction.
            (work / 'Nx769jWifiProfile.inc').write_text(
                'constexpr uint32_t rid=0,sid=0,its_device=0,memory_base=0,memory_bytes=0,'
                'dma_base=0,dma_bytes=0,msi_bytes=4096;\n', encoding='utf8')
            exe = work / 'worker.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            '-I', work, '-I', ROOT / 'package', '-I', ROOT / 'drivers/Ath12kWifi/include',
                            ROOT / 'package/tests/WifiWorker.cpp',
                            '-lcrypt32' if os.name == 'nt' else '-lcrypto', '-o', exe], check=True)
            log = subprocess.check_output([exe], text=True, timeout=10)
            self.assertIn('PASS: WifiWorker', log)


if __name__ == '__main__':
    unittest.main()
