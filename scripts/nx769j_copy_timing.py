#!/usr/bin/env python3
"""Measure completed Resident staging copies during individual touch contacts."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from typing import NamedTuple

from nx769j_ui_fps import (U32, U64, _contacts, _quantile, _records,
                          timeline_console)


COPY = re.compile(rb"NX769J TL c id=(\d{1,10}) n=(\d{1,20}) q=(\d{1,20}) "
                  rb"start=(\d{1,20}) ready=(\d{1,20}) copy=(\d{1,20}) "
                  rb"us=(\d{1,20}) tries=(\d{1,10})(?=[\r\n])")


MOTION = re.compile(
    rb"NX769J MOTION n=(\d{1,2}) start_us=(\d{1,20}) last_us=(\d{1,20}) gap_us=(\d{1,20}) "
    rb"queue_us=(\d{1,20}) producer_us=(\d{1,20}) gc_us=(\d{1,20}) copy_us=(\d{1,20}) "
    rb"retire_us=(\d{1,20}) retries=(\d{1,10})(?=[\r\n])")
STAGES = ('queue', 'producer', 'gc', 'copy', 'retire')


def motion_windows(data, diag):
    """Measure physical-interaction staging windows separately from scripted contacts."""
    diag['malformed_motion'] = data.count(b'NX769J MOTION ')
    unique = {}
    for match in MOTION.finditer(data):
        values = tuple(map(int, match.groups()))
        n, start, end, gap, *stages, retries = values
        if not (0 < n <= 30 and 0 < start <= end <= U64 and
                gap <= end - start and max(stages) <= U64 and retries <= U32):
            continue
        # Each tick count is independently truncated to whole microseconds.
        if n == 1 and (gap or end != start):
            continue
        if n > 1 and (end == start or (gap + 1) * (n - 1) < end - start):
            continue
        diag['malformed_motion'] -= 1
        if unique.setdefault(start, values) != values:
            unique[start] = None
            diag['motion_conflicts'] += 1
    rows = []
    for start, values in sorted(unique.items()):
        if values is None:
            continue
        n, _, end, gap, *stages, retries = values
        rate = round((n - 1) * 1e6 / (end - start), 3) if n > 1 else None
        rows.append(dict(frames=n, start_us=start, last_us=end, max_gap_us=gap,
                         staging_fps=rate, retries=retries,
                         mean_us={name: round(total / n, 3) for name, total in zip(STAGES, stages)}))
    return rows


class Copy(NamedTuple):
    gesture: int
    sequence: int
    queued: int
    start: int
    ready: int
    copying: int
    stored: int
    tries: int

    def valid(self):
        return (0 < self.gesture <= U32 and 0 < self.sequence <= U64 and
                0 < self.tries <= U32 and 0 < self.queued <= self.start <= self.ready
                <= self.copying <= self.stored <= U64)


def _durations(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return dict(p50=_quantile(ordered, .5), p95=_quantile(ordered, .95), max=ordered[-1])


def analyze(raw):
    data = timeline_console(raw)
    diag = Counter(malformed=data.count(b"NX769J TL p ") + data.count(b"NX769J TL l "),
                   malformed_copies=data.count(b"NX769J TL c "))
    points, latches = _records(data, -1, diag)
    unique = {}
    for match in COPY.finditer(data):
        row = Copy(*map(int, match.groups()))
        if not row.valid():
            continue
        diag['malformed_copies'] -= 1
        old = unique.setdefault(row.sequence, row)
        if old != row:
            diag['conflicts'] += 1
            unique[row.sequence] = None
    rows = sorted((r for r in unique.values() if r), key=lambda r: r.sequence)
    gestures = []
    for token, down, up, moves, _ in _contacts(points, diag):
        if up <= down:
            diag['invalid_contacts'] += 1
            continue
        # The producer tags the frame at enqueue. Preserve a late copy as
        # a submission, but exclude its completion from the contact window.
        queued = [r for r in rows if r.gesture == token and down <= r.queued < up]
        done = [r for r in queued if r.stored < up]
        periods = []
        gaps = 0
        for a, b in zip(done, done[1:]):
            if b.sequence != a.sequence + 1 or b.stored <= a.stored or b.start < a.stored:
                gaps += 1
                continue
            periods.append(b.stored - a.stored)
        span = up - down
        valid = (len(done) >= 2 and not gaps and not diag['conflicts'] and
                 not diag['malformed_copies'] and not diag['point_conflicts'] and
                 not diag['malformed'])
        gestures.append(dict(
            id=token, down_us=down, up_us=up, moves=len(moves),
            submissions_observed=len(queued), copies_in_contact=len(done),
            after_lift=len(queued)-len(done), gaps=gaps,
            copies_per_contact_second=round(len(done)*1e6/span, 3) if valid else None,
            first_copy_us=done[0].stored-down if done else None,
            retries=sum(r.tries-1 for r in done),
            interval_us=_durations(periods),
            queue_us=_durations(r.start-r.queued for r in done),
            producer_us=_durations(r.ready-r.start for r in done),
            worker_us=_durations(r.copying-r.ready for r in done),
            copy_us=_durations(r.stored-r.copying for r in done),
            total_us=_durations(r.stored-r.queued for r in done)))
    return dict(staging_rows=len(rows), latch_rows=len(latches),
                gestures=gestures, physical_windows=motion_windows(data, diag), diagnostics=dict(diag))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    print(json.dumps(analyze(parser.parse_args().capture.read_bytes()), indent=2))
