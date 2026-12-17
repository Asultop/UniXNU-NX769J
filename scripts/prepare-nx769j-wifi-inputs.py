#!/usr/bin/env python3
"""Generate NX769J WCN7850 board inputs from the pinned stock device tree.

The output is a deterministic C include and JSON report for the active
Ath12kWifi platform adapter. The script reads hardware descriptions only and
never accesses a controller.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

if __package__:
    from . import nx769j_stock_fdt as stock_fdt
    from . import nx769j_wifi as wifi
else:
    import nx769j_stock_fdt as stock_fdt
    import nx769j_wifi as wifi

ROOT = Path(__file__).resolve().parents[1]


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


def build(dtb: Path) -> tuple[dict, str]:
    blob = dtb.read_bytes()
    nodes = stock_fdt.tree(blob)
    providers = stock_fdt.handles(nodes)
    radio = nodes[wifi.RADIO]
    pcie = nodes[wifi.RC]
    expected_ids = u32s(radio['supported-ids'])
    require(expected_ids == [0x1107], 'NX769J Wi-Fi PCI ID changed')
    require(u32s(radio['qcom,wlan-rc-num']) == [0], 'NX769J Wi-Fi must use PCIe0')

    rails = []
    for key, microvolts, supply, _ in wifi.RAILS:
        reference = radio[supply + '-supply']
        provider_path = providers.get(reference, '')
        require(len(reference) == 4 and '/rpmh-regulator-' in provider_path,
                f'unresolved supply {supply}')
        provider = nodes[provider_path.rsplit('/', 1)[0]]
        resource = provider['qcom,resource-name'].rstrip(b'\0').decode('ascii')
        low, high, *_ = u32s(radio['qcom,' + supply + '-config'])
        require(low == high == microvolts, f'wrong {supply} voltage')
        require(resource == key, f'wrong {supply} command-database key')
        rails.append({'supply': supply, 'resource': resource, 'microvolts': microvolts})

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
    require(len(cells) % 3 == 0, 'PCIe PHY sequence must contain offset/value/delay triples')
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
    return report, '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'out/nx769j-wifi')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must name a new directory')
    report, header = build(args.dtb)
    args.output.mkdir(parents=True)
    (args.output / 'board-inputs.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf8')
    (args.output / 'Nx769jWifiProfile.inc').write_text(header, encoding='utf8')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
