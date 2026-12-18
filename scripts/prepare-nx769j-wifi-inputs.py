#!/usr/bin/env python3
"""Generate NX769J WCN7850 board inputs from the pinned stock device tree.

Generate a C++ include and JSON report for the Ath12kWifi board adapter.
Optional local firmware inputs are verified against a separate hash manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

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
MODEM_SHA256 = 'a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a'
# NX769J files from Android modem_a and the matching HyperOS4 FAT.
KIWI = {
    'amss.bin': ('amss20.bin', 'a4f12e6a913876e5d10857270d0cf0be38028310ffcec961640d9756c503ae16'),
    'board.bin': ('bdwlan.elf', '32e636acc3d0be289a7710747610565f535815781d025cfa8733eec53ff0d987'),
    'regdb.bin': ('regdb.bin', 'dfd788a4302391118b45d6d350aeb71a4f51633fa4d7a0c7cdc2d2d330d606dc'),
}
# Public WCN7850 hw2.0 inputs selected by caihong build_pad_wifi_addon.py.
LINUX_FILES = {
    'm3.bin': '0e72f44df7defc269fe92dcea25d4d409046c04b77d41c510c52879b3dfc1055',
    'Notice.txt': '515bf4c9d620a87458e4447fe01a0e9bc384d1c3e0037cc4c3d2037b1ff25525',
}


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


def stage_pci(destination: Path) -> Path:
    """Prepare the NX769J MSI adapter without modifying the pinned Ath12kWifi source."""
    raw = (ROOT / 'drivers/Ath12kWifi/src/nw_pci.c').read_bytes().replace(b'\r\n', b'\n')
    require(hashlib.sha256(raw).hexdigest() ==
            'db549a0909d25e102e9ccc8025504f61900271cd290e1db2f23a704447669c94', 'Wrong PCI source')
    with tempfile.TemporaryDirectory(dir=destination) as work:
        private = Path(work).resolve()
        target = private / 'src/nw_pci.c'
        target.parent.mkdir()
        target.write_bytes(raw)
        subprocess.run(['git', 'apply', ROOT / 'patches/drivers/Ath12kWifi/nx769j-msi.patch'],
                       cwd=private, env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(private.parent)}, check=True)
        data = target.read_bytes().replace(b'\r\n', b'\n')
        require(hashlib.sha256(data).hexdigest() ==
                '6e7892c0b4119957bae0e4e8c55e8497148b8e02b2fad6e3292781e6704c62ef', 'Wrong PCI adapter')
    path = destination / 'nw_pci.c'
    with path.open('xb') as f:
        f.write(data)
    return path


def stage_kiwi(modem: Path, public: Path, destination: Path) -> dict:
    """Stage a trial release without inferring which board variant Android selected."""
    from pyfatfs.PyFatFS import PyFatFS
    with modem.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == MODEM_SHA256, 'Wrong HyperOS4 modem')
    with PyFatFS(str(modem), read_only=True) as fs:
        assets = {name: fs.readbytes('/image/kiwi/' + source) for name, (source, _) in KIWI.items()}
    for name in LINUX_FILES:
        assets[name] = (public / name).read_bytes()
    expected = {name: sha for name, (_, sha) in KIWI.items()} | LINUX_FILES
    for name, data in assets.items():
        require(hashlib.sha256(data).hexdigest() == expected[name], 'Wrong WCN7850 input ' + name)
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in assets.items():
        (destination / name).write_bytes(data)
    manifest = destination / 'manifest.json'
    manifest.write_text(json.dumps({k: v for k, v in expected.items() if k != 'Notice.txt'},
                                   indent=2, sort_keys=True) + '\n', encoding='utf8')
    return firmware(manifest)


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
    parser.add_argument('--kiwi-modem', type=Path, help='pinned NX769J HyperOS4 modem.img')
    parser.add_argument('--linux-firmware', type=Path, help='WCN7850/hw2.0 with m3.bin and Notice.txt')
    parser.add_argument('--output', type=Path, default=ROOT / 'out/nx769j-wifi')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must name a new directory')
    if bool(args.kiwi_modem) != bool(args.linux_firmware) or (args.kiwi_modem and args.firmware_manifest):
        parser.error('use either --firmware-manifest or both --kiwi-modem and --linux-firmware')
    report, header = build(args.dtb)
    if args.firmware_manifest:
        report['firmware'] = firmware(args.firmware_manifest)
    args.output.mkdir(parents=True)
    report['pci_source_sha256'] = hashlib.sha256(stage_pci(args.output).read_bytes()).hexdigest()
    if args.kiwi_modem:
        report['firmware'] = stage_kiwi(args.kiwi_modem, args.linux_firmware,
                                        args.output / 'firmware/ath12k/WCN7850/hw2.0')
        report['board_variant_verified'] = False
    (args.output / 'board-inputs.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf8')
    (args.output / 'Nx769jWifiProfile.inc').write_text(header, encoding='utf8')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
