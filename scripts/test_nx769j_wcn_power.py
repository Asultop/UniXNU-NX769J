"""Exercise the WCN lease manager without accessing hardware."""
import os
from pathlib import Path
from struct import pack
import subprocess
import tarfile
import tempfile
import unittest

if __package__:
    from . import nx769j_stock_fdt, nx769j_wifi
else:
    import nx769j_stock_fdt
    import nx769j_wifi

ROOT = Path(__file__).resolve().parents[1]


class WcnPowerTests(unittest.TestCase):
    def test_ownership(self):
        package = ROOT / 'package'
        flags = ['-Wall', '-Wextra', '-Werror']
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp) / 'QcomRpmh.o'
            exe = Path(tmp) / 'wcn.exe'
            subprocess.run([os.getenv('CC', 'gcc'), '-std=c11', *flags, '-c',
                            package / 'QcomRpmh.c', '-o', obj], check=True)
            subprocess.run([os.getenv('CXX', 'c++'), '-std=c++17', '-pthread', *flags,
                            package / 'Nx769jWcnPower.cpp', package / 'tests/Nx769jWcnPower.cpp',
                            obj, '-o', exe], check=True)
            for args in ([], ['bt-only'], ['drv2'], ['drv2-bt'], ['inherited'],
                         ['timeout'], ['lost'], ['drop-timeout'], ['bad-irq'], ['stuck-irq'],
                         ['session'], ['session-busy'], ['session-timeout'], ['session-lost'],
                         ['session-release'], ['owner-checks'], ['owner-stale'],
                         ['owner-ready-loss'], ['owner-issued-loss'], ['owner-report-loss'],
                         ['owner-quiet-loss']):
                with self.subTest(scenario=args):
                    subprocess.run([exe, *args], check=True, timeout=30)

    def test_stock_routes(self):
        paths = [ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb',
                 ROOT / 'out/menu-hardware-20261211-175320/android-abl.dtb']
        trees = {path: path.read_bytes() for path in paths if path.is_file()}
        archive = ROOT / 'out/android-facts-20261217.tar.gz'
        if paths[0] not in trees and archive.is_file():
            # Read the saved FDT directly. Leave all other captured files in place.
            with tarfile.open(archive, 'r:gz') as stored:
                member = stored.getmember('nx769j-facts/vendor-fdt.dtb')
                self.assertTrue(member.isfile())
                with stored.extractfile(member) as stream:
                    trees[paths[0]] = stream.read()
        if not trees:
            self.skipTest('No saved NX769J trees')
        for path in paths:
            if path in trees:
                with self.subTest(tree=path.name):
                    nodes = nx769j_stock_fdt.tree(trees[path])
                    nx769j_wifi.check_radio(nodes)
                    handles = nx769j_stock_fdt.handles(nodes)
                    drv = nx769j_wifi.DRV
                    self.assertEqual(nodes[drv]['qcom,tcs-offset'], pack('>I', 0xd00))
                    self.assertEqual(nodes[drv + '/channel@0']['qcom,tcs-config'],
                                     pack('>10I', 2, 3, 0, 2, 1, 2, 3, 0, 4, 1))
                    bounds = []
                    dedicated = {}
                    for key, target, wlan, bt in nx769j_wifi.RAILS:
                        supply = nodes[nx769j_wifi.RADIO][wlan + '-supply']
                        output = nodes[handles[supply]]
                        bounds.append(tuple(int.from_bytes(output[f'regulator-{side}-microvolt'], 'big')
                                            for side in ('min', 'max')))
                        # Exclude the PMIC overcurrent monitor, which observes
                        # all eight outputs. Check every other supply phandle.
                        consumers = {node for node, props in nodes.items()
                                     if node != '/soc/regulator-ocp-notifier' and
                                     any(k.endswith('-supply') and v == supply for k, v in props.items())}
                        if not bt:
                            self.assertEqual(consumers, {nx769j_wifi.RADIO})
                            dedicated[key] = (target, bounds[-1][1])
                        else:
                            self.assertIn(nx769j_wifi.BT, consumers)
                    # Neither dedicated CNSS target is monotonic for the
                    # full provider range. A prior vote is still required.
                    self.assertEqual(dedicated, {'smpc2': (976000, 1036000),
                                                 'smpi4': (940000, 1004000)})
                    self.assertEqual(bounds, [(low * 1000, high * 1000) for low, high in (
                        (1800, 1800), (1200, 1200), (1776, 1860), (1224, 1348),
                        (904, 1064), (1856, 2000), (500, 1036), (300, 1004))])
        self.assertEqual([bool(bt) for _, _, _, bt in nx769j_wifi.RAILS], [True]*6 + [False]*2)


if __name__ == '__main__':
    unittest.main()
