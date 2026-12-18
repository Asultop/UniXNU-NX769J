#!/usr/bin/env python3
"""Generate NX769J WCN7850 board inputs from the pinned stock device tree.

Generate a C++ include and JSON report for the Ath12kWifi board adapter.
Optional local firmware inputs are verified against a separate hash manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

if __package__:
    from . import nx769j_stock_fdt as stock_fdt
    from . import nx769j_wifi as wifi
else:
    import nx769j_stock_fdt as stock_fdt
    import nx769j_wifi as wifi

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = wifi.RC + '/pcie0_rp/cnss_pci0'
GROUP = ENDPOINT + '/cnss_pci_iommu_group0'
POOL = '/reserved-memory/cnss_wlan_region'
PHY_SHA256 = '7ff246bb390fef36e9da6f971902e0f336350f9281be7e7efc9d3071435cd4c4'


def u32s(value: bytes) -> list[int]:
    if len(value) % 4:
        raise ValueError('device-tree cell property is not 4-byte aligned')
    return [cell[0] for cell in struct.iter_unpack('>I', value)]


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def gpio(node: dict, name: str) -> int:
    cells = u32s(node[name])
    require(len(cells) == 3, f'{name} must contain provider, GPIO and flags')
    return cells[1]


def transport(nodes: dict) -> dict:
    """Match the Android PCI aperture, CNSS DMA group and both RID maps."""
    wifi.check_radio(nodes)
    providers = stock_fdt.handles(nodes)
    for path in (wifi.RC + '/pcie0_rp', ENDPOINT, GROUP, POOL):
        require(path in nodes and nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'),
                'Missing or disabled ' + path)
    for key, path in (('qcom,iommu-group', GROUP), ('memory-region', POOL)):
        require(providers.get(nodes[ENDPOINT].get(key)) == path, 'Wrong CNSS ' + key)
    rc, group = nodes[wifi.RC], nodes[GROUP]
    require(u32s(rc['#address-cells']) == [3] and u32s(rc['#size-cells']) == [2],
            'Unexpected PCI address format')
    ranges = u32s(rc['ranges'])
    require(ranges == [0x01000000, 0, 0x60200000, 0x60200000, 0, 0x100000,
                       0x02000000, 0, 0x60300000, 0x60300000, 0, 0x3d00000],
            'Unexpected PCIe0 outbound ranges')
    dma = u32s(group['qcom,iommu-dma-addr-pool'])
    geometry = u32s(group['qcom,iommu-geometry'])
    msi = u32s(group['qcom,iommu-msi-size'])
    require(dma == [0xa0000000, 0x10000000] and geometry == [dma[0], 0x10010000] and
            msi == [4096] and group.get('qcom,iommu-pagetable') == b'coherent\0',
            'Unexpected CNSS IOVA geometry')
    rid, _, sid, _ = u32s(rc['iommu-map'])[4:]
    return dict(rid=rid, sid=sid, its_device=u32s(rc['msi-map'])[6],
                memory_base=ranges[9], memory_bytes=ranges[11], dma_base=dma[0],
                dma_bytes=dma[1], geometry_bytes=geometry[1], msi_bytes=msi[0])


def firmware(manifest: Path) -> dict:
    """Read pinned files next to the local manifest. Never follow manifest paths."""
    pins = json.loads(manifest.read_text(encoding='utf8'))
    names = ('amss.bin', 'm3.bin', 'board.bin', 'regdb.bin')
    require(isinstance(pins, dict) and set(pins) == set(names), 'Unexpected WCN7850 firmware set')
    report = {}
    for name in names:
        path = manifest.parent / name
        require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 32 << 20,
                'Invalid WCN7850 firmware file ' + name)
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == pins[name], 'SHA-256 mismatch for ' + name)
        report[name] = dict(bytes=len(data), sha256=digest)
    return report


def build(dtb: Path) -> tuple[dict, str]:
    blob = dtb.read_bytes()
    nodes = stock_fdt.tree(blob)
    route = transport(nodes)
    radio = nodes[wifi.RADIO]
    pcie = nodes[wifi.RC]
    # check_radio already resolved and checked each supply and its shared consumers.
    rails = [dict(supply=name, resource=key, microvolts=uv) for key, uv, name, _ in wifi.RAILS]

    pins = {
        'wlan_en': gpio(radio, 'wlan-en-gpio'),
        'bt_en': gpio(radio, 'qcom,bt-en-gpio'),
        'sw_ctrl': gpio(radio, 'qcom,sw-ctrl-gpio'),
        'wlan_sw_ctrl': gpio(radio, 'qcom,wlan-sw-ctrl-gpio'),
        'perst': gpio(pcie, 'perst-gpio'),
        'clkreq': u32s(pcie['qcom,pcie-clkreq-gpio'])[0],
        'wake': gpio(pcie, 'wake-gpio'),
    }
    require(pins == {'wlan_en': 16, 'bt_en': 17, 'sw_ctrl': 18, 'wlan_sw_ctrl': 19,
                     'perst': 94, 'clkreq': 95, 'wake': 96}, 'NX769J radio pins changed')
    raw = pcie['qcom,phy-sequence']
    cells = u32s(raw)
    require(len(cells) == 114 * 3 and hashlib.sha256(raw).hexdigest() == PHY_SHA256,
            'Unexpected NX769J PCIe0 PHY sequence')
    sequence = [tuple(cells[index:index + 3]) for index in range(0, len(cells), 3)]
    require(all(offset % 4 == 0 and offset < 0x2000 and delay <= 1000
                for offset, _, delay in sequence), 'invalid PCIe PHY sequence')

    report = {
        'schema': 'nx769j-wifi-inputs-v1',
        'dtb': str(dtb),
        'dtb_sha256': hashlib.sha256(blob).hexdigest(),
        'chip': 'WCN7850',
        'pci_id': '17cb:1107',
        'rc': 0,
        'transport': route,
        'phy_sha256': PHY_SHA256,
        'rails': rails,
        'pins': pins,
        'phy_sequence': [list(item) for item in sequence],
    }
    lines = ['// Generated from the pinned NX769J stock device tree.',
             'static constexpr Nx769jWifiRail nx769jWifiRails[] = {']
    lines += [f'    {{"{row["resource"]}", {row["microvolts"]}}},' for row in rails]
    lines.append('};')
    lines.append('static constexpr Nx769jWifiPhyWord nx769jWifiPhySequence[] = {')
    lines += [f'    {{0x{offset:x}, 0x{value:x}, {delay}}},' for offset, value, delay in sequence]
    lines.append('};')
    lines += [f'static constexpr uint32_t {key} = 0x{value:x};' for key, value in route.items()]
    return report, '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path)
    parser.add_argument('--firmware-manifest', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'out/nx769j-wifi')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must name a new directory')
    report, header = build(args.dtb)
    if args.firmware_manifest:
        report['firmware'] = firmware(args.firmware_manifest)
    args.output.mkdir(parents=True)
    (args.output / 'board-inputs.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf8')
    (args.output / 'Nx769jWifiProfile.inc').write_text(header, encoding='utf8')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
