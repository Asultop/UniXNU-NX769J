#!/usr/bin/env python3
"""Verify saved NX769J PCIe0 ICC resources offline. No runtime grant or vote."""
import argparse
from hashlib import sha256
from pathlib import Path
import struct

if __package__:
    from .nx769j_stock_fdt import handles, require, strings, tree
    from .nx769j_wifi import ANOC, MC, RC
else:
    from nx769j_stock_fdt import handles, require, strings, tree
    from nx769j_wifi import ANOC, MC, RC

GEM = '/soc/interconnect@24100000'
CRM = '/soc/crm@1d01000'
VOTER = '/soc/bcm_voter@0'
NAME = 'pcie_crm_hw_0'
ROUTE = (5003, 5515, 5002, 5514, 5001, 5512)
# Each Pineapple provider and its .data descriptor own two successive ROUTE nodes.
FABRICS = ((ANOC, 'pcie_anoc', 0x2a0), (GEM, 'gem_noc', 0x118), (MC, 'mc_virt', 0x1f8))
# BCM -> (ICC node, CRM resource index). IP0 belongs to a separate IPA path.
BCMS = {'SN4': (5515, 3), 'SH1': (5002, 2), 'SH0': (5514, 1),
        'MC0': (5512, 0), 'ACV': (5512, 5)}
MODULES = {
    'Official': 'daffe9897017fbd7165387d67fb586945d154cb6331c4a5e7b7a07bfb9144992',
    'HyperOS4': 'cb9277f60d59ff494b386177973265b09186db2813c1296a5668c499f23d446a',
}


def check_tree(nodes):
    refs = handles(nodes)

    def expect(path, key, value):
        require(nodes.get(path, {}).get(key) == value, f'Unexpected {path} {key}')

    def device(path, compat):
        expect(path, 'compatible', compat.encode() + b'\0')
        require(nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'), f'Disabled {path}')

    device(RC, 'qcom,pci-msm')
    expect(RC, 'interconnect-names', b'icc_path\0')
    links = nodes[RC].get('interconnects', b'')
    require(len(links) == 16, 'Expected one PCIe0 interconnect')
    src, first, dst, last = struct.unpack('>4sI4sI', links)
    require((refs.get(src), first, refs.get(dst), last) == (ANOC, ROUTE[0], MC, ROUTE[-1]),
            'Wrong PCIe0 ICC endpoints')
    for path, fabric, _ in FABRICS:
        device(path, 'qcom,pineapple-' + fabric)
        expect(path, '#interconnect-cells', struct.pack('>I', 1))
        names = strings(nodes[path].get('qcom,bcm-voter-names', b''))
        voters = nodes[path].get('qcom,bcm-voters', b'')
        require(len(voters) == 4 * len(names) and names.count(NAME) == 1, f'Bad voters at {path}')
        offset = 4 * names.index(NAME)
        require(refs.get(voters[offset:offset+4]) == VOTER, f'Wrong {NAME} at {path}')
    device(VOTER, 'qcom,bcm-voter')
    expect(VOTER, 'qcom,crm-name', b'pcie_crm\0')
    expect(VOTER, 'qcom,crm-client-idx', bytes(4))
    expect(VOTER, 'qcom,crm-pwr-states', struct.pack('>I', 5))
    device(CRM, 'qcom,pcie-crm')
    expect(CRM, 'label', b'pcie_crm\0')
    expect(CRM, 'qcom,hw-drv-ids', struct.pack('>II', 0, 1))
    expect(CRM, 'reg-names', b'base\0crm_b\0crm_c\0')
    expect(CRM, 'reg', struct.pack('>6I', 0x1d01000, 0x3000, 0x1d04800, 0x800, 0x1d05000, 0x2000))


def check_module(blob):
    digest = sha256(blob).hexdigest()
    require(digest in MODULES.values(), 'Unrecognized NX769J qnoc-pineapple.ko')
    # Only the two pinned ELF64 objects share these .data, .rodata.str1.1
    # and .rela.data ranges. Their section symbols have zero value.
    data = blob[9016:391192]
    names = blob[391192:394351]
    rel = {off: (info >> 32, add) for off, info, add in
           struct.iter_unpack('<QQq', blob[396816:421320]) if info & 0xffffffff == 257}

    def ptr(off, symbol=393):
        section, target = rel[off]
        require(section == symbol, 'Wrong ABS64 relocation target')
        return target

    def name(off):
        start = ptr(off, 439)
        return names[start:names.index(b'\0', start)].decode()

    found = {}
    for i, (_, _, desc) in enumerate(FABRICS):
        table, bcms, voters = (ptr(desc + off) for off in (8, 24, 40))
        ids = {}
        for j in (2*i, 2*i+1):
            node = ptr(table + 8 * ROUTE[j])
            ident, count = struct.unpack_from('<HH', data, node + 0x108)
            links = struct.unpack_from(f'<{count}H', data, node + 8)
            require(ident == ROUTE[j] and links == ROUTE[j+1:j+2], f'Bad ICC link at {ident}')
            ids[node] = ident
        for k in range(struct.unpack_from('<Q', data, desc + 32)[0]):
            bcm = ptr(bcms + k * 8)
            voter, index, count = struct.unpack_from('<IB3xQ', data, bcm + 0xa0)
            if name(voters + voter * 8) == NAME:
                key = name(bcm)
                require(count == 1 and key not in found, f'Bad CRM binding for {key}')
                found[key] = (ids.get(ptr(bcm + 0xb0)), index)
    require(found == BCMS, f'Unexpected PCIe0 CRM bindings {found}')
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qnoc', type=Path, required=True, action='append', help='saved qnoc-pineapple.ko')
    parser.add_argument('dtb', type=Path, nargs='+')
    args = parser.parse_args()
    try:
        for path in args.qnoc:
            print(path, check_module(path.read_bytes()))
        for path in args.dtb:
            check_tree(tree(path.read_bytes()))
            print(path, NAME)
    except (OSError, ValueError, struct.error, KeyError) as error:
        parser.error(f'{path} {error}')
    print('PCIe0 ICC resources verified offline', ROUTE, BCMS, 'No runtime grant.')


if __name__ == '__main__':
    main()
