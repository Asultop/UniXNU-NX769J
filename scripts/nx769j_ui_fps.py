#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Adapted from tools/k90auto/{ui-fps,hitch}.py at
# https://github.com/iola1999/hackios-redmi-k90-annibale/tree/09b967f5b67a6d21e72a8bd71003bd19041f0f70
# Copyright (c) 2026 hackios-redmi-k90-annibale contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""Measure single-contact swipes from one NX769J CDC test session.

Use device timestamps and the DPU frame counter. First-latch latency starts at
touch down and ends at the first latch validated during contact. This measures
the pipeline timing, without establishing which pixels changed. Fence, GPU
worker round trip and copy durations may overlap. Long-frame labels show which
measurements exceeded one beat, without attributing unmeasured producer time.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import json
import math
from pathlib import Path
import re
from typing import NamedTuple

from nx769j_cdc_boot import ObserverText


POINT = re.compile(rb"NX769J TL p id=(\d{1,10}) phase=([1234]) x=(\d{1,10}) y=(\d{1,10}) "
                   rb"us=(\d{1,20})(?=[\r\n])")
LATCH = re.compile(rb"NX769J TL l n=(\d{1,10}) frame=(\d{1,10}) us=(\d{1,20}) "
                   rb"fence=(\d{1,10}) gpu=(\d{1,10}) copy=(\d{1,10}) swap=(\d{1,20})(?=[\r\n])")
DETAIL = re.compile(rb"NX769J TL d n=(\d{1,10}) enter=(\d{1,20}) fenced=(\d{1,20}) "
                    rb"ready=(\d{1,20}) posted=(\d{1,20})(?: change=[012])?(?=[\r\n])")
U32 = (1 << 32) - 1
U64 = (1 << 64) - 1
GROUPS = ("moving", "post_release", "touch_anim")


class Latch(NamedTuple):
    n: int
    frame: int
    us: int
    fence: int
    gpu: int
    copy: int
    swap: int


def _records(data, since_us, diag):
    """An IOLog line can appear twice, with and without a timestamp prefix."""
    points, latches = {}, {}
    for match in POINT.finditer(data):
        diag["malformed"] -= 1
        finger, phase, x, y, us = map(int, match.groups())
        if max(finger, x, y) > U32 or us > U64:
            diag["malformed"] += 1
            continue
        if us <= since_us:
            continue
        key, value = (us, finger), (phase, x, y)
        if key in points:
            if points[key] != value:
                points[key] = None  # Break this contact at the conflicting record.
                diag["point_conflicts"] += 1
            else:
                diag["echoes"] += 1
        else:
            points[key] = value
    for match in LATCH.finditer(data):
        diag["malformed"] -= 1
        row = Latch(*map(int, match.groups()))
        if (max(row.n, row.frame, row.fence, row.gpu, row.copy) > U32
                or row.us > U64 or row.swap > row.us):
            diag["malformed"] += 1
            continue
        # A preview line may cut off the timestamped IOLog copy. Use only
        # the immediately following complete echo. Never join partial rows.
        if match.start() and data[match.start()-1] == 10:
            end = match.start()-1
            split = data.rfind(b"\n", max(0, end-4608), end)
            # Occasionally a trailing fragment of the swap timestamp also
            # survives after the preview. Require it to match the full echo.
            if split >= 0 and re.fullmatch(rb"[0-9]{1,20}\r?", data[split+1:end]):
                suffix = data[split+1:end].rstrip(b"\r")
                if match[7].endswith(suffix):
                    split = data.rfind(b"\n", max(0, split-4608), split)
            if split >= 0 and data.startswith(b"NX769J FB V3 ", split+1):
                at = data.rfind(b"NX769J TL l n=", max(0, split-180), split)
                if at >= 0:
                    prefix = data[at:split].rstrip(b"\r")
                    if (b" us" in prefix and match[0].startswith(prefix) and
                            not LATCH.match(data, at)):
                        diag["malformed"] -= 1
                        diag["echoes"] += 1
        if row.us <= since_us:
            continue
        if row.n in latches:
            if latches[row.n] != row:
                latches[row.n] = None
                diag["latch_conflicts"] += 1
            else:
                diag["echoes"] += 1
        else:
            latches[row.n] = row
    rows = sorted((row for row in latches.values() if row), key=lambda r: r.us)
    return sorted(points.items()), rows


def _contacts(points, diag):
    """Automation sends one contact. Stop animations at the next down, even if cancelled."""
    active = None
    ends = []
    contacts = []
    for (us, finger), sample in points:
        phase, x, y = sample or (0, 0, 0)
        if phase == 1:
            if active is not None:
                diag["incomplete"] += 1
            active = finger
            start, pos, moves = us, (x, y), []
            ends.append(us)
        elif active is None or active != finger:
            diag["orphan_points"] += 1
        elif phase == 2:
            if pos != (x, y):
                moves.append(us)
                pos = (x, y)
        else:
            if phase == 3:
                contacts.append((finger, start, us, moves, len(ends)))
            else:
                diag["cancelled"] += 1
            active = None
    if active is not None:
        diag["incomplete"] += 1
    for finger, start, end, moves, index in contacts:
        stop = ends[index] if index < len(ends) else max(end + 1, start + 2_000_000)
        yield finger, start, end, moves, stop


def _quantile(ordered, p):
    return ordered[math.ceil(p * len(ordered)) - 1]


def _summary(intervals, hz):
    if not intervals:
        return None
    beats = sorted(n for n, _ in intervals)
    count = len(beats)
    one, two = beats.count(1), beats.count(2)
    seconds = sum(beats) / hz
    causes = Counter()
    hitches = []
    for n, row in intervals:
        if n < 3:
            continue
        phases = dict(fence=row.fence, gpu=row.gpu, copy=row.copy)
        label = "+".join(k for k, v in phases.items() if v > 1e6 / hz) or "unattributed"
        causes[label] += 1
        hitches.append(dict(n=row.n, us=row.us, beats=n, label=label,
                            **{k + "_ms": v / 1000 for k, v in phases.items()}))
    return dict(intervals=count, seconds=round(seconds, 6), fps=round(count / seconds, 3),
                one_beat_pct=round(100 * one / count, 2), two_beat_pct=round(100 * two / count, 2),
                three_plus_pct=round(100 * (count - one - two) / count, 2),
                max_ms=round(beats[-1] * 1000 / hz, 3),
                **{f"p{p}_ms": round(_quantile(beats, p / 100) * 1000 / hz, 3) for p in (50, 95, 99)},
                **{f"over_{ms}ms": sum(n * 1000 >= ms * hz for n in beats) for ms in (25, 50, 90)},
                long_causes=dict(causes),
                top_long=sorted(hitches, key=lambda h: -h["beats"])[:6])


def missed_beats(previous, current, beats, period_us, slack_us=0):
    """Classify missed edges using the earliest possible end of each stage.

    Kernel TL durations measure consecutive stages of the same request.
    Validation can overlap the previous frame. Entry queue and latch delays
    are unknown here. This is a lower bound and does not assign fault.
    """
    missed = beats - 1
    def late(t):
        # Count strictly earlier edges, including stalls without expanding
        # an arbitrarily large counter span into a list.
        return min(missed, max(0, math.ceil((t - previous.us - slack_us) / period_us) - 1))
    if not missed or not current.swap:
        return dict(validation=0, fence=0, transfer=0, unknown=missed)
    validation = late(current.swap)
    fence = late(current.swap + current.fence)
    transfer = late(current.swap + current.fence + current.gpu + current.copy)
    return dict(validation=validation, fence=fence-validation,
                transfer=transfer-fence, unknown=missed-transfer)


def timeline_details(data):
    details = {}
    for match in DETAIL.finditer(data):
        n, *stamps = map(int, match.groups())
        if details.setdefault(n, stamps) != stamps:
            details[n] = None
    return details


def edge_stages(previous, current, beats, beat, stamps):
    """Return the last observed stage before each estimated missed edge."""
    if not 2 <= beats <= 8 or not stamps or not current.swap:
        return Counter(unknown=beats-1)
    entry, fenced, ready, posted = stamps
    if (not current.swap <= entry <= fenced <= ready <= posted <= current.us
            or abs(fenced-entry-current.fence) > 1 or abs(ready-fenced-current.gpu) > 1):
        return Counter(unknown=beats-1)
    stages = ("validation", "queue", "fence", "transfer", "post", "latch")
    return Counter(stages[bisect_right([current.swap, *stamps], previous.us + i*beat)]
                   for i in range(1, beats))


def timeline_console(data: bytes) -> bytes:
    """Strip complete observer frames before interpreting any numeric field."""
    if b"NX769J EARLY dropped=" in data or b"NX769J WD RESET" in data:
        raise ValueError("console loss or watchdog reset during gesture capture")
    if b"NX769J WD " not in data and b"NX769J EARLY " not in data:
        return data
    stream = ObserverText()
    console = stream.console(data) + stream.pending
    if b"NX769J WD CPU1" in console or b"NX769J WD ACK" in console:
        raise ValueError("incomplete watchdog frame in gesture capture")
    return console


def analyze(data: bytes, hz: float, *, since_us: int = -1) -> dict:
    """Analyze a fresh capture. Empty groups have no FPS estimate."""
    if not math.isfinite(hz) or not 1 <= hz <= 1000:
        raise ValueError("panel frequency must be between 1 and 1000 Hz")
    data = timeline_console(data)
    beat = 1e6 / hz
    diag = Counter(malformed=data.count(b"NX769J TL p ") + data.count(b"NX769J TL l "),
                   echoes=0, point_conflicts=0, latch_conflicts=0, cancelled=0, incomplete=0,
                   orphan_points=0, gaps=0, invalid_intervals=0)
    points, rows = _records(data, since_us, diag)
    details = timeline_details(data)
    stages = Counter()
    times = [r.us for r in rows]
    gestures = []
    totals = {name: [] for name in GROUPS}
    onset = []
    later = []
    panel_time = 0
    panel_beats = 0
    misses = {str(slack): Counter() for slack in (0, 500)}
    latencies = []
    initial = []
    for finger, start, end, moves, stop in _contacts(points, diag):
        lo, hi = bisect_left(times, start), bisect_left(times, stop)
        new = next((r for r in rows[lo:hi] if r.us <= end and r.swap and r.swap >= start), None)
        first = None
        if new is not None:
            first = (new.us - start) / 1000
            latencies.append(first)
            initial.append(dict(id=finger, start_us=start, latch=new.n,
                                down_to_swap_us=new.swap - start, swap_to_latch_us=new.us - new.swap))
        groups = {name: [] for name in GROUPS}
        for i in range(lo + 1, hi):
            a, b = rows[i - 1], rows[i]
            observed = b.us - a.us
            n = (b.frame - a.frame) & U32
            if (b.n - a.n) & U32 != 1:
                diag["gaps"] += 1
                if a.us >= end:
                    break
                continue
            # One beat of observation jitter and up to 1% panel clock drift.
            if not n or not observed or abs(n * beat - observed) > beat + observed * .01:
                diag["invalid_intervals"] += 1
                if a.us >= end:
                    break
                continue
            # Keep every long movement interval. Only a post-release idle
            # interval ends the animation, even if the next scene is still far away.
            if a.us >= end:
                if n * 1000 >= 90 * hz:
                    break
                groups["post_release"].append((n, b))
            if b.us <= end and bisect_right(moves, a.us) < bisect_right(moves, b.us):
                groups["moving"].append((n, b))
                # Partition only for attribution. The primary metric still
                # includes the entire moving contact, including slow starts.
                (onset if a.us-start < 100000 else later).append((n,b))
                panel_time += observed
                panel_beats += n
                if n > 1:
                    stages.update(edge_stages(a, b, n, beat, details.get(b.n)))
                for slack, counts in misses.items():
                    counts.update(missed_beats(a, b, n, beat, int(slack)))
            groups["touch_anim"].append((n, b))
        for name in GROUPS:
            totals[name].extend(groups[name])
        gestures.append(dict(id=finger, start_us=start, end_us=end, moves=len(moves),
                             first_latch_ms=first, **{k: _summary(v, hz) for k, v in groups.items()}))
    aggregate = {k: _summary(v, hz) for k, v in totals.items()}
    aggregate.update(matched_periods=len(latencies), total_periods=len(gestures),
                     touch_to_latch_p50_ms=_quantile(sorted(latencies), .5) if latencies else None)
    movement = dict(early=_summary(onset,hz), later=_summary(later,hz), first_response=initial,
                    missed_by_slack_us=misses, edge_stages=stages,
                    observed_us=panel_time, beats=panel_beats,
                    wall_fps=round(len(totals["moving"])*1e6/panel_time,3) if panel_time else None)
    return dict(hz=hz, gestures=gestures, aggregate=aggregate, diagnostics=dict(diag),
                movement=movement)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--hz", type=float, required=True, help="measured DPU refresh frequency")
    parser.add_argument("--since-us", type=int, default=-1, help="ignore events through this device timestamp")
    args = parser.parse_args()
    try:
        report = analyze(args.capture.read_bytes(), args.hz, since_us=args.since_us)
    except (OSError, ValueError) as e:
        parser.error(str(e))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
