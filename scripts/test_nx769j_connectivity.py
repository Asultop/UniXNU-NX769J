"""NX769J offline handoff checks. No phone, modem firmware or SIM required."""
import unittest

if __package__:
    from . import nx769j_connectivity as link
    from .test_nx769j_stock_fdt import u32, string
else:
    import nx769j_connectivity as link
    from test_nx769j_stock_fdt import u32, string


class ConnectivityTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            '/soc': {'interrupt-parent': u32(1)},
            link.GIC: {'compatible': string('arm,gic-v3'), 'phandle': u32(1)},
            link.SMMU: {'compatible': string('qcom,qsmmu-v500'), 'phandle': u32(2), '#iommu-cells': u32(2)},
            link.USB: {'compatible': string('qcom,dwc-usb3-msm'), 'reg': u32(0xa600000, 0x100000, 0x1fc6000, 4)},
            link.DWC: {'compatible': string('snps,dwc3'), 'reg': u32(0xa600000, 0xd93c),
                       'interrupts': u32(0, 133, 4), 'iommus': u32(2, 0x40, 0),
                       'dr_mode': string('otg'), 'usb-phy': u32(3, 4)},
            link.HS: {'compatible': string('qcom,usb-snps-eusb2-phy'), 'phandle': u32(3),
                      'reg': u32(0x88e3000, 0x154, 0x88e2000, 4, 0xc278000, 4)},
            link.SS: {'compatible': string('qcom,usb-ssphy-qmp-dp-combo'), 'phandle': u32(4),
                      'reg': u32(0x88e8000, 0x3000)},
            link.MSS: {'compatible': string('qcom,pineapple-modem-pas'), 'reg': u32(0x4080000, 0x10000),
                       'memory-region': u32(5, 6, 7), 'mpss_dsm_mem_reg': u32(401, 402, 403),
                       'cx-uV-uA': u32(384, 100000), 'mx-uV-uA': u32(320, 100000),
                       'reg-names': b'cx\0mx\0', 'qcom,signal-aop': b''},
            **{name: {'phandle': u32(401 + i), 'no-map': b'', 'reg': u32(0, base, 0, length)}
               for i, (name, base, length) in enumerate(link.DSM)},
            link.MPSS: {'phandle': u32(5), 'no-map': b'', 'reg': u32(0, 0x8bc00000, 0, 0xf400000)},
            link.DTB: {'phandle': u32(6), 'no-map': b'', 'reg': u32(0, 0x9b000000, 0, 0x80000)},
            link.CMA: {'phandle': u32(7), 'compatible': string('shared-dma-pool')},
            link.IPCC: {'phandle': u32(8), 'compatible': string('qcom,ipcc'), 'reg': u32(0x406000, 0x1000)},
            link.EDGE: {'transport': string('smem'), 'qcom,glink-label': string('mpss'),
                        'qcom,remote-pid': u32(1), 'mboxes': u32(8, 2, 0),
                        'interrupt-parent': u32(8), 'interrupts': u32(2, 0, 1)},
            link.EDGE + '/qcom,modem_qrtr': {'qcom,glink-channels': string('IPCRTR')},
            link.SMP: {'compatible': string('qcom,smp2p'), 'qcom,smem': u32(435, 428),
                       'qcom,local-pid': u32(0), 'qcom,remote-pid': u32(1), 'mboxes': u32(8, 2, 2),
                       'interrupt-parent': u32(8), 'interrupts': u32(2, 2, 1)},
            link.RMTFS: {'compatible': string('qcom,sharedmem-uio'), 'reg': u32(0, 0x400000),
                         'reg-names': string('rmtfs'), 'qcom,client-id': u32(1)},
            link.IPA: {'compatible': string('qcom,ipa'), 'qcom,ipa-hw-ver': u32(0x18),
                       'reg': u32(0x3e00000, 0x84000, 0x3e04000, 0xfc000),
                       'reg-names': b'ipa-base\0gsi-base\0', 'interrupts': u32(0, 654, 4, 0, 432, 4)},
            link.AP: {'compatible': string('qcom,ipa-smmu-ap-cb'), 'iommus': u32(2, 0x4a0, 0),
                      'qcom,iommu-dma-addr-pool': u32(0x20000000, 0x20000000)},
        }

        self.nodes.update({
            link.DRV: {}, link.SPMI: {'compatible': string('qcom,spmi-pmic-arb')},
            link.PMIC: {'compatible': string('qcom,spmi-pmic'), 'reg': u32(7, 0)},
            link.REPEATER: {'phandle': u32(9), 'compatible': string('qcom,pmic-eusb2-repeater'),
                            'reg': u32(0xfd00), 'vdd18-supply': u32(13), 'vdd3-supply': u32(14)},
            link.CORE: {'phandle': u32(15), 'compatible': string('qcom,gdsc'), 'reg': u32(0x139004, 4),
                        'regulator-name': string('gcc_usb30_prim_gdsc')},
            link.PHY: {'phandle': u32(16), 'compatible': string('qcom,gdsc'), 'reg': u32(0x150018, 4),
                       'regulator-name': string('gcc_usb3_phy_gdsc')},
            link.GCC: {'phandle': u32(17), 'compatible': string('qcom,pineapple-gcc\0syscon'),
                       'reg': u32(0x100000, 0x1f4200), '#clock-cells': u32(1), '#reset-cells': u32(1)},
            link.RPMH: {'phandle': u32(18), 'compatible': string('qcom,pineapple-rpmh-clk'), '#clock-cells': u32(1)},
            link.TCSR: {'phandle': u32(19), 'compatible': string('qcom,pineapple-tcsrcc\0syscon'),
                        'reg': u32(0x1f40000, 0xc0000), '#clock-cells': u32(1)},
            link.PIPE: {'phandle': u32(20), 'compatible': string('fixed-clock'), '#clock-cells': u32(0),
                        'clock-frequency': u32(1000)},
        })
        for index, (path, name) in enumerate(((link.AGGRE, 'aggre1_noc'), (link.MC, 'mc_virt'),
                                              (link.CNOC, 'cnoc_cfg'), (link.GEM, 'gem_noc')), 21):
            self.nodes[path] = {'phandle': u32(index), 'compatible': string('qcom,pineapple-' + name),
                                '#interconnect-cells': u32(1)}
        for index, (key, name, low, high) in enumerate((('ldoi1', 'pm-v8-l1', 880000, 912000),
                ('ldoi3', 'pm-v8-l3', 1200000, 1200000), ('ldog3', 'pm-v6g-l3', 880000, 912000),
                ('ldob15', 'pm-humu-l15', 1800000, 1800000), ('ldob5', 'pm-humu-l5', 3104000, 3104000)), 10):
            parent = link.DRV + '/rpmh-regulator-' + key
            self.nodes[parent] = {'compatible': string('qcom,rpmh-vrm-regulator'), 'qcom,resource-name': string(key)}
            self.nodes[parent + '/regulator-' + name] = {
                'phandle': u32(index), 'qcom,set': u32(3), 'regulator-min-microvolt': u32(low),
                'regulator-max-microvolt': u32(high)}
        self.nodes[link.USB].update({
            'USB3_GDSC-supply': u32(15), 'clocks': u32(17, 176, 17, 10, 17, 3, 17, 178, 17, 181),
            'clock-names': string('core_clk\0iface_clk\0bus_aggr_clk\0utmi_clk\0sleep_clk'),
            'resets': u32(17, 26), 'reset-names': string('core_reset'),
            'interconnects': u32(21, 54, 22, 512, 21, 54, 23, 532, 24, 3, 23, 554),
            'interconnect-names': string('usb-ddr\0usb-ipa\0ddr-usb')})
        self.nodes[link.HS].update({
            'vdd-supply': u32(10), 'vdda12-supply': u32(11), 'qcom,vdd-voltage-level': u32(0, 880000, 880000),
            'usb-repeater': u32(9), 'dummy-supply': u32(9), 'clocks': u32(18, 27, 19, 4),
            'clock-names': string('ref_clk_src\0ref_clk'), 'resets': u32(17, 21), 'reset-names': string('phy_reset')})
        self.nodes[link.SS].update({
            'vdd-supply': u32(12), 'core-supply': u32(11), 'usb3_dp_phy_gdsc-supply': u32(16),
            'qcom,vdd-voltage-level': u32(0, 880000, 880000), 'resets': u32(17, 27, 17, 29),
            'reset-names': string('global_phy_reset\0phy_reset'),
            'clocks': u32(17, 182, 17, 185, 17, 186, 20, 18, 27, 19, 5, 17, 184),
            'clock-names': string('aux_clk\0pipe_clk\0pipe_clk_mux\0pipe_clk_ext_src\0ref_clk_src\0ref_clk\0com_aux_clk')})

    def test_usb_dependencies(self):
        rail = link.DRV + '/rpmh-regulator-ldoi1'
        for path, key, bad in (
                (link.HS, 'vdd-supply', u32(12)), (link.SS, 'core-supply', u32(10)),
                (rail, 'qcom,resource-name', string('ldoe1')), (rail, 'status', string('disabled')),
                (rail + '/regulator-pm-v8-l1', 'regulator-max-microvolt', u32(913000)),
                (rail + '/regulator-pm-v8-l1', 'qcom,set', u32(1)), (link.HS, 'dummy-supply', u32(11)),
                (link.REPEATER, 'vdd18-supply', u32(14)), (link.PMIC, 'reg', u32(6, 0)),
                (link.REPEATER, 'reg', u32(0xfd01)), (link.CORE, 'status', string('disabled')),
                (link.SS, 'usb3_dp_phy_gdsc-supply', u32(15)), (link.SS, 'resets', u32(17, 29, 17, 27)),
                (link.GCC, '#reset-cells', u32(0)), (link.HS, 'clocks', u32(18, 27, 19, 5)),
                (link.HS, 'clock-names', string('ref_clk\0ref_clk_src')), (link.PIPE, '#clock-cells', u32(1)),
                (link.TCSR, 'phandle', u32(18)), (link.CNOC, '#interconnect-cells', u32(2)),
                (link.USB, 'interconnects', u32(21, 54, 22, 512, 21, 54, 23, 554, 24, 3, 23, 532))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                link.check_usb({**self.nodes, path: {**self.nodes[path], key: bad}})

    def test_usb_relocated_handle(self):
        self.nodes[link.REPEATER]['phandle'] = u32(101)
        self.nodes[link.HS].update({'usb-repeater': u32(101), 'dummy-supply': u32(101)})
        link.check_usb(self.nodes)

    def test_independent_inputs(self):
        link.check_usb(self.nodes)
        link.check_modem(self.nodes)
        self.nodes.pop(link.MSS)
        link.check_usb(self.nodes)
        with self.assertRaisesRegex(ValueError, 'remoteproc-mss'):
            link.check_modem(self.nodes)

    def test_bad_usb(self):
        for path, key, bad in ((link.DWC, 'interrupts', u32(0, 165, 4)), (link.USB, 'status', string('disabled')),
                               (link.DWC, 'iommus', u32(1, 0x40, 0)), (link.DWC, 'usb-phy', u32(4, 3)),
                               (link.SS, 'reg', u32(0x88e3000, 0x3000)), (link.GIC, 'phandle', u32(2)),
                               (link.USB, 'interrupt-parent', u32(8))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                link.check_usb({**self.nodes, path: {**self.nodes[path], key: bad}})

    def test_bad_modem(self):
        for path, key, bad in ((link.MSS, 'memory-region', u32(6, 5, 7)), (link.MPSS, 'no-map', u32(1)),
                               (link.MSS, 'mpss_dsm_mem_reg', u32(401, 402)),
                               (link.MSS, 'mpss_dsm_mem_reg', u32(401, 403, 402)),
                               (link.DSM[2][0], 'reg', u32(0, 0x84800000, 0, 0x100000)),
                               (link.MPSS, 'reg', u32(0, 0x8a200000, 0, 0x10e00000)),
                               (link.MSS, 'mx-uV-uA', u32(384, 100000)),
                               (link.DTB, 'reg', u32(0, 0x8bc00000, 0, 0x80000)), (link.CMA, 'phandle', u32(99)),
                               (link.SMP, 'qcom,remote-pid', u32(2)), (link.SMP, 'qcom,smem', u32(443, 429)),
                               (link.EDGE, 'mboxes', u32(8, 3, 0)), (link.EDGE, 'interrupts', u32(2, 2, 1)),
                               (link.EDGE + '/qcom,modem_qrtr', 'qcom,glink-channels', string('PMIC_RTR_ADSP_APPS')),
                               (link.RMTFS, 'reg', u32(0, 1000)), (link.IPA, 'qcom,ipa-hw-ver', u32(0)),
                               (link.AP, 'iommus', u32(2, 0x40, 0)), (link.IPA, 'interrupt-parent', u32(8))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                link.check_modem({**self.nodes, path: {**self.nodes[path], key: bad}})
