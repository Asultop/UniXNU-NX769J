#!/usr/bin/env python3
"""Compare NX769J SM8650 power and PMIC topology with the vendor DTB."""
from __future__ import annotations

import argparse
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fdt import walk


def cells(width: int, *values: int) -> bytes:
    return b''.join(value.to_bytes(width, 'big') for value in values)


def strings(*values: str) -> bytes:
    return b''.join(value.encode() + b'\0' for value in values)


def register_ranges(value: bytes, address_cells: int, size_cells: int) -> list[tuple[int, int]]:
    words = struct.unpack(f'>{len(value) // 4}I', value)
    stride = address_cells + size_cells
    require(len(words) % stride == 0, 'unaligned register range')
    ranges = []
    for index in range(0, len(words), stride):
        address = 0
        size = 0
        for word in words[index:index + address_cells]:
            address = (address << 32) | word
        for word in words[index + address_cells:index + stride]:
            size = (size << 32) | word
        ranges.append((address, size))
    return ranges


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def enabled(node: dict[str, bytes]) -> bool:
    return node.get('status', b'okay\0') in (b'okay\0', b'ok\0')


def reference(nodes: dict[str, dict[str, bytes]], node: dict[str, bytes], prop: str,
              target: dict[str, bytes], arguments: bytes = b'') -> bool:
    handle = target.get('phandle', b'')
    return len(handle) == 4 and handle != bytes(4) and node.get(prop) == handle + arguments


def check_power(board_blob: bytes, vendor_blob: bytes) -> None:
    board = dict(walk(board_blob))
    vendor = dict(walk(vendor_blob))

    def expect(path: str, prop: str, value: bytes) -> None:
        require(board.get(path, {}).get(prop) == value, f'{path}: unexpected {prop}')

    expect('/soc/syscon@1f40000', 'compatible', strings('syscon'))
    expect('/soc/syscon@1f40000', 'reg', cells(8, 0x1f40000, 0x20000))
    lock = board.get('/soc/hwlock', {})
    tcsr = board.get('/soc/syscon@1f40000', {})
    require(lock.get('compatible') == strings('qcom,tcsr-mutex') and
            lock.get('#hwlock-cells') == cells(4, 1) and
            reference(board, lock, 'syscon', tcsr, cells(4, 0, 0x1000)),
            'unexpected TCSR mutex binding')

    ipcc = board.get('/soc/qcom,ipcc@406000', {})
    expect('/soc/qcom,ipcc@406000', 'compatible', strings('qcom,ipcc'))
    expect('/soc/qcom,ipcc@406000', 'reg', cells(8, 0x406000, 0x1000))
    expect('/soc/qcom,ipcc@406000', '#mbox-cells', cells(4, 2))
    aoss = board.get('/soc/power-controller@c300000', {})
    expect('/soc/power-controller@c300000', 'compatible', strings('qcom,aoss-qmp'))
    expect('/soc/power-controller@c300000', 'reg', cells(8, 0xc300000, 0x400))
    require(reference(board, aoss, 'mboxes', ipcc, cells(4, 0, 0)), 'unexpected AOSS mailbox')

    rsc_path = '/soc/rsc@17a00000'
    expect(rsc_path, 'compatible', strings('qcom,rpmh-rsc'))
    expect(rsc_path, 'reg', cells(8, 0x17a00000, 0x10000, 0x17a10000, 0x10000,
                                  0x17a20000, 0x10000))
    expect(rsc_path, 'reg-names', strings('drv-0', 'drv-1', 'drv-2'))
    expect(rsc_path, 'qcom,drv-count', cells(4, 3))
    expect(rsc_path, 'interrupts', cells(4, 0, 3, 4, 0, 0, 4, 4, 0, 0, 5, 4, 0))

    drv = rsc_path + '/drv@2'
    expect(drv, 'qcom,drv-id', cells(4, 2))
    expect(drv, 'qcom,tcs-offset', cells(4, 0xd00))
    expect(drv + '/channel@0', 'qcom,tcs-config', cells(4, 2, 3, 0, 2, 1, 2, 3, 0, 4, 1))
    expect(drv + '/bcm_voter', 'compatible', strings('qcom,bcm-voter'))
    expect(drv + '/clock-controller', 'compatible', strings('qcom,pineapple-rpmh-clk'))
    expect(drv + '/clock-controller', '#clock-cells', cells(4, 1))
    expect(drv + '/qcom,dcvs-fp', 'compatible', strings('qcom,dcvs-fp'))
    expect(drv + '/qcom,dcvs-fp', 'qcom,ddr-bcm-name', strings('MC4'))
    expect(drv + '/qcom,dcvs-fp', 'qcom,llcc-bcm-name', strings('SH5'))

    spmi_path = '/soc/qcom,spmi@c42d000'
    spmi = board.get(spmi_path, {})
    vendor_spmi = vendor['/soc/qcom,spmi@c42d000']
    require(enabled(spmi), 'SPMI arbiter is disabled')
    for prop in ('compatible', 'reg-names', 'interrupt-names', '#interrupt-cells',
                 '#address-cells', '#size-cells', 'cell-index', 'qcom,channel', 'qcom,ee',
                 'qcom,bus-id'):
        require(spmi.get(prop) == vendor_spmi.get(prop), f'{spmi_path}: unexpected {prop}')
    require(register_ranges(spmi['reg'], 2, 2) == register_ranges(vendor_spmi['reg'], 1, 1),
            f'{spmi_path}: unexpected reg')
    gic = board['/soc/interrupt-controller@17100000']
    require(reference(board, spmi, 'interrupts-extended', gic, cells(4, 0, 1, 4, 0)),
            'unexpected SPMI interrupt route')

    pmics = {
        'qcom,pmk8550-debug@0': ('qcom,pmk8550@0', 0),
        'qcom,pm8550-debug@1': ('qcom,pm8550@1', 1),
        'qcom,pm8550vs-debug@2': ('qcom,pm8550vs@2', 2),
        'qcom,pm8550vs-debug@3': ('qcom,pm8550vs@3', 3),
        'qcom,pm8550vs-debug@4': ('qcom,pm8550vs@4', 4),
        'qcom,pm8550vs-debug@6': ('qcom,pm8550vs@6', 6),
        'qcom,pm8550b-debug@7': ('qcom,pm8550b@7', 7),
        'qcom,pm8550ve-debug@8': ('qcom,pm8550ve@8', 8),
        'qcom,pmr735d-debug@a': ('qcom,pmr735d@a', 10),
        'qcom,pm8010-debug@c': ('qcom,pm8010@c', 12),
        'qcom,pm8010-debug@d': ('qcom,pm8010@d', 13),
    }
    debug = '/soc/qcom,spmi-debug@10b14000/'
    for vendor_name, (board_name, sid) in pmics.items():
        path = spmi_path + '/' + board_name
        expect(path, 'compatible', strings('qcom,spmi-pmic'))
        expect(path, 'reg', cells(4, sid, 0))
        require(enabled(board.get(path, {})), f'{path}: disabled')
        require(vendor.get(debug + vendor_name, {}).get('compatible') == strings('qcom,spmi-pmic'),
                f'vendor topology lacks {vendor_name}')

    print('PASS NX769J SM8650 RSC, RPMh DRV2 and AOSS routing')
    print('PASS NX769J SPMI arbiter and eleven PMIC identities')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('board', type=Path)
    parser.add_argument('vendor', type=Path)
    args = parser.parse_args()
    check_power(args.board.read_bytes(), args.vendor.read_bytes())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
