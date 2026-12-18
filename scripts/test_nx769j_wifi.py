"""Offline PCIe0 handoff checks. Never access a controller from the host."""
from pathlib import Path
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_wifi as wifi
    from .nx769j_cdc_boot import ObserverText
    from .test_nx769j_stock_fdt import u32, string
else:
    import nx769j_wifi as wifi
    from nx769j_cdc_boot import ObserverText
    from test_nx769j_stock_fdt import u32, string


inputs = importlib.import_module((__package__ + '.' if __package__ else '') + 'prepare-nx769j-wifi-inputs')


class WifiTests(unittest.TestCase):
    def test_kiwi_release(self):
        root = Path(__file__).resolve().parents[1]
        public = root / 'out/r29-wifi/firmware'
        modem = Path(os.environ.get('NX769J_FIRMWARE', 'D:/FastBOOT/NX769J')) / 'HyperOS4/Firmware/Firmware/modem.img'
        if not modem.is_file() or not (public / 'm3.bin').is_file():
            self.skipTest('requires the HyperOS4 release and WCN7850 hw2.0 firmware')
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'candidate'
            files = inputs.stage_kiwi(modem, public, dest)
            self.assertEqual({name: item['bytes'] for name, item in files.items()},
                             {'amss.bin': 6365248, 'board.bin': 88704, 'm3.bin': 299660, 'regdb.bin': 24278})
            self.assertEqual((dest / 'Notice.txt').read_bytes(), (public / 'Notice.txt').read_bytes())
            (dest / 'm3.bin').write_bytes(b'wrong firmware')
            with self.assertRaises(ValueError):
                inputs.stage_kiwi(modem, dest, Path(tmp) / 'bad')
            self.assertFalse((Path(tmp) / 'bad').exists())

    def test_transport(self):
        root = Path(__file__).resolve().parents[1]
        dtbs = [root / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb',
                root / 'out/menu-hardware-20261211-175320/android-abl.dtb']
        profiles = [inputs.build(path) for path in dtbs if path.is_file()]
        if not profiles:
            self.skipTest('saved Android trees unavailable')
        report, header = profiles[0]
        for path in dtbs:
            if path.is_file():
                radio = inputs.stock_fdt.tree(path.read_bytes())[wifi.RADIO]
                self.assertEqual(radio['reg-names'], b'smmu_iova_ipa\0')
                self.assertEqual(inputs.u32s(radio['reg']), [0xb0000000, 0x10000])
        for other, generated in profiles:
            self.assertEqual(report['transport'], other['transport'])
            self.assertEqual(header, generated)
        nodes = inputs.stock_fdt.tree(next(path for path in dtbs if path.is_file()).read_bytes())
        for path, prop in ((wifi.RC, 'ranges'), (wifi.RC, 'msi-map'),
                           (inputs.ENDPOINT, 'qcom,iommu-group'), (inputs.ENDPOINT, 'memory-region'),
                           (inputs.GROUP, 'qcom,iommu-dma-addr-pool'), (inputs.GROUP, 'qcom,iommu-geometry'),
                           (inputs.GROUP, 'qcom,iommu-msi-size')):
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                inputs.transport({**nodes, path: {**nodes[path], prop: bytes(len(nodes[path][prop]))}})
        cxx = shutil.which('c++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'Nx769jWifiProfile.inc').write_text(header, encoding='utf8')
            exe = Path(tmp) / 'transport.exe'
            driver = root / 'drivers/Ath12kWifi'
            staged = inputs.stage_pci(Path(tmp))
            flags = []
            if pinned := os.environ.get('NX_WIFI_PINNED'):
                # Linux hosts need errno definitions before the shim shadows linux/errno.h.
                flags += ['-DNX_WIFI_PCI', '-Wl,--gc-sections']
                for source in (staged, root / 'package/tests/WifiTransportPci.c'):
                    obj = Path(tmp) / (source.stem + '.o')
                    subprocess.run(['clang', '-std=gnu11', '-ffunction-sections', '-D_POSIX_C_SOURCE=200809L',
                                    '-include', 'asm-generic/errno.h', '-Wno-macro-redefined',
                                    '-I', pinned, '-I', str(driver / 'shim/include'), '-I', str(driver / 'include'),
                                    '-I', str(driver / 'src'), '-c', str(source), '-o', str(obj)], check=True)
                    flags.append(str(obj))
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', tmp,
                            '-I', str(driver / 'include'), *flags,
                            str(root / 'package/tests/WifiTransport.cpp'), '-o', str(exe)], check=True)
            subprocess.run([exe], check=True, timeout=5)

            package = root / 'package'
            link = Path(tmp) / 'pcie-link.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', tmp,
                            '-I', driver / 'include', package / 'WifiPcieLink.cpp',
                            package / 'tests/WifiPcieLink.cpp', '-o', link], check=True)
            for scenario in ('normal', 'denied', 'ipa', 'clocks', 'reference', 'reset', 'warm', 'phy',
                             'lost', 'pipe', 'atu', 'link', 'dll', 'foreign', 'window', 'endpoint',
                             'active', 'crs', 'size', 'withdraw'):
                with self.subTest(link=scenario):
                    subprocess.run([link, scenario], check=True, timeout=5)
            rpmh = Path(tmp) / 'rpmh.o'
            subprocess.run([os.getenv('CC', 'gcc'), '-std=c11', '-c', package / 'QcomRpmh.c',
                            '-o', rpmh], check=True)
            runtime = Path(tmp) / 'runtime.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread',
                            '-I', tmp, '-I', driver / 'include', *flags, rpmh,
                            package / 'Nx769jWcnPower.cpp', package / 'WifiRuntime.cpp',
                            package / 'tests/WifiRuntime.cpp', '-o', runtime], check=True)
            for scenario in ('normal', 'poll', 'poll-alias', 'link', 'bhi', 'no-rom', 'rddm', 'memory', 'control',
                             'master', 'driver', 'msi', 'msi32', 'masked32', 'sync', 'double-free', 'timeout',
                             'stuck', 'release'):
                with self.subTest(scenario=scenario):
                    subprocess.run([runtime, scenario], check=True, timeout=5)

    def test_firmware_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            pins = {}
            manifest = Path(tmp) / 'manifest.json'
            for name in ('amss.bin', 'm3.bin', 'board.bin', 'regdb.bin'):
                (Path(tmp) / name).write_bytes(name.encode())
                pins[name] = hashlib.sha256(name.encode()).hexdigest()
            manifest.write_text(json.dumps(pins))
            self.assertEqual(inputs.firmware(manifest)['amss.bin']['bytes'], 8)
            (Path(tmp) / 'board.bin').write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                inputs.firmware(manifest)
            pins.pop('regdb.bin')
            manifest.write_text(json.dumps(pins))
            with self.assertRaisesRegex(ValueError, 'firmware set'):
                inputs.firmware(manifest)

    def binding(self):
        nodes = {
            wifi.GCC: {'compatible': string('qcom,pineapple-gcc') + string('syscon'),
                       'reg': u32(0x100000, 0x1f4200), 'phandle': u32(1)},
            wifi.CORE: {'reg': u32(0x16b004, 4), 'compatible': string('qcom,gdsc'),
                        'regulator-name': string('gcc_pcie_0_gdsc')},
            wifi.PHY: {'reg': u32(0x16c000, 4), 'compatible': string('qcom,gdsc'),
                       'regulator-name': string('gcc_pcie_0_phy_gdsc'), 'phandle': u32(2)},
            wifi.RC: {'compatible': string('qcom,pci-msm'), 'cell-index': u32(0),
                      'linux,pci-domain': u32(0), 'gdsc-phy-vdd-supply': u32(2),
                      'resets': u32(1, 3, 1, 6), 'perst-gpio': u32(3, 94, 0)},
            wifi.TLMM: {'phandle': u32(3), 'compatible': string('qcom,pineapple-pinctrl')},
            wifi.RADIO: {'compatible': string('qcom,cnss-kiwi'), 'supported-ids': u32(0x1107),
                         'qcom,wlan-rc-num': u32(0), 'wlan-en-gpio': u32(3, 16, 0)},
        }
        return nodes

    def test_binding(self):
        nodes = self.binding()
        wifi.check_handoff(nodes)
        for path, key, bad in ((wifi.GCC, 'reg', u32(0x100000, 0x40000)),
                               (wifi.PHY, 'reg', u32(0x18e000, 4)), (wifi.CORE, 'status', string('disabled')),
                               (wifi.RC, 'gdsc-phy-vdd-supply', u32(1)), (wifi.RC, 'resets', u32(1, 3, 2, 6)),
                               (wifi.RADIO, 'supported-ids', u32(0x1103)), (wifi.RADIO, 'qcom,wlan-rc-num', u32(1)),
                               (wifi.RADIO, 'wlan-en-gpio', u32(3, 80, 0)), (wifi.TLMM, 'phandle', u32(1))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                wifi.check_handoff({**nodes, path: {**nodes[path], key: bad}})

    def test_read_policy(self):
        cxx = shutil.which('c++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('C++ compiler required')
        root = Path(__file__).resolve().parents[1]
        source = root / 'package/tests/WifiPcie.cpp'
        rpmh = root / 'package/QcomRpmh.c'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'wifi.exe'
            flags = ['-std=c++17', '-Wall', '-Wextra', '-Werror']
            if path := os.environ.get('SHENG_UFS_SOURCE'):
                flags += ['-DNX_TEST_SHENG_UFS', '-I', path]
            cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
            if cc:
                # QcomRpmh.c is verified C11 source; compile it as C, not C++.
                obj = Path(tmp) / 'QcomRpmh.o'
                subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-c', str(rpmh), '-o', str(obj)], check=True)
                rpmh_arg = str(obj)
            else:
                flags += ['-Wno-missing-field-initializers']
                rpmh_arg = str(rpmh)
            subprocess.run([cxx, *flags, str(source), rpmh_arg, '-o', str(exe)], check=True)
            subprocess.run([exe], check=True, timeout=5)

    def test_console(self):
        probe = ObserverText()
        line = b'NX769J WIFI gcc status=0 reads=18 core=1 phy=1 off=7f writes=0\n'
        for byte in line:
            probe.console(bytes([byte]))
        self.assertIn(line.decode().strip(), probe.progress.events.values())

    def test_radio_handoff(self):
        nodes = self.binding()
        nodes.update({
            wifi.BT: {'compatible': string('qcom,kiwi'), 'qcom,bt-reset-gpio': u32(3, 17, 0),
                      'qcom,wl-reset-gpio': u32(3, 16, 0), 'qcom,bt-sw-ctrl-gpio': u32(3, 18, 0)},
            wifi.QUP: {'compatible': string('qcom,geni-se-qup'), 'reg': u32(0x8c0000, 0x2000),
                       'clocks': u32(1, 147, 1, 148), 'iommus': u32(5, 0x423, 0),
                       'qcom,iommu-dma-addr-pool': u32(0x40000000, 0x10000000)},
            wifi.UART: {'compatible': string('qcom,msm-geni-serial-hs'), 'reg': u32(0x898000, 0x4000),
                        'clocks': u32(1, 133), 'interrupts-extended': u32(4, 0, 461, 4, 3, 27, 4),
                        'qcom,wakeup-byte': u32(0xfd), 'pinctrl-1': u32(6, 7, 8, 9),
                        'pinctrl-names': b'default\0active\0sleep\0shutdown\0'},
            '/aliases': {'hsuart0': string(wifi.UART)},
            wifi.GIC: {'phandle': u32(4), 'compatible': string('arm,gic-v3')},
            wifi.SMMU: {'phandle': u32(5), 'compatible': string('qcom,qsmmu-v500')},
            wifi.DB: {'compatible': string('qcom,cmd-db'), 'reg': u32(0, 0x81c60000, 0, 0x20000), 'no-map': b''},
        })
        nodes[wifi.TLMM].update({'reg': u32(0xf000000, 0x1000000), '#gpio-cells': u32(2),
                                 'gpio-controller': b'', 'qcom,gpios-reserved': b''})
        nodes[wifi.SMMU].update({'#iommu-cells': u32(2), 'reg': u32(0x15000000, 0x100000), 'dma-coherent': b''})
        nodes[wifi.RC]['dma-coherent'] = b''
        nodes[wifi.ITS] = {'compatible': string('arm,gic-v3-its'), 'phandle': u32(20), 'msi-controller': b'',
                           '#msi-cells': u32(1), 'reg': u32(0x17140000, 0x20000)}
        for i, (path, name) in enumerate(((wifi.ANOC, 'pcie_anoc'), (wifi.MC, 'mc_virt'))):
            nodes[path] = {'compatible': string('qcom,pineapple-' + name), 'phandle': u32(21+i),
                           '#interconnect-cells': u32(1)}
        nodes[wifi.RC].update({
            'reg-names': b'parf\0phy\0dm_core\0elbi\0iatu\0conf\0pcie_sm\0',
            'reg': u32(0x1c00000, 0x3000, 0x1c06000, 0x2000, 0x60000000, 0xf1d, 0x60000f20, 0xa8,
                       0x60001000, 0x1000, 0x60100000, 0x100000, 0x1d07000, 0x7000),
            'wake-gpio': u32(3, 96, 0), 'qcom,pcie-clkreq-gpio': u32(95), 'pinctrl-names': b'default\0sleep\0',
            'pinctrl-0': u32(23, 24, 25), 'iommu-map': u32(0, 5, 0x1400, 1, 0x100, 5, 0x1401, 1),
            'msi-map': u32(0, 20, 0x1400, 1, 0x100, 20, 0x1401, 1), 'interconnect-names': string('icc_path'),
            'interconnects': u32(21, 0x138b, 22, 0x1588)})
        for i, function in enumerate(('gpio', 'pcie0_clk_req_n', 'gpio')):
            path = wifi.TLMM + '/pcie' + str(i)
            nodes[path] = {'phandle': u32(23+i)}
            nodes[path + '/mux'] = {'pins': string(f'gpio{94+i}'), 'function': string(function)}
        nodes[wifi.RADIO].update({'qcom,bt-en-gpio': u32(3, 17, 0), 'qcom,sw-ctrl-gpio': u32(3, 18, 0),
                                  'qcom,wlan-sw-ctrl-gpio': u32(3, 19, 0)})
        for i in range(4):
            path = wifi.TLMM + '/pin' + str(i)
            nodes[path] = {'phandle': u32(6 + i)}
            nodes[path + '/mux'] = {'pins': string(f'gpio{24 + i}'), 'function': string(f'qup2_se6_l{i}')}
        for i, (rail, uv, wlan, bt) in enumerate(wifi.RAILS):
            path = wifi.DRV + '/rpmh-regulator-' + rail
            nodes[path] = {'compatible': string('qcom,rpmh-vrm-regulator'), 'qcom,resource-name': string(rail)}
            nodes[path + '/output'] = {'phandle': u32(10 + i), 'qcom,set': u32(3),
                                       'regulator-min-microvolt': u32(uv - 1000),
                                       'regulator-max-microvolt': u32(uv + 1000)}
            nodes[wifi.RADIO][wlan + '-supply'] = u32(10 + i)
            nodes[wifi.RADIO]['qcom,' + wlan + '-config'] = u32(uv, uv, 0, 0, 1)
            for name in bt:
                nodes[wifi.BT]['qcom,bt-' + name + '-supply'] = u32(10 + i)
                nodes[wifi.BT]['qcom,bt-' + name + '-config'] = u32(uv, uv, 0, 1)
        nodes[wifi.UFS] = {'compatible': string('qcom,ufshc'), 'qcom,vddp-ref-clk-supply': u32(11),
                           'qcom,vddp-ref-clk-max-microamp': u32(100), 'qcom,vccq-parent-supply': u32(13),
                           'qcom,vccq-parent-max-microamp': u32(210000)}
        nodes[wifi.REPEATER] = {'compatible': string('qcom,pmic-eusb2-repeater'), 'vdd18-supply': u32(10)}
        nodes[wifi.WCD] = {'compatible': string('qcom,wcd939x-i2c'), 'vdd-usb-cp-supply': u32(10)}
        nodes[wifi.CODEC] = {'compatible': string('qcom,wcd939x-codec'), 'cdc-vdd-px-supply': u32(11),
                             'cdc-vdd-buck-supply': u32(10), 'cdc-vdd-tx-supply': u32(10), 'cdc-vdd-rx-supply': u32(10)}
        wifi.check_radio(nodes)
        for path in (wifi.UFS, wifi.REPEATER, wifi.WCD, wifi.CODEC):
            for prop in nodes[path]:
                with self.subTest(path=path, prop=prop), self.assertRaisesRegex(ValueError, prop):
                    wifi.check_radio({**nodes, path: {**nodes[path], prop: u32(12)}})
        output = wifi.DRV + '/rpmh-regulator-smpc3/output'
        for path, key, bad in ((wifi.ITS, 'status', string('disabled')), (wifi.TLMM, 'qcom,gpios-reserved', u32(16)),
                               (wifi.SMMU, 'reg', u32(0x3da0000, 0x40000)), (wifi.RC, 'dma-coherent', u32(1)),
                               (output, 'regulator-min-microvolt', u32(916001)), (output, 'qcom,set', u32(1)),
                               (output, 'regulator-max-microvolt', u32(915999)),
                               (output, 'regulator-max-microvolt', u32(916000, 916000)),
                               (wifi.RC, 'msi-map', nodes[wifi.RC]['iommu-map']), (wifi.RC, 'iommu-map-mask', u32(0xff)),
                               (wifi.RC, 'iommu-map', u32(0, 5, 0x1400, 1, 0x100, 5, 0x1400, 1)),
                               (wifi.RC, 'interconnects', u32(21, 0x138b, 21, 0x1588)),
                               (wifi.RC, 'wake-gpio', u32(3, 95, 0)), (wifi.RC, 'reg', bytes(56)),
                               (wifi.TLMM + '/pcie1/mux', 'function', string('gpio')),
                               (wifi.UART, 'interrupts-extended', u32(4, 0, 493, 4, 3, 27, 4)),
                               (wifi.QUP, 'iommus', u32(5, 0x422, 0)), (wifi.UART, 'status', string('disabled')),
                               (wifi.TLMM + '/pin3/mux', 'pins', string('gpio79')), (wifi.UART, 'pinctrl-1', u32(6)),
                               (wifi.BT, 'qcom,bt-reset-gpio', u32(3, 81, 0)), (wifi.DB, 'reg', u32(0, 0, 0, 0)),
                               (wifi.BT, 'qcom,bt-vdd-rfa1-supply', nodes[wifi.RADIO]['vdd-wlan-rfa1-supply']),
                               (wifi.RADIO, 'qcom,vdd-wlan-dig-config', u32(916000, 930000, 0, 0, 1)),
                               (wifi.DRV + '/rpmh-regulator-smpc3', 'qcom,resource-name', string('smpc1'))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                wifi.check_radio({**nodes, path: {**nodes[path], key: bad}})

    def test_radio_console(self):
        messages = [b'NX769J BT gcc status=0 reads=10 se=80000000 off=1 writes=0\n',
                    b'NX769J WCN rails valid=ff reads=32768 writes=0\n',
                    b'NX769J WCN pins status=0 reads=28 mux=0 oe=13 in=0 latch=0 writes=0\n',
                    b'NX769J WCN smmu source=ufs groups=128 valid=4 match=0 mask=0 '
                    b'multi=0 cb=0 bypass=0 fault=0 ufs=106,70 reuse=0 extra=0\n']
        probe = ObserverText()
        for line in messages:
            for byte in line:
                probe.console(bytes([byte]))
            self.assertIn(line.decode().strip(), probe.progress.events.values())


if __name__ == '__main__':
    unittest.main()
