#!/usr/bin/env python3
"""Measure adjacent DIRECT stages in a closed 24A446 Home gesture capture.

SweetFramebuffer releases the input between TL d posted and the TL b
log prefix. The positive tails to the next Begin give upper and lower
bounds in boot microseconds. They overlap the confirmation tail. GAP
samples one successful SwapEnd edge per qualifying window. Sampled
M4/M21 intersections describe wall time only.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path

from nx769j_cdc_boot import BOOT_LEASE
from nx769j_display_pacing import BEGIN
from nx769j_display_rate import paired_panel
from nx769j_display_response import _one_job
from nx769j_display_widget_trace import closed_raw
import nx769j_gpu_window as window
from nx769j_swap_timing import WAIT, Wait, collect, wait_overlap
import nx769j_ui_fps as fps


STAGES = ('before_begin', 'in_swap', 'end_to_enqueue', 'worker_dispatch',
          'producer_and_lease', 'conversion', 'reply_to_post', 'post_to_confirmation')
HZ = 120


def _detail(row, details):
    stamps = details.get(row.n)
    if not stamps or row.copy:
        raise ValueError('Missing or conflicting DIRECT detail')
    enter, prepared, reply, post = stamps
    if (not 0 < row.swap <= enter <= prepared <= reply <= post <= row.us
            or abs(prepared - enter - row.fence) > 1 or abs(reply - prepared - row.gpu) > 1):
        raise ValueError('Inconsistent DIRECT timestamps')
    return stamps


def _pair(ident, a, b, details, clients):
    periods = (b.frame - a.frame) & fps.U32
    elapsed = b.us - a.us
    if ((b.n - a.n) & fps.U32 != 1 or fps.U32 in (a.frame, b.frame)
            or not 0 < periods < 1 << 31 or elapsed <= 0 or a.swap >= b.swap
            or abs(periods * 1_000_000 / HZ - elapsed) > 1_000_000 / HZ + elapsed * .01):
        raise ValueError('Discontinuous DIRECT pair')
    previous_post = _detail(a, details)[-1]
    enter, prepared, reply, post = _detail(b, details)
    client = clients.get((ident, b.swap))
    if not client:
        raise ValueError('Missing or conflicting SwapBegin')
    _, swap, begin, end, *_ = client
    if not 0 < begin <= end <= b.swap or post < a.us or enter < previous_post:
        raise ValueError('Invalid swap or overlapping DIRECT posts')

    # The next producer can start while the prior post is still pending.
    # Only account for the part of each stage between the two observations.
    times = [a.us, begin, end, b.swap, enter, prepared, reply, post, b.us]
    clipped = [max(t, a.us) for t in times]
    spans = {key: y - x for key, x, y in zip(STAGES, clipped, clipped[1:])}
    return dict(id=ident, n=b.n, swap=swap, periods=periods, elapsed_us=elapsed,
                enqueue_interval_us=b.swap - a.swap, enqueue_to_begin_us=begin - a.swap,
                begin_to_end_us=end - begin, begin_before_post=begin < previous_post,
                begin_before_confirmation=begin < a.us, enqueue_before_confirmation=b.swap < a.us,
                prepared_before_confirmation=prepared < a.us, reply_lead_us=max(0, a.us - reply),
                reply_to_post_us=post - reply, between_confirmations_us=spans)


def summarize(pairs):
    if not pairs:
        raise ValueError('No moving DIRECT intervals')
    periods = sum(p['periods'] for p in pairs)
    spans = {s: sum(p['between_confirmations_us'][s] for p in pairs) for s in STAGES}
    return dict(intervals=len(pairs), panel_periods=periods,
                confirmed_fps=round(len(pairs) * HZ / periods, 3),
                enqueue_fps=round(len(pairs) * 1e6 / sum(p['enqueue_interval_us'] for p in pairs), 3),
                enqueue_over_period=sum(p['enqueue_interval_us'] * HZ > 1e6 for p in pairs),
                in_swap_over_period=sum(p['begin_to_end_us'] * HZ > 1e6 for p in pairs),
                long_intervals=sum(p['periods'] >= 3 for p in pairs),
                long_with_prebegin_over_period=sum(p['periods'] >= 3 and
                    p['enqueue_to_begin_us'] * HZ > 1e6 for p in pairs),
                begin_before_previous_post=sum(p['begin_before_post'] for p in pairs),
                before_previous_confirmation=dict(
                    begin=sum(p['begin_before_confirmation'] for p in pairs),
                    enqueue=sum(p['enqueue_before_confirmation'] for p in pairs),
                    prepared=sum(p['prepared_before_confirmation'] for p in pairs),
                    reply=sum(p['reply_lead_us'] > 0 for p in pairs)),
                max_reply_lead_us=max(p['reply_lead_us'] for p in pairs),
                max_reply_to_post_us=max(p['reply_to_post_us'] for p in pairs),
                elapsed_us=sum(p['elapsed_us'] for p in pairs), between_confirmations_us=spans)


def _client_records(data):
    """Require a unique queued client and use only its own log prefix."""
    by_time, printed, sources, swaps = {}, {}, {}, set()
    missing = data.count(b'NX769J TL b ')
    for match in BEGIN.finditer(data):
        missing -= 1
        row = tuple(map(int, match.groups()))
        q = row[4]
        source = match[0].partition(b' src=')[2]
        if (not row[0] or max(row[:2]) > fps.U32 or max(row[2:]) > fps.U64
                or (source and int(source) > fps.U32)):
            raise ValueError('Invalid client record')
        if q in by_time:
            if by_time[q] != row or sources[q] != source:
                raise ValueError('Conflicting client record')
        else:
            if row[:2] in swaps or (by_time and q <= next(reversed(by_time))):
                raise ValueError('Ambiguous or disordered client record')
            swaps.add(row[:2])
            by_time[q], sources[q] = row, source
        line = data.rfind(b'\n', 0, match.start()) + 1
        stamp = window.PREFIX.fullmatch(data[line:match.start()])
        if stamp:
            us = int(stamp[1])*1_000_000 + int(stamp[2])
            if printed.setdefault(q, us) != us:
                printed[q] = None
    if missing:
        raise ValueError('Malformed client record')
    clients = {(r[0], q): r for q, r in by_time.items()}
    preceding = {cur[4]: prev for prev, cur in pairwise(by_time.values())}
    return clients, preceding, printed


def _front_records(data, contacts, clients, by_enqueue):
    diag = Counter()
    gm = window._methods(data, diag)
    frees = window._extra(data, window.M4, 'm4', diag)
    submits = window._extra(data, window.M21, 'm21', diag)
    gaps = window._extra(data, window.GAP, 'gap', diag)
    diag['gap_malformed'] += data.count(b'NX769J GAP ') - data.count(b'NX769J GAP id=')
    runtime = window._cpu_records(data, diag)
    clocks = window._clocks(data, HZ)
    # Surface gaps in the original console even when counter deltas are
    # available over a shorter span. They never supply a TL b clock.
    for kind in window.COUNTERS:
        window._snapshots(data, kind, diag)
    conflicts = []
    records = collect(data, 'w', WAIT, lambda v: v[:3], lambda v: Wait(*v).valid(), diag, conflicts)
    waits = [Wait(*v) for v in records.values() if v]
    diag['wait_conflicts'] = len(conflicts)
    diag['malformed_waits'] = diag.pop('malformed_w')
    observed = {}
    for ident, start, end, moves, stop in contacts:
        methods = window._method_group(gm, ident, start, end, stop, diag)
        submit = window._slow_submit(ident, submits.get(ident), methods, clients, diag)
        free = window._slow_free(frees.get(ident), methods, submit, diag)
        sample, _ = window._prebegin(ident, start, end, moves, clients, by_enqueue,
                                     gaps.get(ident), methods, diag, HZ)
        caller = sample['caller']
        if caller:
            # These completed calls must fit within the same compositor GM.
            # Each separately rounded sum can lose a fraction of a us.
            owner = methods['compositor']
            if (caller['calls'] > sum(owner[k]['count'] for k in window.KINDS)
                    or caller['wait_us'] > owner['wait']['sum_us']
                    or caller['obj_us'] > owner['mapping']['sum_us'] + owner['buffer_lifetime']['sum_us'] + 1
                    or caller['submit_us'] > owner['submit']['sum_us'] + owner['conversion_submit']['sum_us'] + 1):
                diag['gap_exceeds_methods'] += 1
                caller = None
        if ident not in gaps:
            status = 'malformed' if f'NX769J GAP id={ident} '.encode() in data else 'absent'
        else:
            status = 'conflict' if gaps[ident] is None else 'unmatched'
        observed[ident] = dict(method4=free, method21=submit, caller=caller, gap_status=status,
                               runtime=window._edge_runtime(runtime, ident, methods, clients, caller, diag),
                               waits=[w for w in waits if w.gesture == ident],
                               dropped=methods['dropped'] if methods else None)
    return observed, clocks['cp_qualified'], diag


def _late_pair(pair, a, b, details, clients, preceding, printed, start, moves, sampled, cp_ok):
    """One long moving interval whose previous enqueue precedes Begin by over one beat."""
    ident = pair['id']
    current = clients[ident, b.swap]
    begin = current[2]
    previous = preceding.get(b.swap)
    previous_post = details[a.n][-1]
    # The same serialized copy worker prints after release and before
    # entering the next frame. Begin itself can precede this print.
    if not previous:
        status = 'missing_client'
    elif previous[4] != a.swap or (current[1]-previous[1]) & fps.U32 != 1:
        status = 'nonadjacent_swap'
    elif previous[0] != ident and a.swap >= start:
        status = 'wrong_contact'
    elif not 0 < previous[2] <= previous[3] <= a.swap:
        status = 'invalid_client_clock'
    else:
        status = 'ok'
    adjacent = status == 'ok'
    if adjacent:
        if a.swap not in printed:
            status = 'untimed_only'
        elif printed[a.swap] is None:
            status = 'clock_conflict'
        elif not previous_post <= printed[a.swap] <= details[b.n][0]:
            status = 'clock_out_of_range'
    printed_at = printed[a.swap] if status == 'ok' else None
    after = max(0, begin-a.us)
    next_moves = moves[bisect_right(moves, a.us):bisect_right(moves, begin)]
    free, submit, caller = sampled['method4'], sampled['method21'], sampled['caller']
    if caller and caller['swap'] == current[1] and adjacent and a.swap >= start:
        # GAP starts at the successful SwapEnd edge, after enqueue. It
        # describes the previous caller, which may differ from this one.
        caller = dict(caller, enqueue_to_edge_estimate_us=begin-a.swap-caller['gap_us'])
    else:
        caller = None

    def overlap(left, right):
        return max(0, min(begin, right)-max(a.us, left))

    peaks = {k: v['peak'] for k, v in (sampled['runtime'] or {}).items()
             if v['peak']['swap'] == current[1] and (k != 'gap' or adjacent)}
    return dict(id=ident, n=b.n, swap=current[1], previous_swap=previous[1] if adjacent else None,
                crosses_down=a.swap < start, previous_enqueue_us=a.swap,
                previous_post_us=previous_post, previous_retirement_log_us=printed_at,
                retirement_status=status, previous_confirmation_us=a.us, begin_us=begin,
                enqueue_to_begin_us=begin-a.swap,
                after_post_us=max(0, begin-previous_post) if printed_at is not None else None,
                after_retirement_log_us=max(0, begin-printed_at) if printed_at is not None else None,
                in_contact_after_log_us=max(0, begin-max(start, printed_at)) if printed_at is not None else None,
                after_confirmation_us=after, moves_after_confirmation=len(next_moves),
                last_move_to_begin_us=begin-next_moves[-1] if next_moves else None,
                wait_after_confirmation=wait_overlap(sampled['waits'], a.us, begin) if after else None,
                next_one_job_cp_us=_one_job(previous, current) if adjacent and cp_ok else None,
                next_observation_inside_swap=bool(current[2] <= current[5] <= current[3]),
                m4_span_overlap_us=overlap(free['take_us'], free['give_us']) if free else None,
                m4_retire_us=free['retire_sleep_us'] if free else None,
                m21_call_overlap_us=overlap(submit['start_us'], submit['end_us']) if submit else None,
                dropped_methods=sampled['dropped'], previous_caller=caller,
                **({'runtime_peaks': peaks} if peaks else {}))


def _gap_summary(rows, sampled):
    # A peak can fall outside the selected late intervals. Missing or
    # ambiguous observations must never count as zero calls or zero CPU.
    matched = {r['id']: r['previous_caller'] for r in rows if r['previous_caller']}
    status = []
    for ident, group in sampled.items():
        code = group['gap_status']
        if ident in matched:
            gap = matched[ident]
            code = 'matched_with_drops' if gap['dropped_methods'] or gap['dropped_edges'] else 'matched'
        elif group['caller']:
            code = 'outside_selection'
        status.append(dict(id=ident, status=code, swap=group['caller']['swap'] if group['caller'] else None))

    def totals(values):
        values = list(values)
        if not values:
            return None
        return dict(samples=len(values), cpu_available=sum(g['cpu_us'] is not None for g in values),
                    **{k: sum(g[k] for g in values) for k in ('gap_us', 'calls', 'busy', 'probes')})

    clean = (g for g in matched.values() if not g['dropped_methods'] and not g['dropped_edges'])
    return dict(windows=status, reported=totals(matched.values()), without_drops=totals(clean))


def _late_summary(rows, sampled, diag):
    def coverage(field):
        selected = [row[field] for row in rows if row[field] is not None]
        return dict(samples=len(selected), us=sum(selected) if selected else None)

    # Each method marker covers at most one peak in a gesture. Intersections
    # are with the tail after the previous confirmation. They may overlap.
    waits = [w for group in sampled.values() for w in group['waits']]
    return dict(count=len(rows), crosses_down=sum(r['crosses_down'] for r in rows),
                enqueue_to_begin_us=sum(r['enqueue_to_begin_us'] for r in rows),
                retirement_status=dict(Counter(r['retirement_status'] for r in rows)),
                after_post=coverage('after_post_us'),
                after_retirement_log=coverage('after_retirement_log_us'),
                in_contact_after_log=coverage('in_contact_after_log_us'),
                after_retirement_log_over_period=sum((r['after_retirement_log_us'] or 0)*HZ > 1e6 for r in rows),
                after_confirmation_us=sum(r['after_confirmation_us'] for r in rows),
                after_confirmation_over_period=sum(r['after_confirmation_us']*HZ > 1e6 for r in rows),
                with_move_after_confirmation=sum(bool(r['moves_after_confirmation']) for r in rows),
                m4_span_overlap=coverage('m4_span_overlap_us'),
                m21_call_overlap=coverage('m21_call_overlap_us'),
                observed_m4_windows=sum(bool(r['method4']) for r in sampled.values()),
                observed_m21_windows=sum(bool(r['method21']) for r in sampled.values()),
                gap=_gap_summary(rows, sampled),
                swap_wait_records=len(waits), blocking_wait_records=sum(w.blocked for w in waits),
                failed_wait_records=sum(not w.ok for w in waits),
                windows_missing_methods=[k for k, v in sampled.items() if v['dropped'] is None],
                windows_with_drops=[k for k, v in sampled.items() if v['dropped']],
                diagnostics=dict(diag), intervals=rows)


def measure(data, ids):
    if (not ids or any(type(i) is not int or not 0 < i <= fps.U32 for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Expected unique positive contact IDs')
    diag = Counter(malformed=data.count(b'NX769J TL p ') + data.count(b'NX769J TL l '))
    points, rows = fps._records(data, -1, diag)
    contacts = [c for c in fps._contacts(points, diag) if c[0] in ids]
    if [c[0] for c in contacts] != ids or any(v for k, v in diag.items() if k != 'echoes'):
        raise ValueError('Missing, disordered or damaged contact or latch')
    details = fps.timeline_details(data)
    if data.count(b'NX769J TL d ') != sum(1 for _ in fps.DETAIL.finditer(data)):
        raise ValueError('Malformed DIRECT detail')
    clients, preceding, printed = _client_records(data)
    by_enqueue = {r.swap: r for r in rows if r.swap}
    if len(by_enqueue) != sum(bool(r.swap) for r in rows):
        raise ValueError('Ambiguous DIRECT enqueue')
    sampled, cp_ok, window_diag = _front_records(data, contacts, clients, by_enqueue)

    pairs, gestures, late = [], [], []
    for ident, start, stop, moves, _ in contacts:
        group = [r for r in rows if start <= r.us <= stop]
        selected = []
        for a, b in zip(group, group[1:]):
            if bisect_right(moves, a.us) >= bisect_right(moves, b.us):
                continue
            item = _pair(ident, a, b, details, clients)
            selected.append(item)
            if item['periods'] >= 3 and item['enqueue_to_begin_us']*HZ > 1e6:
                late.append(_late_pair(item, a, b, details, clients, preceding,
                                       printed, start, moves, sampled[ident], cp_ok))
        gestures.append(dict(id=ident, down_us=start, up_us=stop, **summarize(selected)))
        pairs.extend(selected)
    return dict(moving=summarize(pairs), gestures=gestures,
                long_prebegin=_late_summary(late, sampled, window_diag),
                long_intervals=[p for p in pairs if p['periods'] >= 3])


def from_run(run):
    raw = closed_raw(run / 'handset-cdc' / 'cdc.raw')
    sha = sha256(raw).hexdigest()
    direct = json.loads((run / 'logs/direct-audit.json').read_bytes())['files']['cdc']
    gpu = json.loads((run / 'logs/gpu-window.json').read_bytes())
    gpu = gpu.get('candidate', gpu)
    if (direct['sha256'] != sha or direct['bytes'] != len(raw) or gpu['sha256'] != sha
            or direct['faults'] or direct['incomplete'] or not direct['receipt_checked']):
        raise ValueError('Expected matching closed main capture and clean main audit')
    data = fps.timeline_console(raw)
    if (raw.count(BOOT_LEASE) != 1 or gpu['hz'] != HZ or not gpu['clocks']['panel_verified']
            or not (paired_panel(data) or {}).get('verified_120')):
        raise ValueError('Expected one 24A446 boot and measured 120 Hz panel')
    result = measure(data, gpu['ids'])
    for new, old in zip(result['gestures'], gpu['gestures'], strict=True):
        if (any(new[key] != old[key] for key in ('id', 'down_us', 'up_us', 'intervals'))
                or new['panel_periods'] != old['panel_beats']):
            raise ValueError('Interval set differs from the saved GPU window')
    return dict(sha256=sha, panel_hz=HZ, **result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    try:
        print(json.dumps(from_run(parser.parse_args().run), indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
