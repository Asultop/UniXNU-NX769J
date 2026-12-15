"""In-memory NX769J comparison fixtures. No image files, dtc or hardware needed."""
import struct
import unittest

if __package__:
    from . import nx769j_stock_fdt as stock
else:
    import nx769j_stock_fdt as stock


def u32(*values):
    return struct.pack(f'>{len(values)}I', *values)


def string(value):
    return value.encode() + b'\0'


def dtb(nodes):
    """Build a small v17 tree from paths in insertion order."""
    children, names, body = {}, bytearray(), bytearray()
    for path in nodes:
        while path != '/':
            parent, _, name = path.rpartition('/')
            path = parent or '/'
            children.setdefault(path, {})[name] = None

    def visit(path, name):
        body.extend(u32(1) + string(name))
        body.extend(bytes(-len(body) % 4))
        for key, value in nodes.get(path, {}).items():
            body.extend(u32(3, len(value), len(names)) + value)
            body.extend(bytes(-len(body) % 4))
            names.extend(string(key))
        for child in children.get(path, {}):
            visit(path.rstrip('/') + '/' + child, child)
        body.extend(u32(2))

    visit('/', '')
    body.extend(u32(9))
    end = 56 + len(body)
    header = u32(0xd00dfeed, end + len(names), 56, end, 40, 17, 16, 0, len(names), len(body))
    return header + bytes(16) + body + names


def vendor(*trees):
    header = bytearray(8192)
    struct.pack_into('<8sII8xI', header, 0, b'VNDRBOOT', 4, 4096, 1)
    data = b''.join(trees)
    struct.pack_into('<II', header, 2096, 2128, len(data))
    return bytes(header) + data + b'padding'


def dtbo(*trees):
    table = 48
    pos = table + 32 * len(trees) + 3  # Neither table nor payload follows the advertised page size.
    entries = b''
    for blob in trees:
        entries += u32(len(blob), pos) + bytes(24)
        pos += len(blob)
    return (u32(0xd7b7ab1e, pos, 32, 32, len(trees), table, 4096, 0) + bytes(16)
            + entries + bytes(3) + b''.join(trees) + b'padding')


ROOT = dict(zip(stock.IDENTITY, (string('MTP'), string('pineapple'), u32(0x22d, 2), u32(8, 0))))
SYMBOLS = {'spi': string(stock.SPI), 'mdp': string(stock.MDP), 'L14B': string('/supply')}
CHIP = {'qcom,chipid': u32(0x43051401)}


class FanRouteTests(unittest.TestCase):
    def test_fan_pin_and_channel_ownership(self):
        bus = '/soc/qcom,spmi@c42d000'
        pmic = bus + '/qcom,pm8550@1'
        fan, pwm = pmic + '/qcom,fan@ef00', pmic + '/pwms@eb00'
        tlmm, gpio = '/soc/pinctrl@f000000', pmic + '/pinctrl@8800'
        pins = {'gpio-controller': b'', '#gpio-cells': u32(2)}
        nodes = {
            bus: {'compatible': string('qcom,spmi-pmic-arb')},
            pmic: {'compatible': string('qcom,spmi-pmic'), 'reg': u32(1, 0)},
            tlmm: pins | {'compatible': string('qcom,pineapple-pinctrl'), 'reg': u32(0xf000000, 0x1000000),
                          'phandle': u32(1)},
            gpio: pins | {'compatible': string('qcom,pm8550-gpio'), 'reg': u32(0x8800), 'phandle': u32(2)},
            pwm: {'compatible': string('qcom,pwm-lpg'), 'reg': u32(0xeb00), '#pwm-cells': u32(2),
                  'phandle': u32(3), 'qcom,num-lpg-channels': u32(1)},
            fan: {'compatible': string('soc,fan'), 'reg': u32(0xef00), 'fan,en-gpio': u32(1, 173, 0),
                  'fan,speed-gpio': u32(1, 174, 0), 'fan,pwm-gpio': u32(2, 9, 0)},
            fan + '/fan': {'pwms': u32(3, 0, 1000000)},
        }
        stock.fan_route(nodes)
        for path, key, value in ((bus, 'status', string('disabled')), (pmic, 'reg', u32(7, 0)),
                                 (tlmm, 'reg', u32(0xf100000, 0x1000000)), (gpio, '#gpio-cells', u32(3)),
                                 (fan, 'fan,en-gpio', u32(1, 174, 0)), (fan, 'fan,speed-gpio', u32(1, 174, 1)),
                                 (fan, 'fan,pwm-gpio', u32(1, 9, 0)), (pwm, 'reg', u32(0xec00)),
                                 (fan + '/fan', 'pwms', u32(3, 1, 1000000)),
                                 (fan + '/fan', 'pwms', u32(3, 0, 40000))):
            with self.subTest(path=path, key=key), self.assertRaisesRegex(ValueError, 'fan'):
                stock.fan_route(nodes | {path: nodes[path] | {key: value}})


class ImageTests(unittest.TestCase):
    def test_base_needs_symbols_and_chip_not_index_or_model(self):
        base = {'/': {'model': string('SoC')}, '/__symbols__': SYMBOLS, stock.GPU: CHIP}
        wrong_chip = dtb(base | {stock.GPU: {'qcom,chipid': u32(0x43051400)}})
        wrong_symbols = dtb(base | {'/__symbols__': {'spi': string('/other')}})
        entries = stock.vendor_dtbs(vendor(wrong_chip, dtb(base), wrong_symbols))
        self.assertEqual(entries[1], (8192 + len(wrong_chip), dtb(base)))
        _, info = stock.select(entries, base, overlay=False)
        self.assertEqual(info['index'], 1)
        with self.assertRaisesRegex(ValueError, 'one vendor DTB'):
            stock.select(entries + entries, base, overlay=False)

    def test_overlay_needs_all_four_root_properties(self):
        decoys = [dtb({'/': ROOT | {k: b'other\0'}}) for k in ROOT]
        live = {'/': ROOT}
        entries = stock.dtbo_entries(dtbo(*decoys, dtb(live)))
        _, info = stock.select(entries, live, overlay=True)
        self.assertEqual(info['index'], 4)
        for candidates in (entries[:-1], entries + entries):
            with self.assertRaisesRegex(ValueError, 'one DTBO'):
                stock.select(candidates, live, overlay=True)

    def test_bad_sizes_magic_and_terminator(self):
        blob = dtb({'/': ROOT})
        end = struct.unpack_from('>I', blob, 12)[0]
        for bad in (blob[:16], blob[:-1], bytes(4) + blob[4:], blob[:end-4] + u32(1) + blob[end:]):
            with self.assertRaises(ValueError):
                stock.tree(bad)
        for bad in (vendor(blob)[:-8], vendor(blob + b'x'), vendor(blob[:4] + u32(0) + blob[8:])):
            with self.assertRaises(ValueError):
                stock.vendor_dtbs(bad)
        table = dtbo(blob)
        for bad in (table[:-8], table[:52] + u32(32) + table[56:], table[:48] + u32(len(blob)+1) + table[52:]):
            with self.assertRaises(ValueError):
                stock.dtbo_entries(bad)


class BoardTests(unittest.TestCase):
    def setUp(self):
        # Plain resources are inherited. The GMU definition gets a new phandle in ABL.
        hw = {'compatible': string('fixture'), 'reg': u32(0x1000, 0x10),
              'reg-names': string('window'), 'interrupts': u32(0, 300, 4)}
        names = [f'gpuss-{i}' for i in range(8)]
        self.base = {
            '/': {'model': string('SoC')}, '/__symbols__': SYMBOLS,
            stock.GPU: hw | CHIP | {'qcom,gpu-model': string('Adreno750v2'), 'phandle': u32(20),
                                    'status': string('ok'), 'qcom,tzone-names': string('\0'.join(names))},
            stock.BINS + '/level': {'qcom,gpu-freq': u32(231000000)},
            stock.GMU: hw | {'reg-names': string('gmu'), 'iommus': u32(22, 5, 0), 'phandle': u32(21)},
            stock.SMMU: {'phandle': u32(22)},
            stock.EPSS: hw | {'phandle': u32(23), 'reg': u32(0x1000, 0x1000, 0x2000, 0x1000),
                              'reg-names': string('freq-domain0\0freq-domain1')},
            stock.L3: {'reg-names': string('l3-base'), 'reg': u32(0, 0x2000)},
            stock.SPI: hw | {'status': string('disabled'), 'spi-max-frequency': u32(50000000)},
            '/supply': {'phandle': u32(50), 'regulator-name': string('test'), 'regulator-min-microvolt': u32(3200000)},
            '/soc/pinctrl@f000000': {'phandle': u32(51)},
            stock.MDP: {}, stock.MDP + '/default': {'phandle': u32(52)},
            stock.PRIMARY: {'qcom,dsi-default-panel': u32(52)},
        }
        for i, path in enumerate(stock.TSENS):
            self.base[path] = hw | {'phandle': u32(30+i), '#qcom,sensors': u32(9 if i == 2 else 1)}
            self.base[stock.ZONES + f'aoss-{i}'] = {'thermal-sensors': u32(30+i, 0)}
        for i, name in enumerate(names):
            self.base[f'/cpus/cpu@{i << 8:x}'] = {'reg': u32(0, i << 8), 'qcom,freq-domain': u32(23, i % 2),
                                                  'capacity-dmips-mhz': u32(100), 'dynamic-power-coefficient': u32(1)}
            self.base[stock.ZONES + name] = {'thermal-sensors': u32(32, i+1)}
            self.base[stock.ZONES + name + '/trips/tj_cfg'] = {'temperature': u32(110000), 'hysteresis': u32(5000)}

        # Deliberately nonnumeric fragment order. The last panel link wins.
        early = '/fragment@9/__overlay__'
        mdp = '/fragment@7/__overlay__'
        spi = '/fragment@2/__overlay__'
        self.src = spi + '/goodix-berlin@0'
        self.panel = stock.MDP + '/magic9'
        timing = '/qcom,mdss-dsi-display-timings/timing@0'
        mode = {'qcom,mdss-dsi-panel-width': u32(1116), 'qcom,mdss-dsi-panel-height': u32(2480),
                'qcom,mdss-dsi-panel-framerate': u32(60), 'qcom,compression-mode': string('dsc')}
        panel = {'qcom,mdss-dsi-panel-name': string('Magic9'), 'qcom,mdss-dsi-panel-type': string('dsi_cmd_mode'),
                 'qcom,mdss-dsi-panel-physical-type': string('oled'), 'qcom,mdss-dsi-bpp': u32(24)}
        touch = {'compatible': string('goodix,brl-d'), 'reg': u32(0), 'spi-max-frequency': u32(20000000),
                 'goodix,reset-gpio': u32(51, 161, 0), 'goodix,irq-gpio': u32(51, 162, 0),
                 'iovdd-enable-gpio': u32(51, 28, 0), 'goodix,irq-flags': u32(2), 'goodix,panel-max-w': u32(4080),
                 'goodix,panel-max-x': u32(17856), 'goodix,panel-max-y': u32(39680),
                 'goodix,firmware-name': string('fw'), 'goodix,config-name': string('cfg')}
        self.overlay = {
            '/': ROOT, **{f'/fragment@{i}': {'target': u32(0xffffffff)} for i in (9, 7, 2)},
            early + '/goodix-berlin@0': {'panel': u32(52)}, mdp + '/magic9': panel | {'phandle': u32(1)},
            mdp + '/magic9' + timing: mode, spi: {'status': string('ok')},
            self.src: touch | {'panel': u32(1), 'avdd-supply': u32(0xffffffff), 'array': u32(1, 1)},
            '/__fixups__': {'spi': string('/fragment@9:target:0\0/fragment@2:target:0'),
                            'mdp': string('/fragment@7:target:0'), 'L14B': string(self.src + ':avdd-supply:0')},
            '/__local_fixups__' + self.src: {'panel': u32(0), 'array': u32(4)},
        }
        self.live = self.base | {
            '/': ROOT, stock.GMU: self.base[stock.GMU] | {'phandle': u32(81)},
            stock.SPI: self.base[stock.SPI] | {'status': string('ok')},
            stock.TOUCH: touch | {'panel': u32(90), 'avdd-supply': u32(50), 'array': u32(1, 90)},
            self.panel: panel | {'phandle': u32(90)}, self.panel + timing: mode,
            '/chosen': {'bootargs': string('quiet ' + stock.SELECTOR + 'magic9:')},
        }

    def compare(self):
        return stock.compare(vendor(dtb(self.base)), dtbo(dtb(self.overlay)), dtb(self.live))

    def test_end_to_end_repeated_targets_and_offset_specific_fixups(self):
        result = self.compare()
        self.assertEqual(result['differences'], [])
        self.assertEqual(result['coverage']['fragments'], 3)
        self.assertEqual(result['gpu']['power_nodes'], 2)
        self.assertEqual(result['epss']['domains'], [0, 1] * 4)
        self.assertEqual(result['epss']['l3_overlap'], ['freq-domain0'])
        self.assertEqual(result['tsens']['live']['zones'], 11)
        self.assertEqual(result['goodix']['status'], ['disabled', 'ok'])
        self.assertEqual(result['panel']['goodix'], self.panel)
        self.assertTrue(result['panel']['default_differs'])
        self.assertEqual(result['panel']['modes'], [[1116, 2480, 60]])

    def test_unrelated_local_fixup_and_handoff_path_are_out_of_scope(self):
        src = '/fragment@37/__overlay__/other'
        self.overlay['/fragment@37'] = {'target': u32(0xffffffff)}
        self.overlay['/__fixups__']['supply'] = string('/fragment@37:target:0')
        self.overlay[src] = {'pinctrl-0': u32(999)}
        self.overlay['/__local_fixups__' + src] = {'pinctrl-0': u32(0)}
        self.base['/__symbols__'] = self.live['/__symbols__'] = SYMBOLS | {'supply': string('/supply')}
        self.live['/supply/other'] = {'pinctrl-0': u32(42)}
        result = self.compare()
        self.assertFalse(result['differences'])
        self.assertEqual(result['coverage']['extra_live'], 1)  # /chosen

    def test_missing_and_extra_focused_nodes(self):
        del self.live[stock.BINS + '/level']
        self.live[stock.BINS + '/other'] = {}
        self.assertEqual(self.compare()['differences'], [
            stock.BINS + '/level: missing from ABL',
            stock.BINS + '/other: missing from stock'])

    def test_drift_in_inherited_and_overlay_properties(self):
        changes = [(stock.GMU, 'reg'), (stock.BINS + '/level', 'qcom,gpu-freq'), (stock.EPSS, 'interrupts'),
                   (stock.TSENS[1], '#qcom,sensors'), (stock.TOUCH, 'panel'), (self.panel, 'qcom,mdss-dsi-bpp')]
        for path, key in changes:
            self.live[path] = self.live[path] | {key: u32(52)}
        errors = self.compare()['differences']
        self.assertEqual(len(errors), len(changes))
        for path, key in changes:
            self.assertIn(f'{path}:{key}:', '\n'.join(errors))

    def test_unresolved_local_and_bad_external_offset(self):
        self.overlay[self.src]['panel'] = u32(1000)
        with self.assertRaisesRegex(ValueError, 'local fixup'):
            self.compare()
        self.overlay[self.src]['panel'] = u32(1)
        self.overlay['/__fixups__']['L14B'] = string(self.src + ':avdd-supply:4')
        with self.assertRaisesRegex(ValueError, 'bad fixup'):
            self.compare()

    def test_selector_must_be_unique_and_agree_with_touch(self):
        for value in ('quiet', stock.SELECTOR + 'default:', (stock.SELECTOR + 'magic9: ') * 2):
            self.live['/chosen']['bootargs'] = string(value)
            with self.assertRaisesRegex(ValueError, 'selector'):
                self.compare()

    def test_bad_provider_even_if_stock_and_live_agree(self):
        for nodes in (self.base, self.live):
            nodes['/cpus/cpu@0']['qcom,freq-domain'] = u32(20, 0)
        with self.assertRaisesRegex(ValueError, 'EPSS'):
            self.compare()

    def test_tsens_channel_alias_is_not_coverage(self):
        for nodes in (self.base, self.live):
            nodes[stock.ZONES + 'gpuss-1']['thermal-sensors'] = u32(32, 1)
        with self.assertRaisesRegex(ValueError, 'bad channel map'):
            self.compare()


if __name__ == '__main__':
    unittest.main()
