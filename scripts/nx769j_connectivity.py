#!/usr/bin/env python3
"""Check saved NX769J USB and cellular routes, never access a running controller."""
import argparse
import hashlib
from pathlib import Path
from struct import pack

if __package__:
    from .nx769j_stock_fdt import handles, require, tree
    from .nx769j_wifi import DRV, GCC, GIC, MC, SMMU, check_radio
else:
    from nx769j_stock_fdt import handles, require, tree
    from nx769j_wifi import DRV, GCC, GIC, MC, SMMU, check_radio

USB = '/soc/ssusb@a600000'
DWC = USB + '/dwc3@a600000'
HS = '/soc/hsphy@88e3000'
SS = '/soc/ssphy@88e8000'
SPMI = '/soc/qcom,spmi@c42d000'
PMIC = SPMI + '/qcom,pm8550b@7'
REPEATER = PMIC + '/qcom,eusb2-repeater@fd00'
CORE = '/soc/qcom,gdsc@139004'
PHY = '/soc/qcom,gdsc@150018'
RPMH = DRV + '/clock-controller'
TCSR = '/soc/clock-controller@1f40000'
PIPE = '/soc/clocks/usb3_phy_wrapper_gcc_usb30_pipe_clk'
AGGRE = '/soc/interconnect@16e0000'
CNOC = '/soc/interconnect@1600000'
GEM = '/soc/interconnect@24100000'
MSS = '/soc/remoteproc-mss@04080000'
MPSS = '/reserved-memory/mpss_region@8bc00000'
DTB = '/reserved-memory/q6_mpss_dtb_region@9b000000'
DSM = (('/reserved-memory/mpss_dsm_region@86b00000', 0x86b00000, 0x4900000),
       ('/reserved-memory/mpss_dsm_region_2@8b400000', 0x8b400000, 0x800000),
       ('/reserved-memory/qlink_logging_region@84800000', 0x84800000, 0x200000))
CMA = '/reserved-memory/linux,cma'
IPCC = '/soc/qcom,ipcc@406000'
EDGE = MSS + '/glink-edge'
SMP = '/soc/qcom,smp2p-modem'
RMTFS = '/soc/qcom,rmtfs_sharedmem@0'
IPA = '/soc/qcom,ipa@3e00000'
AP = IPA + '/ipa_smmu_ap'


def cells(*values):
    return pack(f'>{len(values)}I', *values)


class Handoff:
    def __init__(self, nodes):
        self.nodes = nodes
        self.providers = handles(nodes)
        self.expect(GIC, 'compatible', b'arm,gic-v3\0')
        self.expect(SMMU, 'compatible', b'qcom,qsmmu-v500\0')
        self.expect(SMMU, '#iommu-cells', cells(2))
        self.expect('/soc', 'interrupt-parent', self.ref(GIC))

    def enabled(self, path):
        require(path in self.nodes and self.nodes[path].get('status', b'okay\0') in (b'ok\0', b'okay\0'),
                'Missing or disabled ' + path)
        return self.nodes[path]

    def expect(self, path, prop, value):
        require(self.enabled(path).get(prop) == value, f'Unexpected {path}:{prop}')

    def ref(self, path):
        handle = self.enabled(path).get('phandle')
        require(self.providers.get(handle) == path, 'Missing phandle at ' + path)
        return handle

    def links(self, path, prop, *entries):
        self.expect(path, prop, b''.join(self.ref(provider) + cells(*args) for provider, *args in entries))

    def spi(self, path, *spis):
        self.expect(path, 'interrupts', b''.join(cells(0, spi, 4) for spi in spis))
        while path != '/soc':
            if 'interrupt-parent' in self.enabled(path):
                self.expect(path, 'interrupt-parent', self.ref(GIC))
                break
            path = path.rpartition('/')[0]


def check_usb_power(hd):
    hd.expect(SPMI, 'compatible', b'qcom,spmi-pmic-arb\0')
    hd.expect(PMIC, 'compatible', b'qcom,spmi-pmic\0')
    hd.expect(PMIC, 'reg', cells(7, 0))
    hd.expect(REPEATER, 'compatible', b'qcom,pmic-eusb2-repeater\0')
    hd.expect(REPEATER, 'reg', cells(0xfd00))
    for prop in ('usb-repeater', 'dummy-supply'):
        hd.expect(HS, prop, hd.ref(REPEATER))
    for path, base, name in ((CORE, 0x139004, b'gcc_usb30_prim_gdsc\0'), (PHY, 0x150018, b'gcc_usb3_phy_gdsc\0')):
        hd.expect(path, 'compatible', b'qcom,gdsc\0')
        hd.expect(path, 'reg', cells(base, 4))
        hd.expect(path, 'regulator-name', name)
    hd.expect(USB, 'USB3_GDSC-supply', hd.ref(CORE))
    hd.expect(SS, 'usb3_dp_phy_gdsc-supply', hd.ref(PHY))
    hd.enabled(DRV)
    for path in (HS, SS):
        hd.expect(path, 'qcom,vdd-voltage-level', cells(0, 880000, 880000))
    # The reference board has different PMICs. Match the actual RPMh outputs.
    for rail, output, low, high, consumers in (
            ('ldoi1', 'pm-v8-l1', 880000, 912000, ((HS, 'vdd'),)),
            ('ldoi3', 'pm-v8-l3', 1200000, 1200000, ((HS, 'vdda12'), (SS, 'core'))),
            ('ldog3', 'pm-v6g-l3', 880000, 912000, ((SS, 'vdd'),)),
            ('ldob15', 'pm-humu-l15', 1800000, 1800000, ((REPEATER, 'vdd18'),)),
            ('ldob5', 'pm-humu-l5', 3104000, 3104000, ((REPEATER, 'vdd3'),))):
        controller = DRV + '/rpmh-regulator-' + rail
        hd.expect(controller, 'compatible', b'qcom,rpmh-vrm-regulator\0')
        hd.expect(controller, 'qcom,resource-name', rail.encode() + b'\0')
        node = controller + '/regulator-' + output
        hd.expect(node, 'qcom,set', cells(3))
        hd.expect(node, 'regulator-min-microvolt', cells(low))
        hd.expect(node, 'regulator-max-microvolt', cells(high))
        for path, name in consumers:
            hd.expect(path, name + '-supply', hd.ref(node))


def check_usb_clocks(hd):
    for provider, compat in ((GCC, b'qcom,pineapple-gcc\0syscon\0'), (RPMH, b'qcom,pineapple-rpmh-clk\0'),
                             (TCSR, b'qcom,pineapple-tcsrcc\0syscon\0'), (PIPE, b'fixed-clock\0')):
        hd.expect(provider, 'compatible', compat)
        hd.expect(provider, '#clock-cells', cells(int(provider != PIPE)))
    hd.expect(GCC, 'reg', cells(0x100000, 0x1f4200))
    hd.expect(GCC, '#reset-cells', cells(1))
    hd.expect(TCSR, 'reg', cells(0x1f40000, 0xc0000))
    hd.expect(PIPE, 'clock-frequency', cells(1000))
    hd.expect(USB, 'clock-names', b'core_clk\0iface_clk\0bus_aggr_clk\0utmi_clk\0sleep_clk\0')
    hd.links(USB, 'clocks', (GCC, 176), (GCC, 10), (GCC, 3), (GCC, 178), (GCC, 181))
    hd.expect(HS, 'clock-names', b'ref_clk_src\0ref_clk\0')
    hd.links(HS, 'clocks', (RPMH, 27), (TCSR, 4))
    hd.expect(SS, 'clock-names', b'aux_clk\0pipe_clk\0pipe_clk_mux\0pipe_clk_ext_src\0ref_clk_src\0ref_clk\0com_aux_clk\0')
    hd.links(SS, 'clocks', (GCC, 182), (GCC, 185), (GCC, 186), (PIPE,), (RPMH, 27), (TCSR, 5), (GCC, 184))
    for path, names, ids in ((USB, b'core_reset\0', (26,)), (HS, b'phy_reset\0', (21,)),
                             (SS, b'global_phy_reset\0phy_reset\0', (27, 29))):
        hd.expect(path, 'reset-names', names)
        hd.links(path, 'resets', *((GCC, index) for index in ids))
    for path, name in ((AGGRE, 'aggre1_noc'), (MC, 'mc_virt'), (CNOC, 'cnoc_cfg'), (GEM, 'gem_noc')):
        hd.expect(path, 'compatible', b'qcom,pineapple-' + name.encode() + b'\0')
        hd.expect(path, '#interconnect-cells', cells(1))
    hd.expect(USB, 'interconnect-names', b'usb-ddr\0usb-ipa\0ddr-usb\0')
    hd.links(USB, 'interconnects', (AGGRE, 54), (MC, 512), (AGGRE, 54), (CNOC, 532), (GEM, 3), (CNOC, 554))


def check_usb(nodes):
    hd = Handoff(nodes)
    hd.expect(USB, 'compatible', b'qcom,dwc-usb3-msm\0')
    hd.expect(USB, 'reg', cells(0xa600000, 0x100000, 0x1fc6000, 4))
    hd.expect(DWC, 'compatible', b'snps,dwc3\0')
    hd.expect(DWC, 'reg', cells(0xa600000, 0xd93c))
    hd.spi(DWC, 133)
    hd.expect(DWC, 'iommus', hd.ref(SMMU) + cells(0x40, 0))
    hd.expect(DWC, 'dr_mode', b'otg\0')
    hd.expect(DWC, 'usb-phy', hd.ref(HS) + hd.ref(SS))
    hd.expect(HS, 'compatible', b'qcom,usb-snps-eusb2-phy\0')
    hd.expect(HS, 'reg', cells(0x88e3000, 0x154, 0x88e2000, 4, 0xc278000, 4))
    hd.expect(SS, 'compatible', b'qcom,usb-ssphy-qmp-dp-combo\0')
    hd.expect(SS, 'reg', cells(0x88e8000, 0x3000))
    check_usb_power(hd)
    check_usb_clocks(hd)


def check_modem(nodes):
    hd = Handoff(nodes)
    hd.expect(MSS, 'compatible', b'qcom,pineapple-modem-pas\0')
    hd.expect(MSS, 'reg', cells(0x4080000, 0x10000))
    # These are physical reservations. Do not treat IOVA pools as DRAM extents.
    for path, base, size in ((MPSS, 0x8bc00000, 0xf400000), (DTB, 0x9b000000, 0x80000), *DSM):
        hd.expect(path, 'reg', pack('>QQ', base, size))
        hd.expect(path, 'no-map', b'')
    hd.expect(MSS, 'mpss_dsm_mem_reg', b''.join(hd.ref(path) for path, _, _ in DSM))
    hd.expect(MSS, 'cx-uV-uA', cells(384, 100000))
    hd.expect(MSS, 'mx-uV-uA', cells(320, 100000))
    hd.expect(MSS, 'reg-names', b'cx\0mx\0')
    hd.expect(MSS, 'qcom,signal-aop', b'')
    hd.expect(CMA, 'compatible', b'shared-dma-pool\0')
    hd.expect(MSS, 'memory-region', hd.ref(MPSS) + hd.ref(DTB) + hd.ref(CMA))
    hd.expect(IPCC, 'compatible', b'qcom,ipcc\0')
    hd.expect(IPCC, 'reg', cells(0x406000, 0x1000))
    for path, signal in ((EDGE, 0), (SMP, 2)):
        hd.expect(path, 'qcom,remote-pid', cells(1))
        hd.expect(path, 'mboxes', hd.ref(IPCC) + cells(2, signal))
        hd.expect(path, 'interrupt-parent', hd.ref(IPCC))
        hd.expect(path, 'interrupts', cells(2, signal, 1))
    hd.expect(SMP, 'compatible', b'qcom,smp2p\0')
    hd.expect(SMP, 'qcom,local-pid', cells(0))
    hd.expect(SMP, 'qcom,smem', cells(435, 428))
    hd.expect(EDGE, 'transport', b'smem\0')
    hd.expect(EDGE, 'qcom,glink-label', b'mpss\0')
    hd.expect(EDGE + '/qcom,modem_qrtr', 'qcom,glink-channels', b'IPCRTR\0')
    hd.expect(RMTFS, 'compatible', b'qcom,sharedmem-uio\0')
    hd.expect(RMTFS, 'reg-names', b'rmtfs\0')
    hd.expect(RMTFS, 'reg', cells(0, 0x400000))
    hd.expect(RMTFS, 'qcom,client-id', cells(1))
    hd.expect(IPA, 'compatible', b'qcom,ipa\0')
    hd.expect(IPA, 'qcom,ipa-hw-ver', cells(0x18))
    hd.expect(IPA, 'reg-names', b'ipa-base\0gsi-base\0')
    hd.expect(IPA, 'reg', cells(0x3e00000, 0x84000, 0x3e04000, 0xfc000))
    hd.spi(IPA, 654, 432)
    hd.expect(AP, 'compatible', b'qcom,ipa-smmu-ap-cb\0')
    hd.expect(AP, 'iommus', hd.ref(SMMU) + cells(0x4a0, 0))
    hd.expect(AP, 'qcom,iommu-dma-addr-pool', cells(0x20000000, 0x20000000))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path, nargs='+')
    args = parser.parse_args()
    failures = 0
    for path in args.dtb:
        blob = path.read_bytes()
        print(path, hashlib.sha256(blob).hexdigest())
        nodes = tree(blob)
        for label, check in [('Kiwi', check_radio), ('USB', check_usb), ('MPSS/IPA', check_modem)]:
            try:
                check(nodes)
            except ValueError as error:
                failures += 1
                print(f'FAIL {label}: {error}')
            else:
                print(f'PASS {label} stock bindings only')
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
