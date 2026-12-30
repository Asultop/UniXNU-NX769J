#!/usr/bin/env python3
"""Compare Resident DIRECT enqueue intervals with verified hardware intervals."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import statistics

import nx769j_ui_fps as fps

BEGIN = re.compile(rb'NX769J TL b id=(\d{1,10}) swap=(\d{1,10}) begin=(\d{1,20}) '
                   rb'end=(\d{1,20}) q=(\d{1,20}) observed=(\d{1,20}) jobs=(\d{1,20}) '
                   rb'cp=(\d{1,20})(?: src=\d{1,10})?(?=[\r\n])')
VOTES = re.compile(rb'NX769J GV id=(\d{1,10}) us=(\d{1,20}) ms=(\d{1,20}) '
                   rb'ack=(\d{1,10})/(\d{1,10})/(\d{1,10}) retry=(\d{1,10}) '
                   rb'invalid=(\d{1,10}) beat=(\d{1,10}) supply=(\d{1,10}) '
                   rb'defer=(\d{1,10})(?: fan=(\d{1,10}))?(?=[\r\n])')


def vote_polls(data, diag):
    windows = {}
    diag['malformed_votes'] = data.count(b'NX769J GV id=')
    for match in VOTES.finditer(data):
        ident, start, duration, *counts = map(int, match.groups()[:-1])
        fan = int(match[12]) if match[12] is not None else None
        low, render, touch, retries, invalid, beat, supply, deferred = counts
        total = low + render + touch
        if (not start or not total or ident > fps.U32 or max(counts) > fps.U32 or
                start + duration * 1000 > fps.U64 or invalid + beat + supply > total
                or max(retries, deferred) > total or (fan is not None and fan > supply)):
            continue
        diag['malformed_votes'] -= 1
        if not ident:
            continue
        item = dict(start_us=start, duration_ms=duration, samples=total,
                    floor=low, render=render, touch=touch, retries=retries,
                    invalid=invalid, heartbeat=beat, supply=supply, deferred=deferred)
        if fan is not None:
            item['fan_wait'] = fan
        if windows.setdefault(ident, item) != item:
            windows[ident] = None
            diag['conflicting_votes'] += 1
    return windows


def summaries(intervals, hz):
    fields = defaultdict(list)
    count, ticks = len(intervals), 0
    late, misses, before, costs = 0, 0, 0, 0
    for previous, row, beats, detail, client, prior in intervals:
        ticks += beats
        dt = row.swap - previous.swap
        fields['enqueue_interval'].append(dt)
        fields['enqueue_to_confirmation'].append(row.us - row.swap)
        fields['producer_check'].append(row.fence)
        fields['conversion'].append(row.gpu)
        fields['enqueue_relative_to_previous_confirmation'].append(row.swap - previous.us)
        late += dt * hz > 1000000
        before += 0 < previous.us - row.swap <= 100
        misses += fps.missed_beats(previous, row, beats, 1e6 / hz)['validation']
        if detail is not None:
            first, ready, done, posted = detail
            if (row.swap <= first <= ready <= done <= posted <= row.us and
                    abs(ready - first - row.fence) <= 1 and abs(done - ready - row.gpu) <= 1):
                fields['enqueue_to_worker'].append(first - row.swap)
                fields['reply_to_post'].append(posted - done)
                fields['post_to_confirmation'].append(row.us - posted)
                costs += 1
        if client is not None:
            _, _, begin, end, queued, *_ = client
            if end and begin <= end <= queued:
                fields['swap_end_to_enqueue'].append(queued - end)
                if begin:
                    fields['swap_begin_to_end'].append(end - begin)
                    _, _, _, _, _, observed, jobs, cp = client
                    # Consecutive snapshots with one new retirement. CP covers
                    # device work and can overlap both CPU and display work.
                    if (prior and 0 < prior[5] <= prior[3] <= previous.swap and
                            prior[5] < observed and begin <= observed <= end and
                            jobs == prior[6] + 1 and 0 < cp - prior[7] <= 192000000):
                        fields['one_job_cp'].append(round((cp - prior[7]) * 5 / 96, 3))
                        fields['retirement_to_enqueue'].append(queued - observed)
    enqueue_time = sum(fields['enqueue_interval'])
    summary = {}
    for key, values in fields.items():
        if values:
            summary[key] = dict(samples=len(values), min=min(values), median=statistics.median(values),
                                mean=round(statistics.mean(values), 3), p95=fps._quantile(sorted(values), .95),
                                max=max(values))
    return dict(intervals=count, panel_beats=ticks, missed=ticks-count,
                enqueue_fps=round(count*1e6/enqueue_time, 3) if enqueue_time else None,
                confirmed_fps=round(count*hz/ticks, 3) if ticks else None,
                enqueue_gaps_over_period=late, estimated_misses_before_enqueue=misses,
                previous_confirmation_within_100us_of_enqueue=before, valid_details=costs, us=summary)


def analyze(blob, ids=None, hz=120):
    if hz not in (60, 120):
        raise ValueError('Expected a qualified 60 or 120 Hz mode')
    data = fps.timeline_console(blob)
    diag = Counter(malformed=data.count(b'NX769J TL p ') + data.count(b'NX769J TL l '),
                   malformed_begin=data.count(b'NX769J TL b '))
    points, rows = fps._records(data, -1, diag)
    details = fps.timeline_details(data)
    votes = vote_polls(data, diag)
    clients = {}
    for match in BEGIN.finditer(data):
        value = tuple(map(int, match.groups()))
        if max(value[:2]) > fps.U32 or max(value[2:]) > fps.U64:
            continue
        diag['malformed_begin'] -= 1
        key = value[0], value[4]
        if clients.setdefault(key, value) != value:
            clients[key] = None
            diag['conflicting_begin'] += 1
    times = [r.us for r in rows]
    selections, combined = [], []
    for finger, start, end, moves, _ in fps._contacts(points, diag):
        if ids and finger not in ids:
            continue
        # Keep the movement definition used by nx769j_ui_fps. Its first
        # interval can include an enqueue that predates contact. Measure
        # first response separately using the first new enqueue.
        group = rows[bisect_left(times, start):bisect_right(times, end)]
        first = next((r for r in group if r.swap >= start), None)
        intervals = []
        for a, b in zip(group, group[1:]):
            if bisect_right(moves, a.us) >= bisect_right(moves, b.us):
                continue
            beats = (b.frame - a.frame) & fps.U32
            elapsed = b.us - a.us
            if ((b.n - a.n) & fps.U32 != 1 or not beats or not elapsed or not 0 < a.swap < b.swap or
                    abs(beats*1e6/hz - elapsed) > 1e6/hz + elapsed*.01):
                diag['rejected_intervals'] += 1
                continue
            intervals.append((a, b, beats, details.get(b.n), clients.get((finger, b.swap)),
                              clients.get((finger, a.swap))))
        selections.append(dict(id=finger, down_to_new_enqueue_us=first.swap-start if first else None,
                               enqueue_to_first_confirmation_us=first.us-first.swap if first else None,
                               **summaries(intervals, hz)))
        combined.extend(intervals)
        window = votes.get(finger)
        if window:
            if start <= window['start_us'] <= end:
                selections[-1]['vote_polls'] = window
            else:
                diag['unmatched_votes'] += 1
    if ids and set(ids) != {r['id'] for r in selections}:
        raise ValueError('Requested gesture missing or incomplete')
    return dict(hz=hz, gestures=selections, moving=summaries(combined, hz), diagnostics=dict(diag))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--ids', nargs='+', type=int)
    parser.add_argument('--hz', choices=(60, 120), type=int, default=120)
    args = parser.parse_args()
    try:
        print(json.dumps(analyze(args.capture.read_bytes(), args.ids, args.hz), indent=2))
    except ValueError as error:
        parser.error(str(error))
