#!/usr/bin/env python3
"""Audit saved NX769J power observations. No device interface or SOC estimator."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import statistics


TIMED = re.compile(rb'(?m)^\[ *(\d+)\.(\d{6})\]: NX769J '
                   rb'(LOCALVBAT|SCPQ|QBG|RTC|WALL) n=(\d+) ([ -~]{1,256})\r?$')
PHASES = ('INHIBIT', 'TRICKLE', 'PRECHG', 'FULLON', 'TAPER', 'TERMINATION', 'PAUSE', 'DISABLED')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def word(text, digits):
    require(len(text) == digits and re.fullmatch('[0-9a-fA-F]+', text), 'invalid hex field')
    return int(text, 16)


def _clock(rows):
    # RTC seconds are coarse. Only compare elapsed intervals within this boot.
    points = []
    for n, group in rows.items():
        if 'RTC' not in group and 'WALL' not in group:
            continue
        rtc, wall = group['RTC'][1], group['WALL'][1]
        sec, usec = int(wall['seconds']), int(wall['usec'])
        raw, ticks, hz = (int(rtc[k]) for k in ('raw', 'ticks', 'hz'))
        require(rtc['status'] == '0' and 0 < raw <= 0xffffffff and ticks > 0 and hz > 0
                and 0 <= usec < 1000000 and sec > 0, f'invalid clock at sample {n}')
        if points:
            old_raw, old_ticks, old_hz, old_wall = points[-1]
            require(old_hz == hz and ticks > old_ticks and raw >= old_raw and sec*1000000 + usec > old_wall
                    and abs((raw-old_raw)*hz - (ticks-old_ticks)) <= hz, f'clock discontinuity at {n}')
        points.append((raw, ticks, hz, sec*1000000 + usec))
    result = {'samples': len(points)}
    if len(points) >= 2:
        start, end = points[0], points[-1]
        result.update(elapsed_s=end[0]-start[0], timer_s=round((end[1]-start[1])/end[2], 6),
                      calendar_s=(end[3]-start[3])/1000000)
    return result


def audit_cdc(data, *, report_incomplete=False):
    """Join complete, timestamped Resident records from a single capture by sample ID."""
    rows = defaultdict(dict)
    previous = 0
    for m in TIMED.finditer(data):
        sec, frac, tag, number, body = m.groups()
        name, n = tag.decode(), int(number)
        parts = body.decode().split()
        fields = dict(part.split('=', 1) for part in parts)
        require(len(parts) == len(fields), f'duplicate {name} field at sample {n}')
        if name == 'LOCALVBAT' and fields.get('sid') == '1':
            continue
        timestamp = int(sec)*1000000 + int(frac)
        require(timestamp >= previous and name not in rows[n] and 1 <= n <= 0xffffffff,
                f'replayed or disordered {name} at sample {n}')
        rows[n][name] = (timestamp, fields)
        previous = timestamp
    require(rows and list(rows) == list(range(1, len(rows)+1)), 'missing or disordered samples')
    sid, pon, ibat, phase, mode, selector, ibat2 = (Counter() for _ in range(7))
    present, skew = 0, 0
    excluded = []
    for n, group in rows.items():
        require(('RTC' in group) == ('WALL' in group), f'incomplete clock at sample {n}')
        stamps = [stamp for stamp, _ in group.values()]
        span = max(stamps) - min(stamps)
        # Reject a delayed association well before the next five-second poll.
        require(span < 1000000, f'split sample {n}')
        missing = sorted({'LOCALVBAT', 'SCPQ', 'QBG'} - group.keys())
        if missing:
            require(report_incomplete, f'incomplete sample {n}')
            excluded.append(dict(sample=n, missing=missing))
            continue
        skew = max(skew, span)
        v, c, q = (group[k][1] for k in ('LOCALVBAT', 'SCPQ', 'QBG'))
        code, mv = word(v['code'], 2), int(v['mv'])
        require(v['sid'] == '7' and v['status'] == 'valid' and not word(v['irq'], 2) & 7
                and 0 < code < 127 and code*49827//1000 == mv, f'invalid SID7 sample {n}')
        usb, dc, path, state = c['raw'].split(',')
        require(int(c['usb']) == bool(word(usb, 2) & 32) and int(c['dc']) == (word(dc, 2) & 1)
                and int(c['check']) == bool(word(state, 4) & 4096)
                and c['state'] == PHASES[word(state, 4) & 7]
                and c['path'] == ('unknown', 'unknown', 'usb', 'wireless')[word(path, 2) & 3],
                f'inconsistent SCPQ sample {n}')
        ocv = [word(x, 4) for x in q['ocv'].split(',')]
        volts = [x*194637//1000000 if 0 < x < 32768 else -1 for x in ocv]
        require(len(ocv) == 2 and list(map(int, q['pon_mv'].split(','))) == volts,
                f'inconsistent power-on voltages at {n}')
        second = word(q['ibat2'], 4) != 0x8000
        require(int(q['present2']) == second, f'inconsistent second IBAT marker at {n}')
        present += second
        ibat2[q['ibat2'].lower()] += 1
        sid[mv] += 1
        pon[q['pon_mv']] += 1
        phase[c['state']] += 1
        ibat[f"{word(q['ibat_raw'], 4):04x}"] += 1
        mode[f"{word(q['mode'], 2):02x}"] += 1
        selector[int(c['sel'])] += 1
    require(len(excluded) < len(rows), 'no complete power samples')
    return dict(sha256=hashlib.sha256(data).hexdigest(), samples=len(rows)-len(excluded),
                excluded=excluded, max_join_span_us=skew,
                sid7_mv=sid, pon_mv=pon, charger_phase=phase, ibat_raw=ibat, ibat2_present=present,
                ibat2_raw=ibat2, mode=mode, selector=selector, rtc=_clock(rows), hardware_counter_uah=None,
                net_current_ua=None, live_soc_pct=None)


def _counter(points):
    # Sysfs is sampled sequentially. Recompute using poll end times to expose
    # timestamp sensitivity. Neither integral is a hardware measurement.
    def integral(index):
        return round(sum((q[index]-p[index])*(p[2]+q[2])/7200
                         for p, q in zip(points, points[1:])), 3)

    return dict(elapsed_s=round(points[-1][0]-points[0][0], 3),
                counter_delta_uah=points[-1][3]-points[0][3],
                sampled_integral_uah=integral(0), end_time_integral_uah=integral(1))


def audit_android(paths):
    """Compare charging windows without fitting or publishing a battery curve."""
    buckets = defaultdict(list)
    windows, currents, ratios = [], [], []
    thermal = Counter()
    for path in paths:
        data = path.read_bytes()
        records = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
        require(records, f'empty Android capture {path.name}')
        points = []
        for i, row in enumerate(records, 1):
            label = f'{path.name} row {i}'
            start, end = float(row['uptime_s']), float(row['end_s'])
            # Refuse crossed or missing polls. The December survey used 4-6 s.
            require(int(row['n']) == i and 0 <= start <= end <= start+10 and
                    (not points or points[-1][1] < start <= points[-1][0]+10),
                    f'{label} discontinuous time or sample number')
            mv = int(row.get('vbat', row.get('tz3')))
            current, pack, pct = (int(row[k]) for k in
                                  ('battery_current_now', 'battery_voltage_now', 'battery_capacity'))
            charge = int(row['charge_counter']) if 'charge_counter' in row else None
            require(0 < mv <= 6279 and 0 < pack <= 12000000 and abs(current) <= 20000000 and
                    0 <= pct <= 100 and (charge is None or 0 <= charge <= 20000000),
                    f'{label} invalid measurement')
            status = row.get('battery_status', row.get('status'))
            require(status and row['usb_online'] in ('0', '1'), f'{label} missing power state')
            buckets[status, row['usb_online'], mv].append(pct)
            pair = [int(row[k]) for k in (('ib0', 'ib1') if 'ib0' in row else ('tz4', 'tz5'))]
            thermal[f'{pair[0]},{pair[1]}'] += 1
            currents.append(current)
            ratios.append(pack/(1000*mv))
            points.append((start, end, current, charge, pct))
        report = dict(file=path.name, sha256=hashlib.sha256(data).hexdigest(), samples=len(points))
        if len(points) >= 2 and points[0][3] is not None:
            report.update(_counter(points))
            full = next((j for j, p in enumerate(points) if p[4] == 100), None)
            if full is not None and full < len(points)-1 and all(p[4] == 100 for p in points[full:]):
                report['at_100_percent'] = _counter(points[full:])
        windows.append(report)
    require(windows, 'supply Android sample files')
    bins = [dict(status=state, usb_online=int(usb), bcl_mv=mv, samples=len(values),
                 min_pct=min(values), max_pct=max(values))
            for (state, usb, mv), values in sorted(buckets.items())]
    return dict(samples=len(currents), windows=windows, current_range_ua=[min(currents), max(currents)],
                median_pack_to_bcl=round(statistics.median(ratios), 5), bcl_current_pairs=thermal,
                voltage_bins=bins, worst_ambiguity_pp=max(b['max_pct']-b['min_pct'] for b in bins))


def overlap(cdc, android):
    """Shared channel levels alone cannot establish a calibration."""
    return sorted(set(cdc['sid7_mv']) & {b['bcl_mv'] for b in android['voltage_bins']})


def audit_firmware(directory):
    """Index diagnostics on the two known firmware families, never execute them."""
    if __package__:
        from .nx769j_stock_fdt import tree
    else:
        from nx769j_stock_fdt import tree

    hashes = {'O': '9645fa40a5489ef11ef3ef00016682c49c503af7ded1bbccbf3f830a61c7ee6f',
              'H': '530c3e0ed7490d74ff15c0c30994c6f18a4447f6cc215e1f8c7bf0739a85189e'}
    dtb_hash = '8f38e88386a6c6015bc75eb5da7e69ffcf0779ff88532730d784c9c33cce643b'
    strings = dict(accumulator=b'pmqbg_get_accumulator_properties', fifo=b'pmqbg_sdam_get_periph_fifo_data',
                   channels=b'fifo_index = %d, acc0_data', handshake=b'pmqbg_sdam_set_qbg_pbs_status failed',
                   age=b'validate_and_load_sdam_data:: b_sdam_outdated',
                   correction=b'Get_Time_Correction::delta_time_fifo',
                   sense=b'Calculate:: R-sense ibat', sample_time=b'Calculate::fifo[%d], deltaTime',
                   measurements=b'Calculate::fifo[%d], ibatt1')
    index = {}
    for label, digest in hashes.items():
        messages = (directory / f'{label}adsp.b20').read_bytes()
        config = (directory / f'{label}adsp_dtb.b01').read_bytes()
        require(hashlib.sha256(messages).hexdigest() == digest and
                hashlib.sha256(config).hexdigest() == dtb_hash, f'unrecognized {label} firmware pair')
        index[label] = {name: hex(messages.index(term)) for name, term in strings.items()}
    # The two default configuration files are byte identical. Read the first
    # of four packed trees, leaving all overlays and other trees untouched.
    pos = 0x11c
    size = int.from_bytes(config[pos+4:pos+8], 'big')
    node = tree(config[pos:pos+size])['/sw/core/pmic/battman/gauge_cfg']
    require(node['compatible'] == b'qcom,pm-battman-gauge\0', 'unexpected default gauge')
    settings = {k: int.from_bytes(node[k], 'big') for k in
                ('pon-debug-fifo-count', 'hpm-fifo-len', 'fvss-vbatt-filt-tau-us', 'fcss-ibatt-filt-tau-us')}
    return dict(b20_sha256=hashes, dtb_sha256=dtb_hash, b20_offsets=index,
                default_gauge_config=settings, active_gauge_confirmed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cdc', type=Path, action='append', default=[], help='single boot cdc.raw, repeatable')
    parser.add_argument('--android', type=Path, help='directory with sample-1.csv through sample-3.csv')
    parser.add_argument('--firmware', type=Path, help='saved stock and HyperOS4 battery-sources directory')
    parser.add_argument('--report-incomplete', action='store_true',
                        help='list incomplete power groups and count only complete timed triplets')
    args = parser.parse_args()
    if not (args.cdc or args.android or args.firmware):
        parser.error('supply at least one saved input')
    result = {}
    try:
        if args.android:
            result['android'] = audit_android([args.android / f'sample-{n}.csv' for n in (1, 2, 3)])
        if args.firmware:
            result['firmware'] = audit_firmware(args.firmware)
        if args.cdc:
            records = {}
            seen = set()
            for file in args.cdc:
                row = audit_cdc(file.read_bytes(), report_incomplete=args.report_incomplete)
                require(row['sha256'] not in seen, f'duplicate CDC capture {file}')
                seen.add(row['sha256'])
                if args.android:
                    row['shared_android_bcl_mv'] = overlap(row, result['android'])
                records[str(file)] = row
            result['captures'] = records
    except (KeyError, OSError, TypeError, ValueError, csv.Error) as exc:
        parser.error(f'invalid input: {exc}')
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
