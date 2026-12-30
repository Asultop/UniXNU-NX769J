#!/usr/bin/env python3
"""Compare the static SID7 curve with saved Android rows and Resident publications.

All differences are percentage points. Android's reported capacity is a
reference for that row only. No live SOC, charger control or device access.
"""
import argparse
from collections import Counter, defaultdict
import csv
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import re
import statistics

if __package__:
    from . import nx769j_qbg_audit as qbg
else:
    import nx769j_qbg_audit as qbg


ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT/'package/battery/Nx769jBatteryPolicy.h'
LOCAL = ROOT/'package/drivers/Nx769jLocalPower.h'
LEVELS = {code*49827//1000: code for code in range(1, 127)}
PUBLICATION = re.compile(rb'(?m)^\[ *(\d+)\.(\d{6})\]: NX769J LOCALPS cell_mv=(\d+) '
                         rb'estimated_pct=(\d+) external=([01]) capable=([01]) phase=([0-7]) charging=([01])\r?$')


@lru_cache(maxsize=1)
def curve():
    """Use the checked-out voltage knots and interpolation cutoff."""
    policy = POLICY.read_text()
    table = re.search(r'nx769j_battery_voltage_curve\([^)]*\)\s*\{\s*'
                      r'static const int32_t table\[\]\[2\]\s*=\s*\{([^;]+)\};', policy)
    cutoff = re.search(r'nx769j_battery_voltage_curve\(int32_t\(mv \* 1000\), mv > (\d+)\)', LOCAL.read_text())
    qbg.require(table and cutoff, 'unrecognized LocalPower policy')
    knots = [(int(v), int(p)) for v, p in re.findall(r'\{\s*(\d+),\s*(\d+)\s*\}', table[1])]
    qbg.require(len(knots) >= 2 and knots[0][1] == 100 and knots[-1][1] == 0 and
                all(a > b and p > q for (a, p), (b, q) in zip(knots, knots[1:])), 'invalid voltage curve')
    return knots, int(cutoff[1])


def estimate(mv):
    """Evaluate the instantaneous curve. The Resident median and hold come later."""
    if not 3000 <= mv <= 4650:
        return None
    knots, cutoff = curve()
    uv = mv*1000
    for i, (base, pct) in enumerate(knots):
        if uv >= base:
            if not i or mv <= cutoff:
                return pct
            upper, high = knots[i-1]
            span = upper-base
            return pct + ((uv-base)*(high-pct)+span//2)//span
    return 0


def sensitivity(mv, count):
    """One raw code is 49.827 mV before conversion to integer millivolts."""
    code = LEVELS[mv]
    def neighbor(delta):
        n = code+delta
        if not 0 < n < 127:
            return None
        return estimate(n*49827//1000)
    return dict(sid7_mv=mv, samples=count, code=code, minus_one_code_pct=neighbor(-1),
                curve_pct=estimate(mv), plus_one_code_pct=neighbor(1))


def difference(values):
    if not values:
        return None
    return dict(samples=len(values), min_pp=min(values), max_pp=max(values),
                mean_pp=round(statistics.mean(values), 3),
                mean_absolute_pp=round(statistics.mean(map(abs, values)), 3))


def android(paths):
    """Keep charge state and USB context separate. Weight rows, not voltage bins."""
    checked = qbg.audit_android(paths)
    groups = defaultdict(list)
    skipped = 0
    seen = set()
    for path, window in zip(paths, checked['windows']):
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        qbg.require(digest == window['sha256'] and digest not in seen, 'changed or duplicated Android CSV')
        seen.add(digest)
        for row in csv.DictReader(io.StringIO(data.decode('utf-8-sig'))):
            mv = int(row.get('vbat', row.get('tz3')))
            pct = estimate(mv)
            if pct is None:
                skipped += 1
                continue
            status = row.get('battery_status', row.get('status'))
            groups[status, int(row['usb_online'])].append(pct-int(row['battery_capacity']))
    bins = []
    for b in checked['voltage_bins']:
        pct = estimate(b['bcl_mv'])
        if pct is None:
            continue
        bins.append(dict(**b, curve_pct=pct, min_diff_pp=pct-b['max_pct'], max_diff_pp=pct-b['min_pct']))
    return dict(samples=checked['samples'], excluded_outside_curve=skipped,
                files=[dict(file=r['file'], sha256=r['sha256']) for r in checked['windows']],
                curve_minus_android=[dict(status=state, usb_online=usb, **difference(rows))
                                     for (state, usb), rows in sorted(groups.items())],
                voltage_bins=bins)


def resident(data, reference=None, *, report_incomplete=False):
    """Report documented holds only from timestamped LOCALPS rows, never their echoes."""
    checked = qbg.audit_cdc(data, report_incomplete=report_incomplete)
    excluded = {r['sample'] for r in checked['excluded']}
    rechecking = Counter()
    for m in qbg.TIMED.finditer(data):
        if m[3] == b'SCPQ' and int(m[4]) not in excluded:
            fields = dict(token.split('=', 1) for token in m[5].decode().split())
            if int(fields['check']):
                rechecking[fields['state']] += 1
    rows = []
    for m in PUBLICATION.finditer(data):
        sec, us, mv, published, external, capable, phase, charging = map(int, m.groups())
        clock = sec*1000000+us
        qbg.require(not rows or clock > rows[-1]['time_us'], 'repeated or reversed publication time')
        pct = estimate(mv)
        qbg.require(mv in LEVELS and pct is not None and published <= 100 and
                    (not capable or (external and 1 <= phase <= 5)) and charging == (capable and phase != 5),
                    'invalid Resident publication')
        rows.append(dict(time_us=clock, cell_mv=mv, published_pct=published, curve_pct=pct,
                         published_minus_curve_pp=published-pct, external=external, capable=capable,
                         phase=qbg.PHASES[phase], charging=charging))
    timed = len(re.findall(rb'(?m)^\[ *\d+\.\d{6}\]: NX769J LOCALPS cell_mv=', data))
    qbg.require(len(rows) == timed, 'malformed timed publication')
    fragments = data.count(b']: NX769J LOCALPS cell_mv=')-timed
    return dict(sha256=checked['sha256'], samples=checked['samples'], excluded=checked['excluded'],
                charger_phase=checked['charger_phase'], recheck_by_phase=rechecking,
                pon_mv=checked['pon_mv'], ibat2_present=checked['ibat2_present'], mode=checked['mode'],
                sid7=[sensitivity(mv, count) for mv, count in sorted(checked['sid7_mv'].items())],
                shared_android_bcl_mv=qbg.overlap(checked, reference) if reference is not None else None,
                excluded_timestamp_fragments=fragments, timed_publications=rows,
                published_minus_curve=difference([r['published_minus_curve_pp'] for r in rows]),
                live_soc_pct=checked['live_soc_pct'], hardware_counter_uah=checked['hardware_counter_uah'],
                net_current_ua=checked['net_current_ua'], resident_soc_error_pp=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--android', type=Path, help='directory with sample-1.csv through sample-3.csv')
    parser.add_argument('--cdc', action='append', type=Path, default=[], help='one saved boot per file')
    parser.add_argument('--report-incomplete', action='store_true', help='exclude incomplete numbered groups')
    args = parser.parse_args()
    if not (args.android or args.cdc):
        parser.error('supply --android or --cdc')
    try:
        reference = android([args.android/f'sample-{i}.csv' for i in (1, 2, 3)]) if args.android else None
        seen, captures = set(), {}
        for path in args.cdc:
            row = resident(path.read_bytes(), reference, report_incomplete=args.report_incomplete)
            qbg.require(row['sha256'] not in seen, 'duplicate CDC boot')
            seen.add(row['sha256'])
            captures[str(path)] = row
    except (OSError, KeyError, ValueError, TypeError, csv.Error) as exc:
        parser.error(f'invalid input: {exc}')
    print(json.dumps(dict(android=reference, captures=captures, units='percentage points',
                          interpretation='A publication gap measures filtering. Adjacent codes show sensitivity. '
                                         'Android differences apply only to the saved Android rows. '
                                         'No independent Resident SOC was measured.'), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
