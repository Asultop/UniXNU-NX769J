#!/usr/bin/env python3
"""Compare moving DIRECT intervals and the first substantial producer job.

Run after nx769j_display_jobs.py. The CP thresholds describe workload only.
Neither a CP delta nor latch confirmation establishes changed pixels. Windows
use SwapBegin relative to touch-down, in microseconds, with exclusive ends.
All medians use the lower nearest rank. The whole-contact denominator
includes time before the first confirmation and after the last one.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import nx769j_display_jobs as jobs
import nx769j_display_overlap as overlap
from nx769j_display_widget_trace import closed_raw
import nx769j_gpu_window as window
import nx769j_ui_fps as fps


THRESHOLDS = (1000, 1500, 2000, 2500)
REFERENCE = 2000
EDGES = (0, 175000, 325000, 375000)
WINDOWS = ('before_down', 'start', 'middle', 'late', 'tail')


def median(values):
    return fps._quantile(sorted(values), .5) if values else None


def first_work(rows):
    """An unobserved prefix prevents a claim about the first qualifying job."""
    selected = {}
    for limit in THRESHOLDS:
        for row in rows:
            if row['down_to_begin_us'] < 0:
                continue
            if row['cp_ticks'] is None:
                selected[str(limit)] = dict(status='incomplete', swap=None)
                break
            # Compare 19.2 MHz ticks directly, before rounding for display.
            if row['cp_ticks'] * 5 >= limit * 96:
                selected[str(limit)] = dict(status='observed', **row)
                break
        else:
            selected[str(limit)] = dict(status='not_reached', swap=None)
    swaps = {v['swap'] for v in selected.values()}
    return dict(thresholds_us=selected, same_swap=None if None in swaps else len(swaps) == 1)


def summarize(rows):
    beats = sum(r['periods'] for r in rows)
    long = [r for r in rows if r['periods'] >= 3]
    hz = overlap.HZ
    return dict(intervals=len(rows), panel_periods=beats, lost_periods=beats-len(rows),
                confirmed_fps=round(len(rows)*hz/beats, 3) if beats else None,
                single=sum(r['periods'] == 1 for r in rows),
                double=sum(r['periods'] == 2 for r in rows),
                long_intervals=len(long), long_lost_periods=sum(r['periods']-1 for r in long),
                long_prebegin_over_period=sum(r['enqueue_to_begin_us']*hz > 1000000 for r in long),
                begin_after_confirmation=sum(r['confirmation_to_begin_us'] > 0 for r in rows),
                enqueue_over_period=sum(r['enqueue_interval_us']*hz > 1000000 for r in rows),
                one_job_samples=sum(r['cp_ticks'] is not None for r in rows),
                p50_us={k: median([r[k] for r in rows if r[k] is not None]) for k in
                        ('enqueue_to_begin_us', 'confirmation_to_begin_us', 'begin_to_end_us',
                         'enqueue_interval_us', 'cp_us')})


def windows(rows):
    groups = {k: [] for k in WINDOWS}
    for row in rows:
        groups[WINDOWS[bisect_right(EDGES, row['down_to_begin_us'])]].append(row)
    return {k: summarize(v) for k, v in groups.items()}


def change_flags(data):
    """An enabled DIRECT boot emits one aggregate flag on every TL d."""
    flags = {}
    for match in fps.DETAIL.finditer(data):
        number = int(match[1])
        suffix = match[0].partition(b' change=')[2]
        value = int(suffix) if suffix else None
        if flags.setdefault(number, value) != value:
            raise ValueError('Conflicting sampled RGB change flags')
    if all(value is None for value in flags.values()):
        return None
    if None in flags.values():
        raise ValueError('Missing sampled RGB change flag')
    return flags


def change_counts(counts, span, moving=False):
    """Keep the physical period denominator separate from full contact time."""
    changed, unknown = counts[1], counts[2]
    rate = None if unknown or not span else round(changed*(overlap.HZ if moving else 1000000)/span, 3)
    return dict(observations=sum(counts.values()), changed=changed, no_change_detected=counts[0],
                unknown=unknown, sampled_changes_per_s=rate, **({'panel_periods': span} if moving
                                                               else {'duration_us': span}))


def sampled_changes(ident, down, up, group, clients, rows, flags):
    """Only compare new enqueues confirmed during the contact. Never bridge unknown samples."""
    selected = [r for r in group if r.swap >= down]
    if any(r.n not in flags for r in selected) or any(r['latch_n'] not in flags for r in rows):
        raise ValueError('Unpaired sampled RGB evidence')

    def first(candidates):
        for r in candidates:
            if flags[r.n] == 2:
                return dict(status='incomplete', us=None)
            if flags[r.n] == 1:
                return dict(status='observed', us=r.us-down)
        return dict(status='no_detection' if candidates else 'no_candidates', us=None)

    gaps = Counter()
    last = None
    for r in selected:
        if flags[r.n] == 2:
            last = None
        elif flags[r.n] == 1:
            if last is not None:
                periods = (r.frame-last.frame) & fps.U32
                if fps.U32 in (r.frame, last.frame) or not 0 < periods < 1 << 31:
                    raise ValueError('Invalid RGB change period')
                gaps[min(periods, 3)] += 1
            last = r
    return dict(contact=change_counts(Counter(flags[r.n] for r in selected), up-down),
                moving=change_counts(Counter(flags[r['latch_n']] for r in rows),
                                     sum(r['periods'] for r in rows), True),
                first_enqueue=first(selected),
                first_new_begin=first([r for r in selected if clients[ident, r.swap][2] >= down]),
                between_detections=dict(single=gaps[1], double=gaps[2], three_plus=gaps[3]))


def changes_summary(gestures):
    def totals(key, span):
        counts = Counter()
        for g in gestures:
            row = g[key]
            counts.update({0: row['no_change_detected'], 1: row['changed'], 2: row['unknown']})
        return change_counts(counts, sum(g[key][span] for g in gestures), key == 'moving')

    def first(key):
        seen = [g[key]['us'] for g in gestures if g[key]['us'] is not None]
        return dict(observed=len(seen), incomplete=sum(g[key]['status']=='incomplete' for g in gestures),
                    p50_us=median(seen))

    return dict(contacts=len(gestures), contact=totals('contact', 'duration_us'),
                moving=totals('moving', 'panel_periods'), first_enqueue=first('first_enqueue'),
                first_new_begin=first('first_new_begin'),
                between_detections={k: sum(g['between_detections'][k] for g in gestures)
                                    for k in ('single', 'double', 'three_plus')})


def contact_window(ident, down, up, group, details, clients):
    """Count new enqueues confirmed during contact, including stationary gaps."""
    if not 0 < down < up:
        raise ValueError('Invalid contact duration')
    selected = []
    for i, latch in enumerate(group):
        if not down <= latch.us <= up or not 0 < latch.swap <= latch.us:
            raise ValueError('Latch outside contact')
        if i and ((latch.n - group[i-1].n) & fps.U32 != 1 or group[i-1].us >= latch.us
                  or group[i-1].swap >= latch.swap):
            raise ValueError('Discontinuous contact latches')
        if latch.swap < down:
            continue
        row = clients.get((ident, latch.swap))
        if not row or not 0 < row[2] <= row[3] <= latch.swap:
            raise ValueError('Missing contact producer')
        overlap._detail(latch, details)
        selected.append(latch.us)
    span = up - down
    times = [down, *selected, up]
    return dict(duration_us=span, new_enqueues_confirmed=len(selected),
                confirmed_per_s=round(len(selected)*1_000_000/span, 3),
                first_us=selected[0]-down if selected else None,
                tail_us=up-selected[-1] if selected else None,
                longest_gap_us=max(b-a for a, b in zip(times, times[1:])))


def measure(data, saved, gpu, *, ipc=False, clock=False):
    """Reuse the producer join and validate its moving pairs on one console."""
    enabled = saved['job_phases']
    records, overflow = jobs.records(data)
    clocks = window._clocks(data, overlap.HZ)
    if (gpu['hz'] != overlap.HZ or not all(clocks[k] and gpu['clocks'][k]
            for k in ('cp_qualified', 'panel_verified'))):
        raise ValueError('Expected qualified CP and panel clocks')
    if type(enabled) is not bool or (not enabled and (records or overflow)):
        raise ValueError('Inconsistent GJOB selection')
    diag = Counter(malformed=data.count(b'NX769J TL p ') + data.count(b'NX769J TL l '))
    points, latches = fps._records(data, -1, diag)
    ids = saved['ids']
    contacts = [c for c in fps._contacts(points, diag) if c[0] in ids]
    if (not ids or len(set(ids)) != len(ids) or ids != gpu['ids'] or [c[0] for c in contacts] != ids
            or any(v for k, v in diag.items() if k != 'echoes')):
        raise ValueError('Damaged contacts, latches or gesture selection')
    clients, preceding, _ = overlap._client_records(data)
    details = fps.timeline_details(data)
    methods = window._methods(data, diag)
    if (diag['malformed_methods'] or diag['methods_conflicts']
            or data.count(b'NX769J TL d ') != sum(1 for _ in fps.DETAIL.finditer(data))):
        raise ValueError('Malformed method or DIRECT record')

    flags = change_flags(data)
    moving, gestures, reference = [], [], []
    for contact, source, summary in zip(contacts, gpu['gestures'], saved['gestures'], strict=True):
        ident, down, up, moves, limit = contact
        gm = window._method_group(methods, ident, down, up, limit, diag)
        if (not gm or gm != source['methods'] or summary['id'] != ident
                or (source['id'], source['down_us'], source['up_us']) != (ident, down, up)):
            raise ValueError('Inconsistent contact or GPU window')
        start = gm['start_us']
        stop = start + (gm['duration_ms']+1)*1000
        group = [r for r in latches if down <= r.us <= up]
        contact_stats = contact_window(ident, down, up, group, details, clients)
        first = contact_stats['first_us']
        rows = []
        for a, b in zip(group, group[1:]):
            if bisect_right(moves, a.us) >= bisect_right(moves, b.us):
                continue
            pair = overlap._pair(ident, a, b, details, clients)
            prior = preceding.get(b.swap)
            if prior and (prior[4] != a.swap or (prior[0] != ident and a.swap >= down)):
                prior = None
            row = jobs.align(prior, clients[ident, b.swap], records, start, stop, True, enabled)
            row.update(latch_n=b.n, periods=pair['periods'], crosses_down=a.swap < down)
            index = len(moving) + len(rows)
            if index >= len(saved['intervals']) or row != saved['intervals'][index]:
                raise ValueError('Moving interval differs from saved producer job')
            # An older capture can have an exact one-job delta without GJOB.
            job = row['one_job'] if row['status'] in ('disabled', 'matched') else None
            rows.append(dict(swap=row['swap'], latch_n=b.n, periods=row['periods'],
                             down_to_begin_us=row['begin_us']-down, down_to_latch_us=b.us-down,
                             confirmation_to_begin_us=row['begin_us']-a.us,
                             enqueue_to_begin_us=pair['enqueue_to_begin_us'],
                             begin_to_end_us=pair['begin_to_end_us'],
                             enqueue_interval_us=pair['enqueue_interval_us'],
                             cp_ticks=job['cp_ticks'] if job else None, cp_us=job['cp_us'] if job else None))
        counts = len(rows), sum(r['periods'] for r in rows)
        if (counts != (source['intervals'], source['panel_beats'])
                or counts != (summary['intervals'], summary['panel_periods'])
                or summary['overflow'] != (overflow.get(ident, 0) if enabled else None)):
            raise ValueError('Inconsistent moving totals or overflow')
        work = first_work(rows)
        hit = work['thresholds_us'][str(REFERENCE)]
        if hit['status'] == 'observed':
            reference.append(hit)
        gestures.append(dict(id=ident, down_us=down, first_enqueue_latch_us=first,
                             contact=contact_stats, **work))
        if flags is not None:
            gestures[-1]['sampled_rgb'] = sampled_changes(ident, down, up, group, clients, rows, flags)
        if ipc:
            from nx769j_display_ipc import window_report
            gestures[-1]['ipc'] = window_report(data, ident, gm, down, up, rows)
            if clock:
                from nx769j_display_timer import window_report as timer_window
                gestures[-1]['timer'] = timer_window(data, ident, gm, gestures[-1]['ipc'],
                                                     saved['peaks'][len(gestures)-1])
        moving.extend(rows)
    if len(moving) != len(saved['intervals']) or saved['moving'] != jobs.summarize(saved['intervals']):
        raise ValueError('Inconsistent producer report')
    duration = sum(g['contact']['duration_us'] for g in gestures)
    confirmations = sum(g['contact']['new_enqueues_confirmed'] for g in gestures)
    extra = {}
    if flags is not None:
        extra['sampled_rgb'] = changes_summary([g['sampled_rgb'] for g in gestures])
    return dict(panel_hz=overlap.HZ, gestures=gestures, moving=summarize(moving), **extra,
                whole_contact=dict(duration_us=duration, new_enqueues_confirmed=confirmations,
                                   confirmed_per_s=round(confirmations*1_000_000/duration, 3)),
                first_enqueue_latch_p50_us=median([g['first_enqueue_latch_us'] for g in gestures
                                                   if g['first_enqueue_latch_us'] is not None]),
                same_swap_count=sum(g['same_swap'] is True for g in gestures),
                reference=dict(cp_threshold_us=REFERENCE, samples=len(reference),
                               long_intervals=sum(r['periods'] >= 3 for r in reference),
                               lost_periods=sum(r['periods']-1 for r in reference),
                               down_to_begin_p50_us=median([r['down_to_begin_us'] for r in reference]),
                               down_to_latch_p50_us=median([r['down_to_latch_us'] for r in reference])),
                window_start_us=dict(zip(WINDOWS, (None, *EDGES))), windows=windows(moving))


def report(run, jobs_path=None, *, ipc=False, clock=False):
    logs = run/'logs'
    saved = json.loads((jobs_path or logs/'jobs.json').read_bytes())
    gpu = json.loads((logs/'gpu-window.json').read_bytes())
    gpu = gpu.get('candidate', gpu)
    audit = json.loads((logs/'direct-audit.json').read_bytes())['files']['cdc']
    build = json.loads((logs/'gpu-build.json').read_bytes())
    raw = closed_raw(run/'handset-cdc/cdc.raw')
    digest = sha256(raw).hexdigest()
    if (raw.count(overlap.BOOT_LEASE) != 1 or saved['run'] != run.name
            or any(obj['sha256'] != digest for obj in (saved, gpu, audit))
            or audit['bytes'] != len(raw) or not audit['receipt_checked'] or audit['faults'] or audit['incomplete']
            or build['metal_profile'] != 'mainline' or build['target'] != 'arm64e-apple-ios27.0'
            or saved['job_phases'] is not build.get('job_phases', False)):
        raise ValueError('Expected matching producer jobs and closed 24A446 mainline capture')
    if clock:
        ipc = True
        if (build.get('ca_clock') is not True or build.get('ca_format') != 2 or
                saved != jobs.report(run)):
            raise ValueError('Expected paired timer and v2 IPC records with verified role peaks')
    if ipc and (build.get('ca_messages') is not True or build.get('runnable') is not True):
        raise ValueError('Expected a paired CA message timing build')
    data = fps.timeline_console(raw)
    if ipc:
        from nx769j_display_ipc import strip_short_echoes
        data, echoes = strip_short_echoes(data)
    result = measure(data, saved, gpu, ipc=ipc, clock=clock)
    if ipc:
        result['short_timing_echoes'] = echoes
    if ipc and any(row['ipc'].get('version', 1) != build.get('ca_format', 1) for row in result['gestures']):
        raise ValueError('Inconsistent IPC receipt version')
    return dict(run=run.name, sha256=digest, ids=saved['ids'], **result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--jobs', type=Path, help='Existing producer report, defaults to RUN/logs/jobs.json')
    parser.add_argument('--ipc', action='store_true', help='Require and join the optional CA timing windows')
    parser.add_argument('--clock', action='store_true', help='Join critical timer delivery and v2 IPC timing')
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.run, args.jobs, ipc=args.ipc, clock=args.clock), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))
