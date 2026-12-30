#!/usr/bin/env python3
"""Join one Resident capture's contact, latch, power and post-touch records.

The 8 ms sleep model describes poll intervals, never measured GPU residency.
The optional gesture log supplies action names only. The device supplies time.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median

if __package__:
    from . import nx769j_gpu_window as window
else:
    import nx769j_gpu_window as window

fps = window.fps
ARMED = re.compile(rb'NX769J GPU resident vote armed floor=1/1 render=6/3 touch=(?:11|0) poll_ms=(\d{1,4})(?=[\r\n])')
TAIL = re.compile(rb'NX769J GTAIL id=(\d{1,10}) us=(\d{1,20}) ms=(\d{1,10}) '
                  rb'polls=(\d{1,10}) exit=(0|1|6|11)(?=[\r\n])')
TIMED = re.compile(rb'(?m)^\[ *(\d{1,12})\.(\d{6})\]: NX769J '
                   rb'(FAN (?:demand |auto (?:on |off |hall ))|resident TSENS |GPU resident vote n=)'
                   rb'([^\r\n]{1,240})(?=[\r\n])')
EVENTS = {
    b'FAN demand ': ('demand', rb'hot=(?P<peak_dC>\d+) sample=(?P<fresh>[01]) mv=(?P<mv>\d+) us=(?P<sample_us>\d+)'),
    b'FAN auto on ': ('on', rb'peak_dC=(?P<peak_dC>\d+) mv=(?P<mv>\d+) level=3'),
    b'FAN auto off ': ('off', rb'reason=\w+ peak_dC=-?\d+ restored=(?P<restored>[01]) expired=(?P<expired>[01]) failure=[0-9a-f]+'),
    b'FAN auto hall ': ('hall', rb'fall=\d+ rise=\d+ elapsed_us=(?P<elapsed_us>\d+) gap_us=\d+ rpm_est=(?P<rpm>\d+) '
                        rb'breaks=\d+ skipped_us=\d+ periods=\d+ covered_us=\d+ collisions=\d+'),
    b'resident TSENS ': ('temperature', rb'peak_dC=(?P<peak_dC>-?\d+) valid=(?P<valid>[01]) trip=(?P<trip>[01]) retries=\d+'),
    b'GPU resident vote n=': ('vote', rb'(?P<n>\d+) level=(?P<level>\d+) mhz=(?P<mhz>\d+) bw=(?P<bw>\d+) '
                              rb'rc=(?P<rc>\d+) error=(?P<error>[0-9a-f]+) peak_dC=(?P<peak_dC>-?\d+) '
                              rb'mv=(?P<mv>\d+) ack=(?P<ack>\d+) fallback=(?P<fallback>\d+)'),
}


def evidence(data, lo, hi, diag):
    """Keep only timestamped observations. A power sample does not imply a grant."""
    rows = []
    for match in TIMED.finditer(data):
        t = int(match[1]) * 1000000 + int(match[2])
        kind, pattern = EVENTS[match[3]]
        values = re.fullmatch(pattern, match[4])
        if not values or any(len(v) > 20 for v in values.groups()):
            diag['invalid_' + kind] += 1
            continue
        rows.append(dict(us=t, kind=kind, **{k: int(v, 16 if k == 'error' else 10)
                                            for k, v in values.groupdict().items()}))
    rows.extend(dict(us=v['us'], kind='sid7', mv=v['mv']) for v in window._supply(data)
                if v['source'] == 'periodic')
    rows.sort(key=lambda r: r['us'])
    before = [r for r in rows if r['us'] < lo and r['kind'] in ('off', 'on')]
    return before[-1:] + [r for r in rows if lo <= r['us'] <= hi]


def exposure(vote, period, up):
    """Conditional bounds require one complete sleep between policy polls."""
    if not vote:
        return None
    total, ms = vote['samples'], vote['duration_ms']
    fan = vote.get('fan_wait')
    counts = dict(floor=vote['floor'], supply=vote['supply'], fan_wait=fan,
                  other_supply=None if fan is None else vote['supply'] - fan)
    result = {}
    for key, k in counts.items():
        if k is None:
            continue
        item = dict(polls=k, share_pct=round(100 * k / total, 3))
        if period and period * total < ms + 1:
            # GV truncates elapsed milliseconds. The entire post-lift
            # portion could contain blocked polls, in any order.
            lower = period * k
            upper = ms + 1 - (total - k) * period if k else 0
            post = max(0, vote['start_us'] + 1000 * (ms + 1) - up) / 1000
            item.update(model_min_ms=lower, model_max_ms=upper,
                        model_in_contact_min_ms=round(max(0, lower - post), 3))
        result[key] = item
    return result


def tail_record(row, vote, stop, diag):
    if not row:
        return None
    start, duration, count, exit_level = row
    if (not vote or not vote['touch'] or not count or count > fps.U32 or
            start + 1000 * duration > min(stop, fps.U64) or
            not 0 <= start - vote['start_us'] - 1000 * vote['duration_ms'] <= 1000):
        diag['unmatched_gtail'] += 1
        return None
    return dict(start_us=start, duration_ms=duration, polls=count, exit_level=exit_level)


def middle(values):
    return round(median(values), 3) if values else None


def phase(rows, latches, start, stop, clocks, hz):
    """Count a swap only when its endpoints are wholly inside the phase."""
    inside = [r for r in rows if start <= r[2] <= r[3] <= r[4] < stop]
    spans, gaps, cp, beats = [], [], [], []
    completed = [latches[r[4]] for r in inside if latches.get(r[4]) and
                 r[4] <= latches[r[4]].us < stop]
    for a, b in zip(inside, inside[1:]):
        if (b[1] - a[1]) & fps.U32 != 1 or b[2] < a[4]:
            continue
        gaps.append(b[2] - a[4])
        spans.append(b[3] - b[2])
        if (clocks['cp_qualified'] and a[2] <= a[5] <= a[3] and b[2] <= b[5] <= b[3] and
                a[6] > 0 and b[6] == a[6] + 1 and 0 < b[7] - a[7] <= 192000000):
            cp.append((b[7] - a[7]) * 5 / 96)
    for a, b in zip(completed, completed[1:]):
        steps = (b.frame - a.frame) & fps.U32
        dt = b.us - a.us
        if (clocks['panel_verified'] and (b.n - a.n) & fps.U32 == 1 and steps and dt > 0 and
                abs(steps * 1000000 / hz - dt) <= 1000000 / hz + dt * .01):
            beats.append(steps)
    return dict(swaps=len(inside), latched=len(completed), intervals=len(beats), beats=sum(beats),
                confirmed_fps=round(hz * len(beats) / sum(beats), 3) if beats else None,
                adjacent_swaps=len(spans), median_swap_us=middle(spans), median_prebegin_us=middle(gaps),
                max_prebegin_us=max(gaps, default=None), paired_cp=len(cp), median_cp_us=middle(cp))


def analyze(raw, ids, steps=()):
    if raw.count(window.BOOT_LEASE) > 1:
        raise ValueError('Expected one boot')
    data = fps.timeline_console(raw)
    report = window.analyze(data, ids, hz=120)
    diag = Counter()
    periods = set(map(int, ARMED.findall(data)))
    period = next(iter(periods)) if len(periods) == 1 and 0 not in periods else None
    tails = window._extra(data, TAIL, 'gtail', diag)
    points, records = fps._records(data, -1, Counter())
    contacts = {i: stop for i, _, _, _, stop in fps._contacts(points, Counter())}
    clients, latches, names = {}, {}, {}
    for r in records:
        if r.swap:
            window._put(latches, r.swap, r, diag, 'enqueue')
    for match in window.pacing.BEGIN.finditer(data):
        row = tuple(map(int, match.groups()))
        if max(row[:2]) <= fps.U32 and max(row[2:]) <= fps.U64:
            window._put(clients, (row[0], row[4]), row, diag, 'swap')
    for step in steps:
        if step.get('event') == 'end' and step.get('step') in ('up', 'close', 'home', 'left', 'right', 'tap'):
            window._put(names, step.get('id'), (step['step'], step.get('us')), diag, 'action')
    events = evidence(data, report['gestures'][0]['down_us'] - 6500000,
                      report['gestures'][-1]['up_us'] + 2000000, diag)
    summaries = []
    for g in report['gestures']:
        ident, down, up = g['id'], g['down_us'], g['up_us']
        stop = contacts[ident]
        action = names.get(ident)
        name = action[0] if action and isinstance(action[1], int) and up <= action[1] <= up + 5000 else None
        votes = g.get('vote_polls')
        tail = tail_record(tails.get(ident), votes, stop, diag)
        rows = sorted((v for (i, _), v in clients.items() if i == ident and v and
                       0 < v[2] <= v[3] <= v[4]), key=lambda r: r[4])
        first = next((r for r in rows if down <= r[4] < stop and latches.get(r[4]) and
                      r[4] <= latches[r[4]].us < stop), None)
        split = None
        if first:
            latched = latches[first[4]].us
            split = dict(swap=first[1], down_to_begin_us=first[2] - down,
                         begin_to_end_us=first[3] - first[2], end_to_enqueue_us=first[4] - first[3],
                         enqueue_to_latch_us=latched - first[4], down_to_latch_us=latched - down,
                         after_lift=latched > up)
        ranges = [('contact', down, up), ('release_180', up, up + 180000),
                  ('animation_180_650', up + 180000, up + 650000)]
        if tail:
            ranges.append(('continued_vote', tail['start_us'], tail['start_us'] + tail['duration_ms'] * 1000))
        phases = {key: phase(rows, latches, lo, min(hi, stop), report['clocks'], 120)
                  for key, lo, hi in ranges if lo < stop}
        summaries.append(dict(id=ident, action=name, down_us=down, up_us=up, moves=g['points'] - 2,
                              moving_fps=g['confirmed_fps'] if report['clocks']['panel_verified'] else None,
                              moving_intervals=g['intervals'], first_matching_swap=split, phases=phases,
                              prebegin=g['prebegin'], methods=g['methods'], votes=votes,
                              exposure=exposure(votes, period, up), clock=g['clock_audit'], tail=tail))
    return dict(sha256=sha256(raw).hexdigest(), clocks=report['clocks'], poll_ms=period,
                model='Each poll interval assumed at least poll_ms. Bounds describe sampled decisions only.',
                gestures=summaries, events=events, diagnostics=dict(diag),
                source_diagnostics=report['diagnostics'], window_diagnostics=report['window_diagnostics'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', type=Path)
    cli.add_argument('--ids', nargs='+', type=int, required=True)
    cli.add_argument('--gestures', type=Path)
    args = cli.parse_args()
    try:
        plan = [json.loads(line) for line in args.gestures.read_bytes().splitlines()] if args.gestures else []
        print(json.dumps(analyze(args.capture.read_bytes(), args.ids, plan), indent=2))
    except (ValueError, OSError) as error:
        cli.error(str(error))
