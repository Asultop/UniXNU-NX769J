#!/usr/bin/env python3
"""Compare the HyperOS4 XBL USB0 firmware route and the DWC3 device tree."""
import argparse
import struct
from pathlib import Path

import fdt


def xbl_iort(image):
    if len(image) < 64 or image[:7] != b'\x7fELF\x02\x01\x01':
        raise ValueError('expected a little-endian ELF64 xbl_config image')
    offset, = struct.unpack_from('<Q', image, 32)
    stride, count = struct.unpack_from('<HH', image, 54)
    if stride < 56 or offset + count * stride > len(image):
        raise ValueError('invalid XBL program header table')
    trees = []
    for i in range(count):
        kind, _, start, _, _, size, _, _ = struct.unpack_from('<II6Q', image, offset + i * stride)
        if kind != 1:
            continue
        if start + size > len(image):
            raise ValueError('truncated XBL segment')
        if size < 40 or image[start:start + 4] != b'\xd0\x0d\xfe\xed':
            continue
        length, = struct.unpack_from('>I', image, start + 4)
        if not 40 <= length <= size:
            raise ValueError('invalid XBL device tree size')
        tree = dict(fdt.walk(image[start:start + length]))
        if '/soc/iort' in tree:
            trees.append(tree)
    if len(trees) != 1:
        raise ValueError(f'expected one XBL IORT, found {len(trees)}')
    return trees[0]


def cells(data):
    return tuple(value for value, in struct.iter_unpack('>I', data))


def compare(xbl, android):
    usb = '/soc/iort/NAMEDNODE_USB0'
    route = xbl[usb + '/SIDMappings/SIDMappings_0']
    owner = xbl['/soc/iort/APPS_MMU500_SMMU_APP']
    smmu = android['/soc/apps-smmu@15000000']
    controller = android['/soc/ssusb@a600000/dwc3@a600000']
    if (xbl[usb]['DevObjectName'] != b'USB0\0' or cells(xbl[usb]['NumberofMappings']) != (1,) or
            cells(route['NumIDs']) != (1,) or route['OutputReference'] != owner['phandle'] or
            cells(route['Flags']) != (0,) or cells(route['OutputBase']) != (0x40,) or
            cells(owner['BaseAddress']) != (0x15000000,) or cells(smmu['reg']) != (0x15000000, 0x100000) or
            controller['iommus'] != smmu['phandle'] + route['OutputBase'] + bytes(4)):
        raise ValueError('XBL and Android do not describe the expected NX769J USB stream')
    arid, = cells(route['InputBase'])
    bits, = cells(xbl[usb]['DeviceMemAddressSize'])
    start, size = cells(controller['qcom,iommu-dma-addr-pool'])
    if (arid, bits, start, size) != (0x03000000, 36, 0x90000000, 0x60000000):
        raise ValueError('unexpected USB0 input ID, DMA width or Android IOVA pool')
    print(f'USB0 input {arid:#010x}, SID 0x40, Apps SMMU 0x15000000, {bits}-bit DMA')
    print(f'XBL span {cells(owner["Span"])[0]:#x}, Android span 0x100000, IOVA pool {start:#x}+{size:#x}')


def context_offset(id1):
    page_size = 65536 if id1 & (1 << 31) else 4096
    return (2 << ((id1 >> 28) & 7)) * page_size


def compare_handoff(word, kernel_id1):
    if not (0 <= word <= 0xffffffff and 0 <= kernel_id1 <= 0xffffffff):
        raise ValueError('panel words must be unsigned 32-bit hex')
    if (word & 0xff) != 0xff or not (word & (1 << 28)):
        print('UEFI GR0 geometry unavailable in this firmware word')
        return
    firmware_id1 = (((word >> 24) & 15) << 28) | (word & 0xff0000) | ((word >> 8) & 255)
    stream = (word >> 29) & 3
    if stream == 3:
        raise ValueError('firmware word marks the USB stream both matched and unmatched')
    print(f'UEFI IDR1 geometry fields {firmware_id1:#010x}, banks {firmware_id1 & 255}, '
          f'bank-zero offset {context_offset(firmware_id1):#x}')
    print(f'XNU IDR1 {kernel_id1:#010x}, banks {kernel_id1 & 255}, '
          f'bank-zero offset {context_offset(kernel_id1):#x}')
    print('UEFI stream state: ' + ('undetermined', 'unmatched, fault enabled', 'matching entry')[stream])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xbl_config', type=Path)
    parser.add_argument('dtb', type=Path, help='SM8650 DWC3 device tree with the board overlay')
    parser.add_argument('--panel', nargs=2, metavar=('FW', 'XNU_ID1'), type=lambda raw: int(raw, 16),
                        help='compare hexadecimal fields transcribed from the same panic panel')
    args = parser.parse_args()
    try:
        compare(xbl_iort(args.xbl_config.read_bytes()), dict(fdt.walk(args.dtb.read_bytes())))
        if args.panel is not None:
            compare_handoff(*args.panel)
    except (KeyError, OSError, ValueError, struct.error) as exc:
        parser.exit(1, f'USB route check failed: {exc}\n')
