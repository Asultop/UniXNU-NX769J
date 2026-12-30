#!/usr/bin/env python3
"""Join critical Mach timer dispatches to a closed 24A446 GPU motion capture.

All relative times are in 19.2 MHz Mach ticks. Role 0 covers SpringBoard
and role 1 covers the registered backboardd presenter. Only whole shared
4 ms bins support an IPC overlap count. Neither the timer flags nor temporal
overlap identify a specific CA request, receiver, thread or wake source.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

import nx769j_display_ipc as messages
import nx769j_display_roles as roles
from nx769j_display_overlap import _client_records
import nx769j_gpu_window as gpu


STEP = messages.BIN_WIDTH
LIMIT = STEP * messages.BIN_COUNT
MS = 19200
ID = rb' id=(\d{1,10}) us=(\d{1,20}) v=1 '
NUM = rb'(\d{1,9})'
HEX = rb'([0-9a-f]{64})'
HEAD = re.compile(rb'NX769J CDT' + ID + rb'ticks=' + NUM + rb' start=' + NUM + rb' n=' + NUM
                  + rb' swap=(\d{1,10}) gap=' + NUM + b'/' + NUM)
ROW = re.compile(rb'NX769J CDE' + ID + rb'p=([01]) n=' + b'/'.join([NUM]*6)
                 + rb' timing=' + b'/'.join([NUM]*6) + rb' gap=' + b'/'.join([NUM]*7))
MASK = re.compile(rb'NX769J CDM' + ID + rb'p=([01]) a=' + HEX + b' d=' + HEX + b' f=' + HEX + b' l=' + HEX)
LINE = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?(NX769J CD[TEM] id=\d{1,10} [^\r\n]{1,480})\r?\n')


def check(ok):
    if not ok:
        raise ValueError('Invalid or incomplete Mach timer window')


def range_masks(lo, hi, count):
    full = part = 0
    for i in range(count):
        left, right = i*STEP, (i+1)*STEP
        if left >= lo and right <= hi:
            full |= 1 << i
        elif hi > lo and left < hi and right > lo:
            part |= 1 << i
    return full, part


def decode_role(row, mask, active, ticks, lo, hi, full, boundary):
    armed, due, fired, delayed = (int(x, 16) for x in mask.groups()[3:])
    values = list(map(int, row.groups()[3:]))
    pending, sent, busy, error, cancel, replaced = values[:6]
    immediate, overdue, early, late, peak, peak_at = values[6:12]
    ga, gd, gf, gs, gl, age, last = values[12:]
    starts = sum(values[:6])
    dispatched = sent + busy + error
    check(immediate <= starts and overdue <= pending and early + late <= dispatched)
    bins = (ticks + STEP-1)//STEP
    occupied = armed | due | fired | delayed
    check(not occupied >> bins and not occupied & ((1 << (active//STEP))-1) and not delayed & ~fired)
    for bits, count in ((armed, starts), (fired, dispatched), (delayed, late)):
        check(bool(bits) == bool(count) and bits.bit_count() <= count)
    # An early dispatch may have a deadline outside the window. Canceled
    # and replaced arms contribute no deadline, even if already overdue.
    check(due.bit_count() <= overdue + dispatched and bool(due or early) == bool(overdue + dispatched))
    check(due or not overdue and dispatched == early)
    if due or fired:
        check((armed & -armed) <= ((due | fired) & -(due | fired)))
    if not early and dispatched:
        check((fired & -fired) >= (due & -due))
    check(peak_at < ticks and peak <= peak_at and (not peak or fired >> (peak_at//STEP) & 1))
    check((not peak and not peak_at) or (peak and peak_at >= active+peak and due >> ((peak_at-peak)//STEP) & 1))
    check(bool(late) == (peak >= MS) and (not late or delayed >> (peak_at//STEP) & 1))
    check(ga <= starts and gd <= dispatched+overdue and gs <= min(gf, sent) and gf <= dispatched
          and gf-gs <= busy+error and gl <= min(gf, late) and gf-gl <= dispatched-late)
    check(age <= hi-lo and bool(age) == bool(gf) and last <= peak)
    check((not gf and not last) or (gf and fired >> ((hi-age)//STEP) & 1 and hi-age >= active+last))
    if last:
        check(due >> ((hi-age-last)//STEP) & 1)
    if last >= MS:
        check(gl and delayed >> ((hi-age)//STEP) & 1)
    for bits, inside in ((armed, ga), (due, gd), (fired, gf), (delayed, gl)):
        check((bits & full).bit_count() <= inside and (not inside or bits & (full | boundary)))
    return dict(n=starts, pending=pending, sent=sent, busy=busy, error=error, cancel=cancel,
                replaced=replaced, immediate=immediate, overdue=overdue, early=early,
                delayed=late, peak=peak, at=peak_at,
                masks=dict(armed=armed, due=due, fired=fired, delayed=delayed),
                gap=dict(arm=ga, due=gd, fire=gf, sent=gs, delayed=gl, last_age=age, last_lag=last))


def decode(data, ident, start, *, ticks=None, swap=None, begin=None, gap=None):
    """Check five records. Accept one identical console echo per record."""
    key = b' id=%d ' % ident
    lines = Counter(m[1] for m in LINE.finditer(data) if key in m[1])
    expected = sum(data.count(b'NX769J CD' + kind + key) for kind in (b'T', b'E', b'M'))
    check(0 < ident < 1 << 32 and 0 < start < 1 << 64 and len(lines) == 5
          and max(lines.values()) <= 2 and sum(lines.values()) == expected)
    records = {}
    for line in lines:
        match = HEAD.fullmatch(line) or ROW.fullmatch(line) or MASK.fullmatch(line)
        check(match and int(match[1]) == ident and int(match[2]) == start)
        label = (match.re, None if match.re is HEAD else int(match[3]))
        check(label not in records)
        records[label] = match
    _, _, duration, active, count, number, lo, hi = map(int, records[HEAD, None].groups())
    check(0 <= active < duration <= LIMIT and count <= 512 and number < 1 << 32)
    check((number == lo == hi == 0) or (number and active <= lo < hi < duration))
    if ticks is not None:
        check(duration == ticks)
    if swap is not None:
        check(number == swap)
    if begin is not None:
        check(number and 0 <= begin-start-hi*5//96 <= 1)
    if gap is not None:
        check(number and (hi-lo)*5//96 == gap)
    full, boundary = range_masks(lo, hi, (duration+STEP-1)//STEP)
    groups = {role: decode_role(records[ROW, role], records[MASK, role], active,
                                duration, lo, hi, full, boundary) for role in (0, 1)}
    check(sum(v['n'] for v in groups.values()) == count)
    return dict(version=1, id=ident, us=start, ticks=duration, active=active, n=count,
                swap=number, gap=(lo, hi), full=full, boundary=boundary, roles=groups)


def join_board(timer, window, ident):
    """Intersect the same role and same complete bin only."""
    check(window.get('version') == 2 and timer['id'] == ident
          and timer['us'] == window['start'] and timer['ticks'] == window['ticks'])
    full = timer['full']
    joined = {}
    for role, group in enumerate(window['groups']):
        masks = timer['roles'][role]['masks']
        touched = group[0]['touched'] | group[1]['touched']
        joined[role] = dict(full_bins=full.bit_count(), ipc_bins=(full & touched).bit_count(),
                            fired_bins=(full & masks['fired']).bit_count(),
                            both_bins=(full & touched & masks['fired']).bit_count(),
                            delayed_bins=(full & masks['delayed']).bit_count())
    return joined


def window_report(data, ident, gm, ipc, peak):
    """Join a verified jobs.json peak, even when it falls outside moving intervals."""
    start = gm['start_us']
    if gm['dropped'] or ipc.get('version') != 2:
        raise ValueError('Mach timer timing requires complete GPU methods and CAB v2')
    cab = messages.decode_bins(data, ident, start, gm['duration_ms'])
    if any(ipc.get(k) != v for k, v in cab.items()):
        raise ValueError('Mismatched IPC timing inputs')
    diag = Counter()
    cpu = gpu._cpu_records(data, diag)
    edge = {}
    for phase, name in enumerate(('gap', 'in_swap')):
        row = cpu.get((ident, phase))
        if not row or row[0] != start or row[-1] or diag['gcpu_malformed'] or diag['gcpu_conflicts']:
            raise ValueError('Missing or dropped timer GPU edges')
        edge[name] = dict(samples=sum(row[1:7]), dropped_edges=row[-1], peak=dict(wall_us=row[11]))
    clients = list(_client_records(data)[0].values())
    role = roles.pair(dict(id=ident, methods=gm, edge_runtime=edge), roles.rows(data), clients, {})
    ready = roles.ready_bound(roles.ready_records(data).get(ident), role, start)
    check((role is None) == (peak is None))
    begin = gap = None
    number = 0
    if role:
        check(all(peak[k] == role[k] for k in ('id', 'swap', 'gap_floor_us')))
        client = next(c for c in clients if c[:2] == (ident, role['swap']))
        hit = peak['interval']
        if hit is not None:
            check(tuple(hit[k] for k in ('id', 'swap', 'begin_us', 'end_entry_us', 'enqueue_us')) == client[:5])
        if ready and role['swap']:
            number, begin, gap = role['swap'], client[2], role['gap_floor_us']
    timer = decode(data, ident, start, ticks=cab['ticks'], swap=number, begin=begin, gap=gap)
    timer['begin_us'] = begin
    timer['gap_floor_us'] = gap
    timer['moving_peak'] = bool(number and peak['interval'] is not None)
    timer['overlap'] = join_board(timer, cab, ident) if number else None
    return timer


def report(run, jobs_path=None):
    """Reuse the motion reader's closed receipt, role, job and feature checks."""
    import nx769j_display_motion as motion
    result = motion.report(run, jobs_path, ipc=True, clock=True)
    return dict(run=result['run'], sha256=result['sha256'], ids=result['ids'],
                windows=[item['timer'] for item in result['gestures']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--jobs', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.run, args.jobs), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))
