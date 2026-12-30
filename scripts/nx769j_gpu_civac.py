#!/usr/bin/env python3
"""Inspect GCIVAC v1 in a closed NX769J run, optionally against R370 or a tagged control."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median_low

from nx769j_display_widget_trace import closed_raw
from nx769j_ui_fps import U32, U64, timeline_console
from nx769j_gpu_clean import SOURCE_KIB, parse as parse_clean, ratio
import nx769j_gpu_window as gpu_window

HERE = Path(__file__).resolve().parent
R370 = '1cfdf96ebc652c1d3bb9cf2c6aad9af29a96031ac59714d83d071df5274bfe8d'
PINS = json.loads((HERE/'data/nx769j-adreno-inputs.json').read_bytes())
PHASES = ('submit', 'complete')
ROW = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GCIVAC id=(\d+) v=1 mode=([01]) '
                 rb'us=(\d+) p=([01]) n=(\d+) kib=(\d+) t=(\d+)/(\d+) src=(\d+)/(\d+) '
                 rb'w=(\d+)/(\d+)/(\d+)/(\d+) cancel=(\d+)/(\d+)/(\d+) err=(\d+) drop=(\d+)(?=\r?\n)')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def build_mode(build, digest):
    """R370 predates the two tagged rows. Missing candidate rows always fail."""
    for key in ('adreno740_revision', 'adreno740_abi_sha256'):
        require(build[key] == PINS[key], 'Unexpected ' + key)
    require(build['metal_profile'] == 'mainline' and build['target'] == 'arm64e-apple-ios27.0'
            and build['clean_trace'] is True and type(build['clean_groups']) is bool,
            'Expected 24A446 mainline physical cache tracing')
    if digest == R370:
        require(build['adreno740_patches'] == PINS['adreno740_patches'][:15]
                and 'civac_groups' not in build and build['clean_groups'], 'R370 receipt mismatch')
        return None
    patches = build['adreno740_patches']
    expected = PINS['adreno740_patches'][14:16]
    mode = build.get('civac_groups')
    require(len(expected) == 2, 'Missing board cache overlays')
    if 'civac_trace' in build:
        trace = build['civac_trace']
        require(type(mode) is bool and type(build['job_phases']) is bool
                and trace is (mode or build['job_phases']), 'Inconsistent writer trace receipt')
        if not trace:
            require([p for p in patches if p['file'].startswith(('0015-', '0016-'))] == expected[:1],
                    'Unexpected imported writer overlay')
            return None
    require(type(mode) is bool and (not mode or build['clean_groups'])
            and [p for p in patches if p['file'].startswith(('0015-', '0016-'))] == expected,
            'Missing or inconsistent GCIVAC build selection')
    return mode


def stats(n, kib, total, peak, source, source_us, workers, canceled):
    offered = [sum(workers[i+1:]) for i in range(3)]
    return dict(calls=n, kib=kib, sum_us=total, peak_us=peak, mean_us=ratio(total, n),
                source_size_calls=source, source_size_us=source_us,
                source_size_mean_us=ratio(source_us, source), workers=workers, offered=offered,
                canceled=canceled, cancellation_pct_of_offered=[
                    ratio(100 * c, w) for c, w in zip(canceled, offered, strict=True)])


def phase(values, ident):
    n, kib, total, peak, source, source_us, *tail = values
    workers, canceled, errors, dropped = tail[:4], tail[4:7], tail[7], tail[8]
    require(not errors and not dropped, f'Failed or dropped samples in gesture {ident}')
    # The timestamps are accumulated as ticks before truncation to whole microseconds.
    # Each individual duration can be up to one microsecond larger than its floor.
    rest = n - source
    other_kib = kib - source * SOURCE_KIB
    require(sum(workers) == n and all(c <= sum(workers[i+1:]) for i, c in enumerate(canceled))
            and rest >= 0 and kib <= U64 >> 10 and kib % 4 == 0 and other_kib >= rest * 2048
            and (rest != 1 or other_kib != SOURCE_KIB)
            and (rest or (other_kib == 0 and source_us == total))
            and (source or not source_us) and max(peak, source_us) <= total
            and (total < n * (peak + 1) if n else not total)
            and (source_us < source * (peak + 1) if source else not source_us)
            and total - source_us <= rest * (peak + 1), f'Inconsistent GCIVAC counters for {ident}')
    return stats(n, kib, total, peak, source, source_us, workers, canceled)


def combine(rows):
    def add(key):
        return sum(r[key] for r in rows)

    def slots(key):
        return [sum(x) for x in zip(*(r[key] for r in rows), strict=True)]

    return stats(add('calls'), add('kib'), add('sum_us'), max(r['peak_us'] for r in rows),
                 add('source_size_calls'), add('source_size_us'), slots('workers'), slots('canceled'))


def parse(data, windows, clean_groups, mode):
    """Consume de-framed console bytes. A tagged call is already in GCLEAN's CI count."""
    require(mode is None or type(mode) is bool, 'Invalid GCIVAC mode')
    clean = parse_clean(data, windows, clean_groups)
    missing = data.count(b'NX769J GCIVAC')
    if mode is None:
        require(not missing, 'Unexpected tagged evidence on an untagged build')
        return dict(clean=clean, civac=None)
    require(not mode or clean_groups, 'CIVAC groups require the CLEAN pool')
    rows, echoes = {}, 0
    for match in ROW.finditer(data):
        fields = match.groups()
        require(all(len(v) <= 20 and int(v) <= (U64 if i in (2, 5) else U32)
                    for i, v in enumerate(fields)), 'Oversized GCIVAC field')
        ident, groups, start, p, *values = map(int, fields)
        require(ident and start and groups == mode, 'GCIVAC identity or mode mismatch')
        key = ident, p
        if key in rows:
            echoes += 1
            require(rows[key] == (start, values), 'Conflicting GCIVAC echoes')
        rows[key] = start, values
        missing -= 1
    require(not missing, 'Malformed GCIVAC row')
    selected = []
    for read in clean['windows']:
        ident, start = read['id'], read['start_us']
        item = dict(id=ident, start_us=start)
        for p, label in enumerate(PHASES):
            pair = rows.get((ident, p))
            require(pair and pair[0] == start, f'Missing or mismatched {label} for {ident}')
            item[label] = phase(pair[1], ident)
        rest = read['source_size_ci'] - sum(item[k]['source_size_calls'] for k in PHASES)
        require(rest >= 0, f'Tagged subset exceeds GCLEAN CI count for {ident}')
        item['source_size_untagged_ci'] = rest
        selected.append(item)
    totals = {key: combine([r[key] for r in selected]) for key in PHASES}
    totals['source_size_untagged_ci'] = sum(r['source_size_untagged_ci'] for r in selected)
    return dict(clean=clean, civac=dict(mode=int(mode), windows=selected, totals=totals,
                                       all_trace_echoes=echoes))


def analyze(run):
    summary = {}
    raw = closed_raw(run/'handset-cdc/cdc.raw', summary)
    digest = sha256(raw).hexdigest()
    logs = run/'logs'
    build = json.loads((logs/'gpu-build.json').read_bytes())
    mode = build_mode(build, digest)
    saved = json.loads((logs/'gpu-window.json').read_bytes())
    saved = saved.get('candidate', saved)
    require(saved['sha256'] == digest and saved['hz'] == 120 and raw.count(gpu_window.BOOT_LEASE) == 1,
            'Wrong SHA, panel mode or boot count')
    # Recompute gesture identity, path, GM bounds, counters and moving interval data.
    gpu = gpu_window.analyze(raw, saved['ids'], saved['hz'], saved['counter_window']['tail_ms'])
    require(len(gpu['gestures']) == len(saved['gestures']) and gpu['clocks']['panel_verified'],
            'Incomplete gesture set or unverified panel')
    windows, first = {}, []
    for row, old in zip(gpu['gestures'], saved['gestures'], strict=True):
        require(all(row[k] == old[k] for k in ('id', 'points', 'trajectory_sha256', 'methods'))
                and row['methods'] and not row['methods']['dropped'], 'GM or path receipt mismatch')
        windows[row['id']] = row['methods']['start_us']
        first.append((row.get('first') or {}).get('down_to_latch_us'))
    require(list(windows) == saved['ids'], 'Unexpected window order')
    cache = parse(timeline_console(raw), windows, build['clean_groups'], mode)
    moving = gpu['moving']
    context = dict(hz=gpu['hz'], intervals=moving['intervals'], panel_beats=moving['panel_beats'],
                   confirmed_fps=moving['confirmed_fps'], first_latch_us=first,
                   first_latch_lower_median_us=median_low(first) if None not in first else None,
                   points=sum(g['points'] for g in gpu['gestures']),
                   gc=gpu['counter_window']['gc'], producer=gpu['counter_window']['producer'])
    if (logs/'overlap.json').exists():
        overlap = json.loads((logs/'overlap.json').read_bytes())
        require(overlap['sha256'] == digest and [g['id'] for g in overlap['gestures']] == saved['ids']
                and overlap['moving']['intervals'] == moving['intervals']
                and overlap['moving']['panel_periods'] == moving['panel_beats'],
                'Wrong overlap report')
        for key in ('long_intervals', 'long_with_prebegin_over_period'):
            context[key] = overlap['moving'][key]
    return (dict(run=run.name, sha256=digest, receipt=summary, context=context, **cache), gpu)


def difference(left, right, keys):
    return {k: round(right[k] - left[k], 3) if None not in (left.get(k), right.get(k)) else None
            for k in keys}


def compare(a, b):
    left, baseline = a
    right, candidate = b
    require(left['sha256'] != right['sha256'], 'Duplicate capture')
    # The shared reader rejects unmatched trajectories, panel rates and counter tails.
    result = gpu_window.compare(baseline, candidate)
    result['clean_delta'] = difference(left['clean']['totals'], right['clean']['totals'],
        ('source_size_ci', 'source_size_reads', 'source_size_mean_us', 'read_mean_us'))
    result['motion_delta'] = difference(left['context'], right['context'],
        ('first_latch_lower_median_us', 'long_intervals', 'long_with_prebegin_over_period'))
    result['civac_delta'] = None
    if left['civac'] is not None and right['civac'] is not None:
        result['civac_delta'] = {k: difference(left['civac']['totals'][k], right['civac']['totals'][k],
            ('calls', 'mean_us', 'peak_us', 'source_size_calls', 'source_size_mean_us')) for k in PHASES}
    else:
        result['conditions'].append('untagged_baseline_has_no_phase_timing')
    return result


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run', type=Path, help='Closed candidate run directory')
    ap.add_argument('--baseline', type=Path, help='Closed R370 or tagged control directory')
    args = ap.parse_args()
    try:
        right = analyze(args.run)
        report = dict(candidate=right[0])
        if args.baseline:
            left = analyze(args.baseline)
            report.update(baseline=left[0], comparison=compare(left, right))
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        ap.error(str(error))
