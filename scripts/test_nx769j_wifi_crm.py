"""Exercise the PCIe CRM lease offline and check the saved Android inputs."""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import nx769j_wifi_icc as icc
else:
    import nx769j_wifi_icc as icc

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / 'out/ios27/ram37-startup'
MODULES = {
    'O': ('c9d97252c244f89dd54b777716e05a2a6352300bbbd0d334f552e1ce8412cc4b',
          'f20efba2b0bf4e9b3e8605e4e23e64c2e2743e24cc40274a73e8637ec82bd029'),
    'H': ('dd151fb4f5b344bc68fc7d3b90ce810376b228b01eba66f82456e60e8798417b',
          '9bc6150fbf2e5727cec647f7a4a47d07049f8f1fcf468edec1526a5c86682fd3'),
}


class WifiCrmTests(unittest.TestCase):
    def test_worker_lease(self):
        compiler = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('requires a C++17 compiler')
        work = ROOT / 'out/r32-wifi'
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            exe = Path(directory) / 'crm.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            ROOT / 'package/tests/WifiCrm.cpp', '-o', exe], check=True,
                           env=dict(os.environ, TEMP=directory, TMP=directory, TMPDIR=directory))
            subprocess.run([exe], check=True)

    def saved(self, path):
        if not path.is_file():
            self.skipTest(f'Missing {path}')
        return path.read_bytes()

    def test_saved_gen3_ceiling(self):
        trees = ('O0x8b5cac', 'O0x944ad2', 'O0x9d45ef', 'O0xa624a5',
                 'H0x8d1cac', 'H0x960abc', 'H0x9f05c3', 'H0xa7e46d')
        for path in (ROOT / 'out/menu-hardware-20261211-175320/android-abl.dtb',
                     *(SAVED / f'{name}.dtb' for name in trees)):
            with self.subTest(tree=path.name):
                nodes = icc.tree(self.saved(path))
                icc.check_tree(nodes)
                rows = list(struct.iter_unpack('>III', nodes[icc.RC]['qcom,bw-scale']))
                self.assertEqual(rows, [(64, 64, 19200000), (64, 64, 19200000),
                                        (256, 256, 100000000)])
                self.assertTrue(nodes[icc.RC]['qcom,pcie-sm-seq'])

    def test_saved_crm_and_voter(self):
        for key, (crm_hash, voter_hash) in MODULES.items():
            with self.subTest(release=key):
                crm = self.saved(SAVED / f'{key}crm.ko')
                voter = self.saved(SAVED / f'{key}icc-bcm-voter.ko')
                self.assertEqual(sha256(crm).hexdigest(), crm_hash)
                self.assertEqual(sha256(voter).hexdigest(), voter_hash)
                # Pinned crm.ko .data chn_regs, hw_drv_{perf_ol,bw_vote}_vcd_regs.
                self.assertEqual(struct.unpack_from('<4I', crm, 18440 + 0x788 + 48),
                                 (0x1000, 0x1020, 0x1040, 4))
                self.assertEqual(struct.unpack_from('<9I', crm, 18440 + 0x7c8),
                                 (0x200, 0x200, 4, 0, 0x40, 0x80, 0x600, 0x640, 4))
                self.assertEqual(struct.unpack_from('<9I', crm, 18440 + 0x7f0),
                                 (0x200, 0x200, 4, 0xc0, 0x140, 0x680, 0x700, 0x780, 4))
                # .text + 0x844 before crm_write_bw_vote. OR x << 14 into y,
                # then OR both commit and valid (0x60000000).
                self.assertEqual(voter[4864 + 0x844:4864 + 0x84c],
                                 bytes.fromhex('4939092a29050332'))

    def test_saved_bcm_scaling(self):
        for key in MODULES:
            with self.subTest(release=key):
                blob = self.saved(SAVED / f'{key}qnoc-pineapple.ko')
                icc.check_module(blob)
                data = blob[9016:391192]
                reloc = {off: add for off, info, add in
                         struct.iter_unpack('<QQq', blob[396816:421320]) if info & 0xffffffff == 257}
                # Pinned BCM addresses, default scale (1000), enable and perf
                # masks, node channel count and bus width.
                for name, off, enable, channels, width in (
                        ('SN4', 0x5b798, 0, 1, 16), ('SH0', 0x2c6d0, 0, 4, 16),
                        ('SH1', 0x2c788, 1, 1, 16), ('ACV', 0x3f530, 1, 4, 4),
                        ('MC0', 0x3f5e8, 0, 4, 4)):
                    self.assertTrue(blob.startswith(name.encode() + b'\0', 391192 + reloc[off]))
                    self.assertEqual(struct.unpack_from('<QII', data, off + 0x60), (0, enable, 0))
                    node = reloc[off + 0xb0]
                    self.assertEqual(struct.unpack_from('<HH', data, node + 0x10c), (channels, width))


if __name__ == '__main__':
    unittest.main()
