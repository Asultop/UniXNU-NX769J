# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Host validation for the staged NX769J QMI and modem contract."""
import os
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

    def test_mpss_smem(self):
        output = self.run_host_test('mpss_smem', 'Nx769jBaseband.c')
        self.assertIn('PASS: MPSS SMP2P edge and GLINK IPCRTR observation', output)

    def test_mpss_link(self):
        output = self.run_host_test('mpss_link', 'Nx769jBaseband.c',
                                    'Nx769jMpssLink.c', 'redwood_qrtr.c')
        self.assertIn('PASS: MPSS GLINK ownership, IPCRTR and DMS', output)
        self.assertIn('PASS: SERVREG locator and read-only RMTFS', output)

    @unittest.skipUnless(os.environ.get('NX769J_FIRMWARE'), 'local NX769J firmware fixtures')
    def test_mpss_firmware(self):
        root = Path(os.environ['NX769J_FIRMWARE']).resolve()
        official = os.getenv('NX769J_OFFICIAL_ONLY') == '1'
        if os.name == 'nt' and shutil.which('wsl.exe'):
            # Use the Linux target build host's OpenSSL development files.
            # The Windows MinGW used for codec tests has no libcrypto.
            def linux(path):
                return subprocess.check_output(['wsl.exe', '-e', 'wslpath', '-u', str(path)],
                                               text=True, timeout=30).strip()
            subprocess.run(['wsl.exe', '-e', 'env', 'NX769J_FIRMWARE=' + linux(root),
                            f'NX769J_OFFICIAL_ONLY={int(official)}',
                            'python3', '-B', linux(Path(__file__).resolve()),
                            'BasebandTests.test_mpss_firmware'], check=True, timeout=300)
            return
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler required')
        stock = root / 'Official/9008/modem.img'
        hyper = root / 'HyperOS4/Firmware/Firmware/modem.img'
        # Independently reconstructed using pyfatfs and the ELF32 PT_LOADs.
        cases = [
            ([stock, hyper], (1, 49, 151953861, 83165775),
             '2aa7271c8690b904a03de2553ab6e4ccabed33db99c630e5a7bb138c8d32670e'),
            ([hyper], (2, 49, 152241614, 83185222),
             '386d64b4adf66d835895bef59d0a1d60d240c720b74a67b689c7a300916f1007'),
        ]
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'mpss_firmware'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I.', '-Iinclude',
                            'tests/mpss_firmware.c', 'Nx769jBaseband.c', '../battery/adsp/FatVolume.c',
                            '-lcrypto', '-o', exe], cwd=BASEBAND, check=True, timeout=30)
            if official:
                cases = [([stock], *cases[0][1:])]
            for inputs, expected, digest in cases:
                with self.subTest(family=expected[0]):
                    fields = subprocess.check_output([exe, *inputs], text=True, timeout=120).split()
                    self.assertEqual(tuple(map(int, fields[:4])), expected)
                    self.assertLessEqual(int(fields[4]), 10000)
                    self.assertEqual(fields[5], digest)
                    # modemr.jsn and modem_oem/modemuo.jsn match across both releases.
                    self.assertEqual(fields[6:], [
                        '07138bd0e249fa43db4eeb1a4516037db3bfe4bb88285e8c36f594be2b2a4b43',
                        'a72c7f86a7f6d57f12e24a74bd9d17d69487fef651e427c05d7e38d85c904ddc',
                    ])

    def test_stock_modem_contract(self):
        dtb = ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb'
        if not dtb.is_file():
            self.skipTest('saved NX769J vendor DTB is not present')
        nodes = connectivity.tree(dtb.read_bytes())
        connectivity.check_modem(nodes)
        hd = connectivity.Handoff(nodes)
        slave = connectivity.SMP + '/slave-kernel'
        hd.expect(slave, 'qcom,entry-name', b'slave-kernel\0')
        hd.expect(connectivity.MSS, 'interrupt-names',
                  b'wdog\0fatal\0handover\0ready\0stop-ack\0shutdown-ack\0')
        links = nodes[connectivity.MSS]['interrupts-extended']
        self.assertEqual(links[16:], b''.join(hd.ref(slave) + connectivity.cells(bit, 0)
                                               for bit in (0, 2, 1, 3, 7)))
        for name, start, size in [('ipa_fw', 0x9b080000, 0x10000), ('ipa_gsi', 0x9b090000, 0xa000)]:
            node = f'/reserved-memory/{name}_region@{start:x}'
            hd.expect(node, 'reg', connectivity.cells(0, start, 0, size))
            hd.expect(node, 'no-map', b'')
        hd.expect(connectivity.IPA, 'firmware-names', b'ipa_fws\0')
        hd.expect(connectivity.IPA, 'memory-regions', hd.ref('/reserved-memory/ipa_gsi_region@9b090000'))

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
