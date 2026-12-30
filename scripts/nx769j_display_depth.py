#!/usr/bin/env python3
"""Audit posted source IDs, CA readback and first enqueue times in a closed DIRECT run."""
import argparse
from bisect import bisect_left
from collections import Counter, deque
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import NamedTuple

from nx769j_cdc_boot import BOOT_LEASE
import nx769j_display_direct_audit as direct
from nx769j_display_pacing import BEGIN
from nx769j_display_rate import paired_panel
from nx769j_display_widget_trace import closed_raw
import nx769j_ui_fps as fps


CA = re.compile(rb'NX769J CA v=1 pid=(\d{1,10}) trigger=(\d{1,20}) startup=([0-6]) '
                rb'lookup=([0-3]) index=(\d{1,10}) effective=(on|off|unknown)(?=[\r\n])')
OWNER = re.compile(rb'NX769J GC compositor pid=(\d{1,10})(?=[\r\n])')


def ca_readback(data):
    """Only the named option read in this presenter can supply an effective value."""
    notes = CA.findall(data)
    if len(notes) != data.count(b'NX769J CA ') or len(set(notes)) > 1:
        raise ValueError('Malformed or conflicting CA readback')
    if not notes:
        return dict(status='absent', effective=None)
    pid, trigger, startup, lookup, index = map(int, notes[0][:-1])
    effective = notes[0][-1].decode()
    if (not 0 < pid < 1 << 31 or {int(p) for p in OWNER.findall(data)} != {pid}
            or not 0 < trigger <= fps.U64 or (lookup == 0) != (effective != 'unknown')
            or index != (fps.U32 if lookup in (1, 2) else 200)):
        raise ValueError('Invalid presenter or 24A446 CA option')
    return dict(status='read' if not lookup else 'unavailable', startup=startup, lookup=lookup,
                index=index, trigger=trigger, effective=effective == 'on' if not lookup else None)


class Post(NamedTuple):
    gesture: int
    swap: int
    begin: int
    end: int
    q: int
    src: int | None


def posts(data):
    # BEGIN retains eight capture groups for pacing, overlap and GPU readers.
    missing = data.count(b'NX769J TL b ')
    seen = {}
    for match in BEGIN.finditer(data):
        missing -= 1
        v = tuple(map(int, match.groups()))
        tail = match[0].partition(b' src=')[2]
        src = int(tail) if tail else None
        row = Post(*v[:5], src)
        if (not row.gesture or max(v[:2]) > fps.U32 or max(v[2:]) > fps.U64
                or not row.begin <= row.end <= row.q or not row.end or (src or 0) > fps.U32):
            raise ValueError('Invalid DIRECT source or swap timestamps')
        if row.q in seen:
            if seen[row.q] != (v, src):
                raise ValueError('Conflicting DIRECT enqueue')
            continue
        if seen and row.q <= next(reversed(seen)):
            raise ValueError('DIRECT enqueue order changed')
        seen[row.q] = (v, src)
        yield row
    if missing:
        raise ValueError('Malformed DIRECT client record')


def depth(group):
    """Count full four-swap windows. Zero, missing or nonadjacent samples break a run."""
    ring = deque(maxlen=4)
    windows = Counter()
    previous = None
    gaps = 0
    for row in group:
        if previous is not None and (row.swap - previous) & fps.U32 != 1:
            gaps += 1
            ring.clear()
        previous = row.swap
        if not row.src:
            ring.clear()
            continue
        ring.append(row.src)
        if len(ring) == 4:
            windows[len(set(ring))] += 1
    return dict(posts=len(group), with_source=sum(bool(r.src) for r in group),
                distinct_ids=len({r.src for r in group if r.src}) or None,
                swap_gaps=gaps, windows=sum(windows.values()),
                windows_by_distinct={str(k): windows[k] for k in range(1, 5)},
                at_least_three=windows[3] + windows[4] if windows else None,
                last_four_distinct=len(set(ring)) if len(ring) == 4 else None)


def first(row, start, moves, latches):
    latch = latches.get(row.q)
    return dict(swap=row.swap, begin_before_down=row.begin < start if row.begin else None,
                down_to_begin_us=row.begin - start if row.begin else None,
                moves_before_begin=bisect_left(moves, row.begin) if row.begin else None,
                begin_to_end_us=row.end - row.begin if row.begin else None,
                end_to_enqueue_us=row.q - row.end, down_to_enqueue_us=row.q - start,
                enqueue_to_latch_us=latch.us - row.q if latch else None,
                down_to_latch_us=latch.us - start if latch else None)


def measure(data, ids):
    if (not ids or any(type(i) is not int or not 0 < i <= fps.U32 for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Expected unique positive contact IDs')
    diag = Counter(malformed=data.count(b'NX769J TL p ') + data.count(b'NX769J TL l '))
    points, rows = fps._records(data, -1, diag)
    contacts = [c for c in fps._contacts(points, diag) if c[0] in ids]
    if [c[0] for c in contacts] != ids or any(v for k, v in diag.items() if k != 'echoes'):
        raise ValueError('Missing or damaged contacts or latches')
    latches = {}
    for row in rows:
        if row.swap and (row.copy or row.swap in latches):
            raise ValueError('Ambiguous DIRECT latch')
        if row.swap:
            latches[row.swap] = row
    clients = list(posts(data))
    gestures = []
    for ident, start, stop, moves, _ in contacts:
        group = [r for r in clients if start <= r.q < stop]
        if not group or any(r.gesture != ident for r in group):
            raise ValueError('Missing or mismatched client swaps')
        if {q for q in latches if start <= q < stop} - {r.q for r in group}:
            raise ValueError('Missing DIRECT client for a confirmed enqueue')
        # The first post after down may have started earlier. Do not skip
        # unknown beginnings or gaps to manufacture a first new swap.
        new = None
        for i, row in enumerate(group):
            if not row.begin or (i and (row.swap - group[i-1].swap) & fps.U32 != 1):
                break
            if row.begin >= start:
                new = first(row, start, moves, latches)
                break
        gestures.append(dict(id=ident, down_us=start, up_us=stop, source=depth(group),
                             first_enqueue=first(group[0], start, moves, latches),
                             first_new_begin=new))
    # The pin, pending slot, load and cooldown gates cannot be reconstructed
    # from source IDs. No result here authorizes an early retirement.
    totals = {key: sum(g['source'][key] for g in gestures) for key in ('posts', 'with_source', 'windows')}
    totals['at_least_three'] = (sum(g['source']['at_least_three'] or 0 for g in gestures)
                                if totals['windows'] else None)
    return dict(ca_option=ca_readback(data), source=totals,
                gestures=gestures, early_retirement_qualified=None)


def from_run(run, ids=None):
    raw = closed_raw(run / 'handset-cdc' / 'cdc.raw')
    digest = sha256(raw).hexdigest()
    if ids is None:
        saved = json.loads((run / 'logs/gpu-window.json').read_bytes())
        saved = saved.get('candidate', saved)
        if saved['sha256'] != digest or saved['hz'] != 120:
            raise ValueError('GPU window does not match the main capture')
        ids = saved['ids']
    data = fps.timeline_console(raw)
    if raw.count(BOOT_LEASE) != 1 or not (paired_panel(data) or {}).get('verified_120'):
        raise ValueError('Expected one 24A446 boot with measured 120 Hz panel')
    result = measure(data, ids)
    audit = direct.analyze(raw)
    s = audit['summary']
    dpu = dict(status=s['status'], three_pages_observed=s['three_pages_observed'],
               confirmed_slot_rows=s['confirmed_slot_rows'], faults=s['faults'],
               incomplete=s['incomplete'], diagnostics=audit['files']['cdc']['diagnostics'])
    return dict(sha256=digest, panel_hz=120, dpu=dpu, **result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--ids', nargs='+', type=int, help='Override the saved GPU window contact IDs')
    args = parser.parse_args()
    try:
        print(json.dumps(from_run(args.run, args.ids), indent=2))
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        parser.error(str(exc))
