"""Verify the NX769J PCIe0 GCC survey against the selected ABL tree."""
from struct import pack

if __package__:
    from .nx769j_stock_fdt import handles, require
else:
    from nx769j_stock_fdt import handles, require

GCC = '/soc/clock-controller@100000'
CORE = '/soc/qcom,gdsc@16b004'
PHY = '/soc/qcom,gdsc@16c000'
RC = '/soc/qcom,pcie@1c00000'
TLMM = '/soc/pinctrl@f000000'
RADIO = '/soc/qcom,cnss-kiwi@b0000000'


def check_handoff(nodes):
    providers = handles(nodes)

    def ref(path):
        handle = nodes[path].get('phandle')
        require(providers.get(handle) == path, 'Missing Wi-Fi provider ' + path)
        return handle

    def expect(path, key, value):
        require(nodes[path].get(key) == value, f'Unexpected Wi-Fi binding {path}:{key}')

    for path, compat in ((GCC, b'qcom,pineapple-gcc\0syscon\0'), (CORE, b'qcom,gdsc\0'),
                         (PHY, b'qcom,gdsc\0'), (RC, b'qcom,pci-msm\0'),
                         (TLMM, b'qcom,pineapple-pinctrl\0'), (RADIO, b'qcom,cnss-kiwi\0')):
        require(path in nodes and nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'),
                'Missing or disabled Wi-Fi resource ' + path)
        expect(path, 'compatible', compat)
    expect(GCC, 'reg', pack('>II', 0x100000, 0x1f4200))
    for path, address, name in ((CORE, 0x16b004, b'gcc_pcie_0_gdsc\0'),
                                (PHY, 0x16c000, b'gcc_pcie_0_phy_gdsc\0')):
        expect(path, 'reg', pack('>II', address, 4))
        expect(path, 'regulator-name', name)
    expect(RC, 'cell-index', bytes(4))
    expect(RC, 'linux,pci-domain', bytes(4))
    expect(RC, 'gdsc-phy-vdd-supply', ref(PHY))
    expect(RC, 'resets', ref(GCC) + pack('>I', 3) + ref(GCC) + pack('>I', 6))
    expect(RC, 'perst-gpio', ref(TLMM) + pack('>II', 94, 0))
    expect(RADIO, 'qcom,wlan-rc-num', bytes(4))
    expect(RADIO, 'supported-ids', pack('>I', 0x1107))
    expect(RADIO, 'wlan-en-gpio', ref(TLMM) + pack('>II', 16, 0))


UFS = '/soc/ufshc@1d84000'
REPEATER = '/soc/qcom,spmi@c42d000/qcom,pm8550b@7/qcom,eusb2-repeater@fd00'
CODEC = '/soc/spf_core_platform/lpass-cdc/wcd939x-codec'
WCD = '/soc/qcom,qupv3_1_geni_se@ac0000/i2c@a8c000/wcd939x_i2c@e'
BT = '/soc/bt_kiwi'
QUP = '/soc/qcom,qupv3_2_geni_se@8c0000'
UART = QUP + '/qcom,qup_uart@898000'
GIC = '/soc/interrupt-controller@17100000'
SMMU = '/soc/apps-smmu@15000000'
DB = '/reserved-memory/aop_cmd_db_region@81c60000'
DRV = '/soc/rsc@17a00000/drv@2'
ITS = GIC + '/msi-controller@17140000'
ANOC = '/soc/interconnect@16c0000'
MC = '/soc/interconnect@1'

# Command DB key, microvolts, CNSS input, BT consumers. RFA suffixes differ.
RAILS = (
    ('ldob15', 1800000, 'vdd-wlan-io', ('vdd18-aon',)),
    ('ldoc3', 1200000, 'vdd-wlan-io12', ('vdd12-io',)),
    ('ldok6', 1800000, 'vdd-wlan-ant-share', ('ant-ldo',)),
    ('smpc1', 1316000, 'vdd-wlan-rfa2', ('vdd-rfa1',)),
    ('smpc3', 916000, 'vdd-wlan-dig', ('vdd-dig', 'vdd-aon', 'vdd-rfaOp8')),
    ('smpc6', 1864000, 'vdd-wlan-rfa1', ('vdd-rfa2',)),
    ('smpc2', 976000, 'vdd-wlan-aon', ()),
    ('smpi4', 940000, 'vdd-wlan', ()),
)


def check_radio(nodes):
    """Match the supervised Kiwi inventory, not a Bluetooth service nub."""
    check_handoff(nodes)
    providers = handles(nodes)

    def enabled(path):
        require(path in nodes and nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'),
                'Missing or disabled radio resource ' + path)
        return nodes[path]

    def ref(path):
        handle = enabled(path).get('phandle')
        require(providers.get(handle) == path, 'Missing radio provider ' + path)
        return handle

    def expect(path, key, value):
        require(enabled(path).get(key) == value, f'Unexpected radio binding {path}:{key}')

    for path, compat in ((BT, 'qcom,kiwi'), (QUP, 'qcom,geni-se-qup'), (UART, 'qcom,msm-geni-serial-hs'),
                         (SMMU, 'qcom,qsmmu-v500'), (GIC, 'arm,gic-v3'), (DB, 'qcom,cmd-db')):
        expect(path, 'compatible', compat.encode() + b'\0')
    # Endpoint 01:00.0 is RID 0x100. This board uses the ITS, not the
    # disabled legacy PCIe0 MSI controller or sheng's MSI SPI.
    expect(TLMM, 'reg', pack('>II', 0x0f000000, 0x01000000))
    expect(TLMM, '#gpio-cells', pack('>I', 2))
    expect(TLMM, 'gpio-controller', b'')
    expect(TLMM, 'qcom,gpios-reserved', b'')
    expect(RC, 'reg-names', b'parf\0phy\0dm_core\0elbi\0iatu\0conf\0pcie_sm\0')
    expect(RC, 'reg', pack('>14I', 0x1c00000, 0x3000, 0x1c06000, 0x2000, 0x60000000, 0xf1d,
                           0x60000f20, 0xa8, 0x60001000, 0x1000, 0x60100000, 0x100000, 0x1d07000, 0x7000))
    expect(RC, 'wake-gpio', ref(TLMM) + pack('>II', 96, 0))
    expect(RC, 'qcom,pcie-clkreq-gpio', pack('>I', 95))
    expect(RC, 'pinctrl-names', b'default\0sleep\0')
    default = nodes[RC].get('pinctrl-0', b'')
    require(len(default) == 12, 'Expected PERST, CLKREQ and WAKE')
    for i, function in enumerate((b'gpio\0', b'pcie0_clk_req_n\0', b'gpio\0')):
        pin = providers.get(default[4*i:4*i+4], '')
        require(pin.startswith(TLMM + '/'), 'Wrong PCIe pin provider')
        enabled(pin)
        expect(pin + '/mux', 'pins', f'gpio{94+i}\0'.encode())
        expect(pin + '/mux', 'function', function)
    expect(ITS, 'compatible', b'arm,gic-v3-its\0')
    expect(ITS, 'msi-controller', b'')
    expect(ITS, '#msi-cells', pack('>I', 1))
    expect(ITS, 'reg', pack('>II', 0x17140000, 0x20000))
    expect(SMMU, 'reg', pack('>II', 0x15000000, 0x100000))
    expect(SMMU, 'dma-coherent', b'')
    expect(RC, 'dma-coherent', b'')
    expect(SMMU, '#iommu-cells', pack('>I', 2))
    for key, path in (('iommu-map', SMMU), ('msi-map', ITS)):
        expect(RC, key, b''.join(pack('>I', rid) + ref(path) + pack('>II', sid, 1)
                                 for rid, sid in ((0, 0x1400), (0x100, 0x1401))))
        require(nodes[RC].get(key + '-mask', b'\xff'*4) == b'\xff'*4, 'Masked PCIe requester ID')
    expect(ANOC, 'compatible', b'qcom,pineapple-pcie_anoc\0')
    expect(MC, 'compatible', b'qcom,pineapple-mc_virt\0')
    for path in (ANOC, MC):
        expect(path, '#interconnect-cells', pack('>I', 1))
    expect(RC, 'interconnect-names', b'icc_path\0')
    expect(RC, 'interconnects', ref(ANOC) + pack('>I', 0x138b) + ref(MC) + pack('>I', 0x1588))
    expect(DB, 'reg', pack('>QQ', 0x81c60000, 0x20000))
    expect(DB, 'no-map', b'')
    for path, key, pin in ((BT, 'wl-reset', 16), (BT, 'bt-reset', 17), (BT, 'bt-sw-ctrl', 18),
                           (RADIO, 'bt-en', 17), (RADIO, 'sw-ctrl', 18), (RADIO, 'wlan-sw-ctrl', 19)):
        expect(path, 'qcom,' + key + '-gpio', ref(TLMM) + pack('>II', pin, 0))
    expect('/aliases', 'hsuart0', UART.encode() + b'\0')
    expect(QUP, 'reg', pack('>II', 0x8c0000, 0x2000))
    expect(QUP, 'clocks', ref(GCC) + pack('>I', 147) + ref(GCC) + pack('>I', 148))
    expect(QUP, 'iommus', ref(SMMU) + pack('>II', 0x423, 0))
    expect(QUP, 'qcom,iommu-dma-addr-pool', pack('>II', 0x40000000, 0x10000000))
    expect(UART, 'reg', pack('>II', 0x898000, 0x4000))
    expect(UART, 'clocks', ref(GCC) + pack('>I', 133))
    expect(UART, 'interrupts-extended', ref(GIC) + pack('>III', 0, 461, 4) + ref(TLMM) + pack('>II', 27, 4))
    expect(UART, 'qcom,wakeup-byte', pack('>I', 0xfd))
    expect(UART, 'pinctrl-names', b'default\0active\0sleep\0shutdown\0')
    active = nodes[UART].get('pinctrl-1', b'')
    require(len(active) == 16, 'Expected four active UART lines')
    for i in range(4):
        path = providers.get(active[4*i:4*i+4], '')
        require(path.startswith(TLMM + '/'), 'Wrong UART pin provider')
        enabled(path)
        expect(path + '/mux', 'pins', f'gpio{24+i}\0'.encode())
        expect(path + '/mux', 'function', f'qup2_se6_l{i}\0'.encode())
    outputs = {}
    for rail, uv, wlan, bt in RAILS:
        controller = DRV + '/rpmh-regulator-' + rail
        expect(controller, 'compatible', b'qcom,rpmh-vrm-regulator\0')
        expect(controller, 'qcom,resource-name', rail.encode() + b'\0')
        handle = nodes[RADIO].get(wlan + '-supply')
        output = providers.get(handle, '')
        require(output.rpartition('/')[0] == controller, 'Incorrect rail for ' + wlan)
        outputs[rail] = handle
        expect(output, 'qcom,set', pack('>I', 3))
        bounds = [nodes[output].get('regulator-' + side + '-microvolt', b'') for side in ('min', 'max')]
        require(all(len(v) == 4 for v in bounds) and 0 < int.from_bytes(bounds[0], 'big') <= uv <=
                int.from_bytes(bounds[1], 'big'), 'Invalid provider bounds for ' + rail)
        expect(RADIO, 'qcom,' + wlan + '-config', pack('>5I', uv, uv, 0, 0, 1))
        for consumer in bt:
            expect(BT, 'qcom,bt-' + consumer + '-supply', handle)
            expect(BT, 'qcom,bt-' + consumer + '-config', pack('>4I', uv, uv, 0, 1))

    # A matching voltage on another output does not identify the same AP
    # voter. Losing either storage vote can interrupt the running root.
    for path, compatible in ((UFS, 'qcom,ufshc'), (REPEATER, 'qcom,pmic-eusb2-repeater'),
                             (CODEC, 'qcom,wcd939x-codec'), (WCD, 'qcom,wcd939x-i2c')):
        expect(path, 'compatible', compatible.encode() + b'\0')
    for name, rail, limit in (('vddp-ref-clk', 'ldoc3', 100), ('vccq-parent', 'smpc1', 210000)):
        expect(UFS, 'qcom,' + name + '-supply', outputs[rail])
        expect(UFS, 'qcom,' + name + '-max-microamp', pack('>I', limit))
    expect(REPEATER, 'vdd18-supply', outputs['ldob15'])
    expect(WCD, 'vdd-usb-cp-supply', outputs['ldob15'])
    expect(CODEC, 'cdc-vdd-px-supply', outputs['ldoc3'])
    for name in ('buck', 'tx', 'rx'):
        expect(CODEC, 'cdc-vdd-' + name + '-supply', outputs['ldob15'])
