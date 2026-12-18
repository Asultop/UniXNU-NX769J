"""Test the PCIe CRM hardware voter mapping without issuing any votes."""
from pathlib import Path
from struct import pack
import unittest

if __package__:
    from . import nx769j_wifi_icc as icc
else:
    import nx769j_wifi_icc as icc

OUT = Path(__file__).resolve().parents[1] / 'out'
SAVED = OUT / 'ios27/ram37-startup'


def cells(*values):
    return pack(f'>{len(values)}I', *values)


def fixture():
    nodes = {
        icc.RC: {'compatible': b'qcom,pci-msm\0', 'interconnect-names': b'icc_path\0',
                 'interconnects': cells(1, 5003, 3, 5512)},
        icc.VOTER: {'compatible': b'qcom,bcm-voter\0', 'phandle': cells(4),
                    'qcom,crm-name': b'pcie_crm\0', 'qcom,crm-client-idx': cells(0),
                    'qcom,crm-pwr-states': cells(5)},
        '/other': {'phandle': cells(5)},
        icc.CRM: {'compatible': b'qcom,pcie-crm\0', 'label': b'pcie_crm\0',
                  'qcom,hw-drv-ids': cells(0, 1), 'reg-names': b'base\0crm_b\0crm_c\0',
                  'reg': cells(0x1d01000, 0x3000, 0x1d04800, 0x800, 0x1d05000, 0x2000)},
    }
    for i, (path, name, _) in enumerate(icc.FABRICS, 1):
        nodes[path] = {'compatible': f'qcom,pineapple-{name}\0'.encode(), 'phandle': cells(i),
                       '#interconnect-cells': cells(1), 'qcom,bcm-voters': cells(5, 4),
                       'qcom,bcm-voter-names': b'hlos\0pcie_crm_hw_0\0'}
    return nodes


class WifiIccTests(unittest.TestCase):
    def test_voter_by_name(self):
        nodes = fixture()
        nodes[icc.MC].update({'qcom,bcm-voter-names': b'pcie_crm_hw_0\0hlos\0',
                              'qcom,bcm-voters': cells(4, 5)})
        icc.check_tree(nodes)

    def test_invalid_routes(self):
        for path, key, value in (
            (icc.RC, 'interconnects', cells(1, 47, 3, 512)),
            (icc.RC, 'interconnects', cells(1, 5003, 2, 5512)),
            (icc.ANOC, 'qcom,bcm-voter-names', b'hlos\0pcie_crm_hw_1\0'),
            (icc.GEM, 'qcom,bcm-voter-names', b'pcie_crm_hw_0\0pcie_crm_hw_0\0'),
            (icc.MC, 'qcom,bcm-voters', cells(4, 5)),
            (icc.MC, 'qcom,bcm-voters', cells(4)),
            (icc.VOTER, 'qcom,crm-client-idx', cells(1)),
            (icc.VOTER, 'qcom,crm-pwr-states', cells(4)),
            (icc.CRM, 'status', b'disabled\0'),
            (icc.CRM, 'reg', cells(0x17a20000, 0x10000)),
        ):
            with self.subTest(path=path, key=key, value=value):
                nodes = fixture()
                nodes[path][key] = value
                with self.assertRaises(ValueError):
                    icc.check_tree(nodes)

    def test_unpinned_module(self):
        with self.assertRaisesRegex(ValueError, 'Unrecognized'):
            icc.check_module(b'\x7fELF')

    def test_saved_modules(self):
        for release, digest in icc.MODULES.items():
            path = SAVED / f'{release[0]}qnoc-pineapple.ko'
            with self.subTest(module=path.name):
                if not path.is_file():
                    self.skipTest(f'Missing {path}')
                blob = path.read_bytes()
                self.assertEqual(icc.check_module(blob), digest)
                with self.assertRaises(ValueError):
                    icc.check_module(blob[:-1])

    def test_saved_trees(self):
        trees = ('O0x8b5cac', 'O0x944ad2', 'O0x9d45ef', 'O0xa624a5',
                 'H0x8d1cac', 'H0x960abc', 'H0x9f05c3', 'H0xa7e46d')
        for path in (OUT / 'menu-hardware-20261211-175320/android-abl.dtb',
                     *(SAVED / f'{name}.dtb' for name in trees)):
            with self.subTest(tree=path.name):
                if not path.is_file():
                    self.skipTest(f'Missing {path}')
                icc.check_tree(icc.tree(path.read_bytes()))


if __name__ == '__main__':
    unittest.main()
