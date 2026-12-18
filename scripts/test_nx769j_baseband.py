# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host validation for the staged NX769J QMI and modem contract."""
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import nx769j_connectivity as connectivity
else:
    import nx769j_connectivity as connectivity

ROOT = Path(__file__).resolve().parents[1]
BASEBAND = ROOT / 'package/baseband'


class BasebandTests(unittest.TestCase):
    def test_isolated_target_recipe(self):
        build = runpy.run_path(str(ROOT / 'scripts/build-nx769j-baseband.py'))
        record = dict(directory=str(ROOT), file='kern_exec.c', arguments=[
            'clang', '-c', '-mkernel', '-D', 'KERNEL', '--target=arm64e-apple-ios27.0',
            'kern_exec.c', '-o', 'kern_exec.o', '-I', '.', '-MMD', '-MP',
            '-MF', 'kern_exec.d', '-MJkern_exec.json', '-MT', 'kern_exec.o',
            '--serialize-diagnostics', 'kern_exec.dia', '-Xclang', '-Wextra',
        ])
        command = build['compile_command'](record, 'redwood_qmi.c', 'redwood_qmi.o')
        self.assertEqual(command[command.index('-o') + 1], 'redwood_qmi.o')
        self.assertIn('redwood_qmi.c', command)
        self.assertIn(str(ROOT), command)
        self.assertFalse(any('kern_exec' in arg or arg.startswith('-M') for arg in command))
        record['arguments'].append('--target=arm64-apple-ios17.0')
        with self.assertRaises(SystemExit):
            build['compile_command'](record, 'redwood_qmi.c', 'redwood_qmi.o')

    def run_host_test(self, name, *sources):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / name
            command = [cc, '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                       '-pthread', '-I.', '-Iinclude', f'tests/{name}.c', 'redwood_qmi.c',
                       *sources, '-o', str(exe)]
            subprocess.run(command, cwd=BASEBAND, check=True, timeout=30)
            result = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=5)
            return result.stdout

    def test_qmi_codec(self):
        self.assertIn('PASS: QMI response TLV', self.run_host_test('qmi_codec'))

    def test_qrtr_qmi(self):
        output = self.run_host_test('qrtr_qmi', 'redwood_qrtr.c', 'Nx769jBaseband.c')
        self.assertIn('PASS: QRTR v1, QMI DMS transaction', output)

    def test_stock_modem_contract(self):
        dtb = ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb'
        if not dtb.is_file():
            self.skipTest('saved NX769J vendor DTB is not present')
        nodes = connectivity.tree(dtb.read_bytes())
        connectivity.check_modem(nodes)

    def test_portable_qmi_boundary(self):
        source = (ROOT / 'package/baseband/redwood_qmi.c').read_text(encoding='utf8')
        header = (ROOT / 'package/baseband/include/sys/redwood_qmi.h').read_text(encoding='utf8')
        self.assertIn('redwood_qmi_encode', header)
        self.assertIn('redwood_qmi_decode', header)
        for nonportable in ('SM8750', 'Mav25', 'IPA v5.5', '0x26'):
            self.assertNotIn(nonportable, source)
            self.assertNotIn(nonportable, header)


if __name__ == '__main__':
    unittest.main()
