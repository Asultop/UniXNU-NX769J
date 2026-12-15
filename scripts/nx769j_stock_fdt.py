#!/usr/bin/env python3
"""Compare NX769J stock board resources with a saved Android ABL FDT, offline."""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import struct
import sys
from pathlib import Path

if __package__:
    from . import fdt
else:
    import fdt

GPU = '/soc/qcom,kgsl-3d0@3d00000'
BINS = GPU + '/qcom,gpu-pwrlevel-bins'
GMU = '/soc/qcom,gmu@3d69000'
SMMU = '/soc/kgsl-smmu@3da0000'
EPSS = '/soc/qcom,cpufreq-hw'
L3 = '/soc/qcom,dcvs/l3'
TSENS = [f'/soc/tsens{i}@{0xc228000 + i * 0x1000:x}' for i in range(3)]
ZONES = '/soc/thermal-zones/'
SPI = '/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000'
TOUCH = SPI + '/goodix-berlin@0'
PRIMARY = '/soc/qcom,dsi-display-primary'
MDP = '/soc/qcom,mdss_mdp@ae00000'
SELECTOR = 'msm_drm.dsi_display0='
IDENTITY = ('model', 'compatible', 'qcom,msm-id', 'qcom,board-id')
# Keep the report's overlay scope, including the display supplies and fan wiring.
FOCUS = ('/thermal-zones/', '/qcom,mdss_mdp@', '/qcom,mdss_dsi_', '/qcom,dsi-display-',
         '/dsi_panel_pwr_supply', '/display_panel_vddio', '/splash_region', '/spi@a90000',
         '/zte_tp', '/qcom,fan@', '/pwms@eb00', '/fan_pwr', '/fan_speed', '/fan_pwm')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cells(raw):
    return struct.unpack(f'>{len(raw) // 4}I', raw)


def word(raw):
    return struct.unpack('>I', raw)[0]


def strings(raw):
    require(raw.endswith(b'\0'), 'unterminated FDT string')
    return raw[:-1].decode().split('\0')


def text(raw):
    value, = strings(raw)
    return value


def tree(blob):
    """Check the declared v17 blocks before handing them to the shared walker."""
    require(len(blob) >= 40, 'short FDT header')
    magic, size, st, ss, _, ver, _, _, ns, nt = struct.unpack_from('>10I', blob)
    require(magic == fdt.DTB_MAGIC and size == len(blob) and ver == 17, 'bad FDT header')
    require(40 <= st and st % 4 == nt % 4 == 0 and nt >= 16 and st + nt <= ss
            and ss + ns <= size and word(blob[st:st+4]) == fdt.FDT_BEGIN_NODE
            and cells(blob[st+nt-8:st+nt]) == (fdt.FDT_END_NODE, fdt.FDT_END),
            'bad FDT block bounds or tags')
    rows = list(fdt.walk(blob))
    nodes = dict(rows)
    require('/' in nodes and len(rows) == len(nodes), 'missing root or duplicate FDT path')
    return nodes


def vendor_dtbs(image):
    require(len(image) >= 2128 and image[:8] == b'VNDRBOOT', 'bad vendor_boot header')
    version, page = struct.unpack_from('<II', image, 8)
    ramdisk, = struct.unpack_from('<I', image, 24)
    header, size = struct.unpack_from('<II', image, 2096)
    require(version == 4 and header == 2128 and page and not page & (page - 1),
            'expected vendor_boot v4 with a power-of-two page size')
    pos = sum((n + page - 1) // page * page for n in (header, ramdisk))
    end = pos + size
    require(size and end <= len(image), 'bad vendor_boot DTB region')
    result = []
    while pos < end:
        require(pos + 40 <= end, 'short vendor DTB')
        magic, length = struct.unpack_from('>II', image, pos)
        require(magic == fdt.DTB_MAGIC and 40 <= length <= end - pos, 'bad vendor DTB size or magic')
        result.append((pos, image[pos:pos+length]))
        pos += length
    return result


def dtbo_entries(image):
    require(len(image) >= 32, 'short DTBO header')
    magic, size, header, stride, count, table, _, version = struct.unpack_from('>8I', image)
    end = table + count * stride
    require((magic, header, stride, version) == (0xd7b7ab1e, 32, 32, 0)
            and count and header <= table < end <= size <= len(image), 'bad DTBO v0 table')
    entries = []
    for i in range(count):
        length, pos = struct.unpack_from('>II', image, table + i * stride)
        require(length >= 40 and end <= pos <= size - length, f'bad DTBO entry {i} bounds')
        entries.append((pos, image[pos:pos+length]))
    return entries


def select(entries, live, *, overlay):
    """Indices are results, never inputs. Neither a model nor a chip ID alone suffices."""
    if overlay:
        name = 'DTBO'
        identity = {k: live['/'][k] for k in IDENTITY}
    else:
        name = 'vendor DTB'
        symbols, chip = live['/__symbols__'], live[GPU]['qcom,chipid']
        require(symbols and len(chip) == 4, 'missing live symbols or GPU chip ID')
    matches = []
    for i, (_, blob) in enumerate(entries):
        nodes = tree(blob)
        if overlay:
            match = all(nodes['/'].get(k) == v for k, v in identity.items())
        else:
            match = nodes.get('/__symbols__') == symbols and nodes.get(GPU, {}).get('qcom,chipid') == chip
        if match:
            matches.append((i, nodes))
    require(len(matches) == 1, f'expected one {name} match, got indices {[i for i, _ in matches]}')
    i, nodes = matches[0]
    offset, blob = entries[i]
    return nodes, dict(index=i, count=len(entries), offset=offset, size=len(blob), nodes=len(nodes),
                       model=text(nodes['/']['model']), sha256=hashlib.sha256(blob).hexdigest())


def handles(nodes):
    result = {}
    for path, props in nodes.items():
        if 'phandle' in props:
            h = props['phandle']
            require(word(h) not in (0, 0xffffffff) and h not in result, f'bad or duplicate phandle at {path}')
            result[h] = path
    return result


def focused(path, avdd):
    return (path in (GPU, GMU, SMMU, '/soc/clock-controller@3d90000', EPSS, L3, '/cpus', '/soc', avdd)
            or path.startswith(('/cpus/', BINS, '/soc/tsens')) or any(s in path for s in FOCUS))


def project(base, overlay, live):
    """Project final overlay properties into the live phandle namespace, not a new DTB."""
    external = {}
    for label, refs in overlay['/__fixups__'].items():
        target = text(base['/__symbols__'][label])
        require(target in base, f'unresolved symbol {label}: {target}')
        for ref in strings(refs):
            path, key, offset = ref.rsplit(':', 2)
            j = int(offset)
            slots = external.setdefault((path, key), {})
            require(j not in slots and j % 4 == 0 and 0 <= j <= len(overlay[path][key]) - 4,
                    f'bad fixup {ref}')
            slots[j] = target

    dest = {}
    fragments = 0
    for path in overlay:
        frag, sep, suffix = path.partition('/__overlay__')
        if sep and frag.startswith('/fragment@'):
            target = external[frag, 'target'][0]
            dest[path] = target.rstrip('/') + suffix or '/'
            if not suffix:
                fragments += 1
    require(fragments, 'no external overlay fragments')

    # Repeated paths (notably Goodix panel) must use the last writer in walk order.
    writers = {}
    avdd = text(base['/__symbols__']['L14B'])
    for src, dst in dest.items():
        if focused(dst, avdd):
            for key in overlay[src]:
                if key not in ('phandle', 'linux,phandle'):
                    writers[dst, key] = src
    local = handles(overlay)
    updates = {}
    for (dst, key), src in writers.items():
        data = bytearray(overlay[src][key])
        refs = external.get((src, key), {}).copy()
        for j in cells(overlay.get('/__local_fixups__' + src, {}).get(key, b'')):
            source = local.get(bytes(data[j:j+4]))
            require(source in dest and j % 4 == 0 and j not in refs,
                    f'unresolved local fixup {src}:{key}:{j}')
            refs[j] = dest[source]
        for j, target in refs.items():
            require('phandle' in live.get(target, {}),
                    f'bad fixup {src}:{key}:{j} -> {target}')
            data[j:j+4] = live[target]['phandle']
        updates.setdefault(dst, {})[key] = bytes(data)

    paths = set(dest.values())
    coverage = dict(symbols=len(base['/__symbols__']), fragments=fragments,
                    labels=len(overlay['/__fixups__']), occurrences=len(dest),
                    destinations=len(paths), new=len(paths - base.keys()), properties=len(writers),
                    missing_base=len(base.keys() - live.keys()), missing_overlay=len(paths - live.keys()),
                    extra_live=len(live.keys() - paths - base.keys()), live_nodes=len(live))
    return updates, paths, coverage


def brief(value):
    if value is None:
        return '<absent>'
    if len(value) > 24:
        return 'sha256:' + hashlib.sha256(value).hexdigest()[:16]
    return '0x' + value.hex()


def differences(base, updates, paths, live):
    """Compare both inherited and overridden properties. Phandle definitions are local IDs."""
    stock = base.keys() | paths
    errors = []
    avdd = text(base['/__symbols__']['L14B'])
    for path in sorted(stock | live.keys()):
        if not focused(path, avdd):
            continue
        if path not in stock or path not in live:
            errors.append(f'{path}: missing from {"stock" if path not in stock else "ABL"}')
            continue
        expected = base.get(path, {}) | updates.get(path, {})
        actual = live[path]
        for key in sorted(expected.keys() | actual.keys()):
            if key in ('phandle', 'linux,phandle') or expected.get(key) == actual.get(key):
                continue
            origin = 'DTBO' if key in updates.get(path, {}) else 'DTB'
            errors.append(f'{path}:{key}: {origin}={brief(expected.get(key))} ABL={brief(actual.get(key))}')
    return errors


def ranges(node, *, named=True):
    pairs = list(struct.iter_unpack('>II', node['reg']))
    if not named:
        return pairs  # TSENS has no names; preserve bank order.
    return dict(zip(strings(node['reg-names']), pairs, strict=True))


def controller(node, *, named=True):
    irqs = list(struct.iter_unpack('>III', node['interrupts']))
    require(irqs and all(kind == 0 and flags == 4 for kind, _, flags in irqs), 'unexpected GIC specifier')
    return dict(compatible=strings(node['compatible']), reg=ranges(node, named=named),
                irqs=[n for _, n, _ in irqs])


def cpu_domains(live):
    hw = live[EPSS]
    result = controller(hw)
    domains, capacity, power = [], [], []
    for i in range(8):
        path = f'/cpus/cpu@{i << 8:x}'
        cpu = live[path]
        provider, domain = cells(cpu['qcom,freq-domain'])
        require(cells(cpu['reg']) == (0, i << 8) and provider == word(hw['phandle'])
                and f'freq-domain{domain}' in result['reg'], f'{path}: bad MPIDR or EPSS reference')
        domains.append(domain)
        capacity.append(word(cpu['capacity-dmips-mhz']))
        power.append(word(cpu['dynamic-power-coefficient']))
    l3 = ranges(live[L3])
    start, size = l3['l3-base']
    overlap = [name for name, (a, n) in result['reg'].items() if a < start + size and start < a + n]
    return dict(result, domains=domains, capacity=capacity, power=power, l3=l3, l3_overlap=overlap)


def thermal_counts(nodes):
    zones = [n for p, n in nodes.items() if p.startswith(ZONES)]
    return dict(zones=sum('thermal-sensors' in n for n in zones),
                trips=sum('temperature' in n for n in zones), maps=sum('cooling-device' in n for n in zones),
                kgsl=sum(n.get('cooling-device', b'')[:4] == nodes[GPU]['phandle'] for n in zones))


def thermal(base, live):
    sensors = [n['thermal-sensors'] for p, n in live.items()
               if p.startswith(ZONES) and 'thermal-sensors' in n]
    banks = []
    for path in TSENS:
        bank = live[path]
        count = word(bank['#qcom,sensors'])
        channels = sorted(word(s[4:]) for s in sensors if s[:4] == bank['phandle'])
        require(len(channels) == count and channels == list(range(count)), f'{path}: bad channel map')
        banks.append(dict(controller(bank, named=False), channels=count))
    names = strings(live[GPU]['qcom,tzone-names'])
    require(names == [f'gpuss-{i}' for i in range(8)], 'unexpected KGSL thermal zones')
    for i, name in enumerate(names):
        zone = ZONES + name
        trip = live[zone + '/trips/tj_cfg']
        require(cells(live[zone]['thermal-sensors']) == (word(live[TSENS[2]]['phandle']), i + 1)
                and (word(trip['temperature']), word(trip['hysteresis'])) == (110000, 5000),
                f'{zone}: unexpected GPU sensor or trip')
    return dict(banks=banks, base=thermal_counts(base), live=thermal_counts(live))


def fan_route(nodes):
    """Resolve the NX769J fan channel and its pins before any observer read."""
    bus = '/soc/qcom,spmi@c42d000'
    pmic = bus + '/qcom,pm8550@1'
    fan = pmic + '/qcom,fan@ef00'
    pwm = pmic + '/pwms@eb00'
    tlmm = '/soc/pinctrl@f000000'
    gpio = pmic + '/pinctrl@8800'
    providers = handles(nodes)
    for path in (bus, pmic, fan, fan + '/fan', pwm, tlmm, gpio):
        require(path in nodes and nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'),
                'missing or inactive fan resource ' + path)
    for path, compatible, reg in ((tlmm, b'qcom,pineapple-pinctrl\0', struct.pack('>II', 0xf000000, 0x1000000)),
                                  (gpio, b'qcom,pm8550-gpio\0', struct.pack('>I', 0x8800))):
        require(nodes[path].get('compatible') == compatible and nodes[path].get('reg') == reg and
                nodes[path].get('gpio-controller') == b'' and nodes[path].get('#gpio-cells') == struct.pack('>I', 2),
                'unexpected fan GPIO controller ' + path)
    require(nodes[bus].get('compatible') == b'qcom,spmi-pmic-arb\0' and
            nodes[pmic].get('compatible') == b'qcom,spmi-pmic\0' and
            nodes[pmic].get('reg') == struct.pack('>II', 1, 0) and
            nodes[fan].get('compatible') == b'soc,fan\0' and nodes[fan].get('reg') == struct.pack('>I', 0xef00) and
            nodes[pwm].get('compatible') == b'qcom,pwm-lpg\0' and
            nodes[pwm].get('reg') == struct.pack('>I', 0xeb00) and
            nodes[pwm].get('#pwm-cells') == struct.pack('>I', 2) and
            nodes[pwm].get('qcom,num-lpg-channels') == struct.pack('>I', 1), 'unexpected PM8550 fan controller')
    for path, key, provider, index, arg in (
            (fan, 'fan,en-gpio', tlmm, 173, 0), (fan, 'fan,speed-gpio', tlmm, 174, 0),
            (fan, 'fan,pwm-gpio', gpio, 9, 0), (fan + '/fan', 'pwms', pwm, 0, 1000000)):
        spec = nodes[path].get(key, b'')
        require(providers.get(spec[:4]) == provider and spec[4:] == struct.pack('>II', index, arg),
                'unexpected fan ' + key)


def goodix(base, live, by_id):
    touch = live[TOUCH]
    supply = by_id[touch['avdd-supply']]
    require(supply == text(base['/__symbols__']['L14B']), 'Goodix AVDD is not L14B')
    pins = {}
    for key in ('goodix,reset-gpio', 'goodix,irq-gpio', 'iovdd-enable-gpio'):
        provider, pin, flags = cells(touch[key])
        require(provider == word(live['/soc/pinctrl@f000000']['phandle']) and not flags, f'bad {key}')
        pins[key] = pin
    return dict(spi=controller(live[SPI]), status=[text(t[SPI]['status']) for t in (base, live)],
                compatible=text(touch['compatible']), cs=word(touch['reg']), gpio=pins,
                spi_hz=[word(live[p]['spi-max-frequency']) for p in (SPI, TOUCH)],
                maxima=[word(touch['goodix,panel-max-' + x]) for x in 'xyw'],
                firmware=text(touch['goodix,firmware-name']), config=text(touch['goodix,config-name']),
                irq_flags=word(touch['goodix,irq-flags']), avdd=text(live[supply]['regulator-name']),
                avdd_uv=word(live[supply]['regulator-min-microvolt']))


def panel_info(live, by_id):
    default = by_id[live[PRIMARY]['qcom,dsi-default-panel']]
    panel = by_id[live[TOUCH]['panel']]
    # Only the display selector is relevant. Never print the entire command line.
    selectors = [s[len(SELECTOR):] for s in text(live['/chosen']['bootargs']).split()
                 if s.startswith(SELECTOR)]
    require(len(selectors) == 1 and MDP + '/' + selectors[0].removesuffix(':') == panel,
            'ABL dsi_display0 selector missing, ambiguous or different from Goodix panel')
    prefix = 'qcom,mdss-dsi-'
    timing = panel + '/' + prefix + 'display-timings/timing@'
    timings = [live[p] for p in sorted(live) if p.startswith(timing)]
    require(timings, f'{panel}: no timings')
    modes = [[word(n[prefix + 'panel-' + k]) for k in ('width', 'height', 'framerate')] for n in timings]
    props = live[panel]
    return dict(default=default, selector=selectors[0], goodix=panel, default_differs=default != panel,
                name=text(props[prefix + 'panel-name']), type=text(props[prefix + 'panel-type']),
                physical=text(props[prefix + 'panel-physical-type']), bpp=word(props[prefix + 'bpp']),
                lanes=sum(prefix + f'lane-{i}-state' in props for i in range(4)), modes=modes,
                dsc=all(text(n['qcom,compression-mode']) == 'dsc' for n in timings))


def resources(base, live):
    by_id = handles(live)
    gpu, gmu = live[GPU], live[GMU]
    require(word(gpu['qcom,chipid']) == 0x43051401, 'not the NX769J Adreno 750 v2 chip ID')
    require(by_id[gmu['iommus'][:4]] == SMMU, 'bad GMU IOMMU provider')
    bins = [p for p in live if p.startswith(BINS)]
    require(any('qcom,gpu-freq' in live[p] for p in bins), 'missing KGSL power levels')
    return dict(gpu=dict(controller(gpu), model=text(gpu['qcom,gpu-model']), status=text(gpu['status']),
                         chipid=word(gpu['qcom,chipid']), power_nodes=len(bins)),
                gmu=dict(controller(gmu), iommus=cells(gmu['iommus'])), epss=cpu_domains(live),
                tsens=thermal(base, live), goodix=goodix(base, live, by_id), panel=panel_info(live, by_id))


def compare(vendor, dtbo, abl):
    live = tree(abl)
    entries = vendor_dtbs(vendor)
    base, b = select(entries, live, overlay=False)
    overlay, o = select(dtbo_entries(dtbo), live, overlay=True)
    updates, paths, coverage = project(base, overlay, live)
    errors = differences(base, updates, paths, live)
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in
              [('vendor_boot', vendor), ('dtbo', dtbo), ('live_dtb', abl)]}
    hashes['dtb_region'] = hashlib.sha256(b''.join(blob for _, blob in entries)).hexdigest()
    result = dict(sha256=hashes, base=b, overlay=o, coverage=coverage, differences=errors)
    if not errors:
        result.update(resources(base, live))
    return result


def print_report(result):
    for key in ('base', 'overlay'):
        print((key + ' [{index}] of {count} at {offset:#x}: {model}').format(**result[key]))
    print('{fragments} fragments, {destinations} paths, {properties} focused overlay properties, '
          '{extra_live} live-only paths'.format(**result['coverage']))
    if result['differences']:
        print(*result['differences'], sep='\n')
        return
    gpu, gmu, epss, ts = (result[k] for k in ('gpu', 'gmu', 'epss', 'tsens'))
    touch, panel = result['goodix'], result['panel']
    print('GPU {model} {chipid:#x}, IRQ {irqs}, {power_nodes} power nodes'.format(**gpu))
    for label, device in (('KGSL', gpu), ('GMU', gmu), ('EPSS', epss)):
        print(label, ', '.join(f'{name}={a:#x}/{n:#x}' for name, (a, n) in device['reg'].items()))
    print('EPSS domains', epss['domains'], 'L3 range overlaps', ', '.join(epss['l3_overlap']) or 'none')
    print('TSENS channels', [b['channels'] for b in ts['banks']], 'zones/trips/maps/KGSL',
          ' -> '.join('/'.join(map(str, ts[k].values())) for k in ('base', 'live')))
    pins = '/'.join(str(touch['gpio'][k]) for k in ('goodix,reset-gpio', 'goodix,irq-gpio', 'iovdd-enable-gpio'))
    print('Goodix {compatible} CS{cs}, SPI {status[0]} -> {status[1]}, bus/child {spi_hz} Hz,'.format(**touch),
          'reset/IRQ/IOVDD', pins)
    print('Primary default:', panel['default'])
    print('ABL selector + Goodix:', panel['goodix'])
    print('{physical} {type}, {lanes} lanes, {bpp} bpp, DSC={dsc}:'.format(**panel),
          ', '.join(f'{w}x{h}@{r}' for w, h, r in panel['modes']))
    if panel['default_differs']:
        print('Note: primary default differs from the ABL selector.')
    print('PASS: focused stock resources match the saved ABL FDT.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vendor-boot', type=Path, required=True)
    parser.add_argument('--dtbo', type=Path, required=True)
    parser.add_argument('--live-dtb', type=Path, required=True, help='saved ABL handoff file')
    parser.add_argument('--json', action='store_true', help='include hashes and decoded resource tables')
    args = parser.parse_args(argv)
    try:
        with (args.vendor_boot.open('rb') as file,
              mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as vendor):
            report = compare(vendor, args.dtbo.read_bytes(), args.live_dtb.read_bytes())
    except (OSError, ValueError, KeyError, struct.error) as error:
        message = f'missing node, property or reference: {error}' if isinstance(error, KeyError) else str(error)
        if args.json:
            print(json.dumps({'error': message}))
        else:
            print(f'error: {message}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return int(bool(report['differences']))


if __name__ == '__main__':
    raise SystemExit(main())
