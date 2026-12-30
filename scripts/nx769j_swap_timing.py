#!/usr/bin/env python3
"""Measure Resident enqueue gaps and touch-down to new-swap store latency, in device microseconds."""
import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import re
from typing import NamedTuple

from nx769j_copy_timing import COPY, Copy, motion_windows
from nx769j_ui_fps import POINT, U32, U64, _contacts, timeline_console


SWAP = re.compile(rb"NX769J TL s id=(\d{1,10}) swap=(\d{1,10}) n=(\d{1,20}) "
                  rb"begin=(\d{1,20}) end=(\d{1,20}) q=(\d{1,20}) store=(\d{1,20}) "
                  rb"observed=(\d{1,20}) jobs=(\d{1,20}) cp=(\d{1,20})(?=[\r\n])")
WAIT = re.compile(rb"NX769J TL w id=(\d{1,10}) swap=(\d{1,10}) enter=(\d{1,20}) "
                  rb"leave=(\d{1,20}) blocked=([01]) ok=([01])(?=[\r\n])")
PHASES = ("in_contact", "cross_lift", "post_lift")


class Swap(NamedTuple):
    gesture: int
    swap: int
    sequence: int
    begin: int
    end: int
    queued: int
    stored: int
    observed: int
    jobs: int
    cp: int

    def valid(self):
        return (0 < self.gesture <= U32 and self.swap <= U32 and 0 < self.sequence <= U64
                and self.begin <= self.end and 0 < self.end <= self.queued <= self.stored <= U64
                and max(self.observed, self.jobs, self.cp) <= U64)


class Wait(NamedTuple):
    gesture: int
    swap: int
    enter: int
    leave: int
    blocked: int
    ok: int

    def valid(self):
        return 0 < self.gesture <= U32 and self.swap <= U32 and 0 < self.enter <= self.leave <= U64


def collect(data, kind, pattern, key, valid, diagnostics, conflicts):
    """Keep all distinct variants of an ambiguous key. No last-write-wins selection."""
    groups = {}
    invalid = data.count(b"NX769J TL " + kind.encode() + b" ")
    for match in pattern.finditer(data):
        row = tuple(map(int, match.groups()))
        if not valid(row):
            continue
        invalid -= 1
        variants = groups.setdefault(key(row), set())
        if row in variants:
            diagnostics["echoes_" + kind] += 1
        variants.add(row)
    diagnostics["malformed_" + kind] = invalid
    unique = {}
    for identity, variants in groups.items():
        if len(variants) > 1:
            conflicts.append(dict(kind=kind, key=identity, variants=sorted(variants)))
            unique[identity] = None
        else:
            unique[identity] = next(iter(variants))
    return unique


def wait_overlap(waits, lo, hi):
    """Union of observed blocked calls, clipped to [lo,hi). Missing traces have no estimate."""
    overlaps = [w for w in waits if w.enter < hi and w.leave > lo and w.enter < w.leave]
    if not overlaps:
        return None
    merged = []
    for w in sorted(overlaps, key=lambda w: w.enter):
        if not w.blocked:
            continue
        start, stop = max(lo, w.enter), min(hi, w.leave)
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    return dict(calls=len(overlaps), blocked_calls=sum(w.blocked for w in overlaps),
                failed_calls=sum(not w.ok for w in overlaps), blocked_intervals_us=merged,
                blocked_union_us=sum(b - a for a, b in merged))


def gpu_delta(a, b, lo, hi):
    """Counter deltas cover GPU observations, not the full enqueue interval or a named frame."""
    if not a or not b or not a.observed or not b.observed:
        return None
    if (a.observed > a.end or b.observed > b.end or b.observed <= a.observed
            or b.jobs < a.jobs or b.cp < a.cp):
        return None
    ticks = b.cp - a.cp
    return dict(from_us=a.observed, to_us=b.observed, jobs_delta=b.jobs - a.jobs,
                cp_ticks_delta=ticks, cp_us_delta=round(ticks * 5 / 96, 3),
                overlap_us=max(0, min(hi, b.observed) - max(lo, a.observed)),
                before_gap_us=max(0, min(lo, b.observed) - a.observed))


def endpoint(copy, swap):
    observed = swap.observed if swap and 0 < swap.observed <= swap.end else None
    return dict(n=copy.sequence, q_us=copy.queued, store_us=copy.stored,
                swap=swap.swap if swap else None, begin_us=(swap.begin or None) if swap else None,
                end_us=swap.end if swap else None, observed_us=observed,
                jobs=swap.jobs if observed else None, cp_ticks=swap.cp if observed else None)


def first_post_down(token, down, up, frames, swaps, issues, diagnostics):
    """Require both a new SwapBegin and a staging store in [down, up).

    This is the first observed eligible store. It does not prove which input
    produced the pixels or when the display latched them. A damaged prefix
    leaves the candidate visible but cannot supply a first-store latency.
    """
    done = [c for c in frames if c.stored < up]
    precontact = missing = 0
    candidate = previous = None
    uncertain = set()
    for c in done:
        s = swaps.get(c.sequence)
        if not s or not s.begin:
            missing += 1
        elif s.begin < down:
            precontact += 1
        if candidate:
            if c.stored <= candidate.stored or c.start < candidate.stored:
                uncertain.add("invalid_order")
            continue
        if previous:
            if c.sequence != previous.sequence + 1:
                uncertain.add("sequence_gap")
            if c.queued <= previous.queued or c.start < previous.stored:
                uncertain.add("invalid_order")
        if not s:
            uncertain.add("missing_swap")
        elif not s.begin:
            uncertain.add("missing_begin")
        elif s.begin >= down:
            candidate = c
        previous = c

    # An ambiguous retirement was excluded from frames or swaps. Its earliest
    # plausible store can still invalidate the prefix of this contact.
    for row, reason in issues:
        if (row.gesture == token and down <= row.queued and row.stored < up and
                (not candidate or row.stored <= candidate.stored or row.sequence <= candidate.sequence)):
            uncertain.add(reason)
    if any(diagnostics["malformed_" + k] for k in ("p", "s", "c")):
        uncertain.add("unlocated_malformed_record")

    if uncertain:
        status = "incomplete"
    elif candidate:
        status = "observed"
    else:
        status = "precontact_only" if precontact else "no_store"
    return dict(first_post_down_begin_store_us=candidate.stored - down if status == "observed" else None,
                first_post_down=dict(status=status, precontact_stores=precontact,
                                     stores_without_begin=missing, uncertainties=sorted(uncertain),
                                     candidate=endpoint(candidate, swaps[candidate.sequence])
                                     if candidate else None))


def gap(a, b, swaps, waits, lift):
    first, second = swaps.get(a.sequence), swaps.get(b.sequence)
    lo, hi = a.queued, b.queued
    phase = "in_contact" if hi < lift else "post_lift" if lo >= lift else "cross_lift"
    contact = max(0, min(hi, lift) - lo)
    begin = second.begin if second and second.begin else None
    end = second.end if second else None
    return dict(phase=phase, gap_us=hi - lo, in_contact_us=contact, post_lift_us=hi - lo - contact,
                previous=endpoint(a, first), current=endpoint(b, second),
                begin_minus_previous_store_us=begin - a.stored if begin else None,
                end_minus_previous_store_us=end - a.stored if end else None,
                end_minus_begin_us=end - begin if begin else None,
                queue_minus_end_us=hi - end if end else None,
                queue_minus_previous_store_us=hi - a.stored,
                waits=wait_overlap(waits, lo, hi), gpu_observations=gpu_delta(first, second, lo, hi))


def analyze(raw):
    data = timeline_console(raw)
    diagnostics, conflicts = Counter(), []

    def parse(kind, pattern, key, valid):
        return collect(data, kind, pattern, key, valid, diagnostics, conflicts)

    points = parse("p", POINT, lambda v: (v[4], v[0]),
                   lambda v: 0 < v[0] <= U32 and max(v[2:4]) <= U32 and v[4] <= U64)
    copies = parse("c", COPY, lambda v: v[1], lambda v: Copy(*v).valid())
    swaps = parse("s", SWAP, lambda v: v[2], lambda v: Swap(*v).valid())
    waits = parse("w", WAIT, lambda v: (v[0], v[1], v[2]), lambda v: Wait(*v).valid())
    rows = {n: Copy(*v) for n, v in sorted(copies.items()) if v}
    joined = {}
    issues = []
    for conflict in conflicts:
        kind = conflict["kind"]
        if kind in ("c", "s"):
            record = Copy if kind == "c" else Swap
            issues.extend((record(*v), "conflict") for v in conflict["variants"])
    for n, v in swaps.items():
        if not v:
            continue
        s, c = Swap(*v), rows.get(n)
        if not c:
            diagnostics["orphan_swaps"] += 1
            issues.append((s, "orphan_swap"))
        elif (s.gesture, s.queued, s.stored) != (c.gesture, c.queued, c.stored):
            conflicts.append(dict(kind="c/s", key=n, copy=copies[n], swap=v))
            issues.extend(((s, "conflict"), (c, "conflict")))
        else:
            joined[n] = s
    diagnostics["copies_without_swap"] = len(rows) - len(joined)
    contacts = sorted((k, v[1:4] if v else None) for k, v in points.items())
    downs = [k[0] for k, v in contacts if v and v[0] == 1]
    gestures = []
    for token, down, up, moves, _ in _contacts(contacts, diagnostics):
        if up <= down:
            diagnostics["invalid_contacts"] += 1
            continue
        # GoodixTouch keeps the scripted token for two seconds after lift.
        # A fresh down always ends attribution, even when the next gesture is cancelled.
        i = bisect_right(downs, down)
        stop = min(up + 2_000_000, downs[i]) if i < len(downs) else up + 2_000_000
        frames = [c for c in rows.values() if c.gesture == token and down <= c.queued < stop]
        events = [Wait(*v) for v in waits.values() if v and v[0] == token]
        peaks = dict.fromkeys(PHASES)
        pairs = missing = invalid = 0
        # Never count down-to-first-queue time, or bridge a missing retirement.
        for a, b in zip(frames, frames[1:]):
            if b.sequence != a.sequence + 1:
                missing += 1
                continue
            if b.queued <= a.queued or b.start < a.stored:
                invalid += 1
                continue
            pairs += 1
            result = gap(a, b, joined, events, up)
            old = peaks[result["phase"]]
            if not old or result["gap_us"] > old["gap_us"]:
                peaks[result["phase"]] = result
        peak = max((p for p in peaks.values() if p), key=lambda p: p["gap_us"], default=None)
        gestures.append(dict(id=token, down_us=down, up_us=up, stop_us=stop, moves=len(moves),
                             frames=len(frames), consecutive_pairs=pairs, sequence_gaps=missing,
                             invalid_pairs=invalid, max_gap_us=peak["gap_us"] if peak else None,
                             max_phase=peak["phase"] if peak else None, peak_by_phase=peaks,
                             **first_post_down(token, down, up, frames, joined, issues, diagnostics)))
    maxima = {}
    for phase in PHASES:
        candidates = [dict(id=g["id"], down_us=g["down_us"], **g["peak_by_phase"][phase])
                      for g in gestures if g["peak_by_phase"][phase]]
        maxima[phase] = max(candidates, key=lambda p: p["gap_us"], default=None)
    return dict(gestures=gestures, maxima=maxima, physical_windows=motion_windows(data, diagnostics),
                copy_rows=len(rows), matched_swaps=len(joined),
                wait_rows=sum(v is not None for v in waits.values()),
                conflicts=conflicts, diagnostics=dict(diagnostics))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    print(json.dumps(analyze(parser.parse_args().capture.read_bytes()), indent=2))
