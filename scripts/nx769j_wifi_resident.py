#!/usr/bin/env python3
"""Compare a saved 24A446 Resident radio survey with its kernel and vendor FDT."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import struct
import tarfile

if __package__:
    from . import nx769j_wifi as board
    from .nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport
    from .nx769j_stock_fdt import require, tree
else:
    import nx769j_wifi as board
    from nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport
    from nx769j_stock_fdt import require, tree


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'out/android-facts-20261217.tar.gz'
MACHO = runpy.run_path(str(ROOT / 'scripts/embed-nx769j-resident-hid.py'))
PINS = (16, 17, 18, 19, 94, 95, 96)
# Nx769jWifiBoard.h order. PIPE is checked later than the other six branches.
PCIE = ('slv_axi', 'mstr_axi', 'cfg_ahb', 'aux', 'pipe', 'slv_q2a_axi', 'phy_rchng')
QUP = ('se6', 'master_ahb', 'slave_ahb', 'core', 'core_2x')
DB = re.compile(rb'NX769J PEER cmd-db arc=[01] cx=[0-9a-f]+ mx=[0-9a-f]+ xo=[0-9a-f]+ '
                rb'wcn=([0-9a-f]{1,2}) reads=([1-9]\d{0,3})')
MAP = re.compile(rb'NX769J PEER smem=[01] cmd=1 writes=0')
RADIO = re.compile(b'NX769J PEER ' + b' '.join(
    name + rb'=([0-9a-f]{1,8})' for name in b'wlan core phy off bt se gates pin mux oe in latch'.split()))
RSC = re.compile(rb'NX769J ADSP passive bcm=[01] matched=\d{1,2} rsc=([0-9a-f]{1,8}) '
                 rb'idle=([0-9a-f]+) pending=([0-9a-f]+) empty=([01])')


def read_fdt(path):
    if path.suffix != '.gz':
        return path.read_bytes()
    with tarfile.open(path, 'r:gz') as saved:
        member = saved.getmember('nx769j-facts/vendor-fdt.dtb')
        require(member.isfile() and 40 <= member.size <= 2 << 20, 'invalid saved vendor FDT')
        with saved.extractfile(member) as stream:
            return stream.read()


def check_routes(nodes):
    board.check_radio(nodes)
    rsc = board.DRV.rpartition('/')[0]
    for path, key, data in (
            (rsc, 'compatible', b'qcom,rpmh-rsc\0'),
            (rsc, 'qcom,drv-count', struct.pack('>I', 3)),
            (rsc, 'reg-names', b'drv-0\0drv-1\0drv-2\0'),
            (rsc, 'reg', struct.pack('>6I', 0x17a00000, 65536, 0x17a10000, 65536, 0x17a20000, 65536)),
            (rsc, 'interrupts', struct.pack('>9I', 0, 3, 4, 0, 4, 4, 0, 5, 4)),
            (board.DRV, 'qcom,drv-id', struct.pack('>I', 2)),
            (board.DRV, 'qcom,tcs-offset', struct.pack('>I', 0xd00)),
            (board.DRV + '/channel@0', 'qcom,tcs-config', struct.pack('>10I', 2, 3, 0, 2, 1, 2, 3, 0, 4, 1))):
        node = nodes.get(path, {})
        require(node.get('status', b'okay\0') in (b'ok\0', b'okay\0') and node.get(key) == data,
                f'unexpected DRV2 binding {path}:{key}')


def check_tables(blob, segments, symbols):
    def table(name, size):
        va = symbols.get(name, 0)
        offsets = [s['off'] + va - s['va'] for s in segments
                   if s['name'] == '__TEXT' and 0 <= va - s['va'] <= min(s['size'], s['filesize']) - size]
        require(len(offsets) == 1 and offsets[0]+size <= len(blob), 'missing or unmapped ' + name)
        return blob[offsets[0]:offsets[0]+size]

    rail_bytes = table('__ZN8nx_radioL8suppliesE', 8*16)
    rails = [(key.encode().ljust(9, b'\0'), uv) for key, uv, _, _ in board.RAILS]
    require(list(struct.iter_unpack('<9s3xI', rail_bytes)) == rails, 'linked Kiwi supply order or voltage')
    names = [k for k in symbols if 'nx_radio11inspectPins' in k and k.endswith('E4pins')]
    require(len(names) == 1 and struct.unpack('<7I', table(names[0], 28)) == PINS,
            'missing or mismatched resident pin order')


def linked(blob):
    require(struct.unpack_from('<4I', blob) == (0xfeedfacf, 0x100000c, 0xc0000002, 2),
            'expected the arm64e Resident executable')
    symbols = MACHO['symbols'](blob)
    check_tables(blob, MACHO['segments'](blob), symbols)
    require('_nx769j_resident_peers' in symbols and b'NX769J PEER wlan=' in blob,
            'missing Resident radio observer')
    names = ('__ZN12nx769j_power8appsDrv2E', '_nx769j_wifi_late', '_nx769j_wifi_start',
             '_nx769j_bluetooth_start', '_sheng_wcn_power_get', '_sheng_wcn_power_put')
    return dict(defined={name: name in symbols for name in names},
                vote_trace_strings=all(tag in blob for tag in (b'NX769J VOTES rc=', b'NX769J VOTES i=')))


def survey(raw):
    diag = transport(raw)
    require(diag['leases'] == 1 and raw[:256].lstrip(b'\r\n').startswith(BOOT_LEASE),
            'expected a single 24A446 observer lease')
    sequence = ((b'NX769J PEER cmd-db', DB), (b'NX769J PEER smem=', MAP),
                (b'NX769J PEER wlan=', RADIO), (b'NX769J ADSP passive bcm=', RSC))
    events = []
    for line in console(raw, diag):
        stamp = CLOCK.match(line)
        if not stamp:
            continue
        body = line[stamp.end():]
        for index, (prefix, pattern) in enumerate(sequence):
            if body.startswith(prefix):
                match = pattern.fullmatch(body)
                require(match and index == len(events), 'incomplete, repeated or reordered passive survey')
                events.append((int(stamp[1])*1_000_000 + int(stamp[2]), match))
    require(len(events) == len(sequence) and all(a[0] <= b[0] for a, b in zip(events, events[1:])),
            'missing or reversed passive survey')
    (db_us, db), _, (pin_us, radio), (rsc_us, rsc) = events
    mask, reads = int(db[1], 16), int(db[2])
    require(reads <= 8192, 'command DB read budget exceeded')
    w, core, phy, off, bt, se, gates, p, mux, oe, inputs, latch = (int(x, 16) for x in radio.groups())
    require(w == bt == p == 0, 'unstable or unavailable GCC or TLMM sample')
    require((off | oe | inputs | latch) < 128 and mux < 1 << 28 and gates < 32 and
            (se >> 31) == (gates & 1) and 0xffffffff not in (core, phy, se),
            'invalid branch or pin masks')
    rails = [dict(key=k, target_uv=uv, shared_with_bt=bool(consumers), resolved=bool(mask & (1 << i)))
             for i, (k, uv, _, consumers) in enumerate(board.RAILS)]
    pins = [dict(gpio=pin, mux=mux >> (4*i) & 15, oe=oe >> i & 1,
                 level=inputs >> i & 1, latch=latch >> i & 1) for i, pin in enumerate(PINS)]
    return dict(transport=diag, cmd_db_us=db_us, reads=reads, supplies=rails, radio_us=pin_us, pins=pins,
                pcie0=dict(core=hex(core), phy=hex(phy), off=[k for i, k in enumerate(PCIE) if off >> i & 1],
                           gdsc_conditions_met=all((x & 0x80000001) == 0x80000000 for x in (core, phy))),
                uart14=dict(se=hex(se), off=[k for i, k in enumerate(QUP) if gates >> i & 1]),
                drv2=dict(time_us=rsc_us, version=hex(int(rsc[1], 16)), idle=int(rsc[2], 16),
                          pending=int(rsc[3], 16), empty=bool(int(rsc[4]))),
                ownership='unverified', uart_protocol='unobserved', pcie_link='unobserved')


def audit(image, run, vendor):
    """Match the saved installer and CDC receipts before correlating their observations."""
    manifest = json.loads((image / 'candidate/manifest.json').read_bytes())
    install = json.loads((image / 'handset/install-record.json').read_bytes())
    capture = json.loads((run / 'handset-cdc/record.json').read_bytes())
    timing = json.loads((run / 'logs/loader-timing.json').read_bytes())
    kernel = (image / 'kernel.macho').read_bytes()
    raw = (run / 'handset-cdc/cdc.raw').read_bytes()
    digest = sha256(kernel).hexdigest()
    pair = dict(boot_a=manifest['output_sha256'], vendor_boot_a=manifest['vendor_boot_a']['output_sha256'])
    require(install['verified'] is True and install['candidate'] == pair and
            all(re.fullmatch('[0-9a-f]{64}', key) for key in (*pair.values(), install['binding'])) and
            all(install['readback'][key] == value for key, value in pair.items()) and
            capture['binding'] == install['binding'], 'installation or capture mismatch')
    require(sha256(raw).hexdigest() == timing['capture_sha256'] and len(raw) == capture['bytes'],
            'capture digest or size mismatch')
    files = [e for e in manifest['entries'] if e['name'] == 'kernel']
    require(manifest['inputs']['target'] == 'ios-27.0.1-24A446' and len(files) == 1 and
            files[0]['sha256'] == manifest['inputs']['kernel']['sha256'] == digest and
            files[0]['size'] == len(kernel), 'kernel or target mismatch')
    dtb = read_fdt(vendor)
    check_routes(tree(dtb))
    return dict(pair=pair, kernel_sha256=digest, vendor_fdt_sha256=sha256(dtb).hexdigest(),
                capture_sha256=timing['capture_sha256'], linked=linked(kernel), survey=survey(raw))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path, help='private build directory with install record')
    parser.add_argument('--run', type=Path, help='separate restart capture directory')
    parser.add_argument('--vendor-fdt', type=Path, default=ARCHIVE, help='saved DTB or Android facts tar.gz')
    args = parser.parse_args()
    try:
        print(json.dumps(audit(args.image, args.run or args.image, args.vendor_fdt), indent=2))
    except (OSError, ValueError, KeyError, struct.error, tarfile.TarError) as err:
        parser.error(str(err))


if __name__ == '__main__':
    main()
