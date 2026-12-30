#!/usr/bin/env python3
"""Join retired presenter jobs to moving DIRECT intervals in a closed capture.

Run after gpu-window, direct-audit and overlap. The producer sequence omits
conversion jobs. Release entry may follow cache acquisition. CP execution can
overlap host work. TL b end is SwapEnd entry, before the GEND return sample.
Host times are floored to microseconds. Percentiles use nearest ranks.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import NamedTuple

import nx769j_display_overlap as overlap
from nx769j_display_response import _one_job
import nx769j_display_roles as roles
from nx769j_display_widget_trace import closed_raw
import nx769j_gpu_window as window
import nx769j_ui_fps as fps


PREFIX = rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GJOB '
ROW = re.compile(PREFIX + rb'id=(\d{1,10}) j=(\d{1,20}) t=(\d{1,20})/(\d{1,20})/'
                 rb'(\d{1,20})/(\d{1,20}) cp=(\d{1,20})(?=\r?\n)')
OVERFLOW = re.compile(PREFIX + rb'overflow id=(\d{1,10}) n=(\d{1,10})(?=\r?\n)')


class Job(NamedTuple):
    ident: int
    number: int
    issue: int
    submitted: int
    release: int
    observed: int
    cp: int


def records(data):
    """Accept exact console echoes. A producer number belongs to one boot."""
    missing = data.count(b'NX769J GJOB ')
    jobs, overflow = {}, {}
    counts = Counter()
    for match in ROW.finditer(data):
        job = Job(*map(int, match.groups()))
        if not (0 < job.ident <= fps.U32 and 0 < job.number <= fps.U64 // 2
                and 0 < job.issue <= job.submitted <= job.release <= job.observed <= fps.U64
                and 0 < job.cp <= 192000000):
            raise ValueError('Invalid GJOB clocks or identity')
        if job.number not in jobs:
            counts[job.ident] += 1
            if counts[job.ident] > 96:
                raise ValueError('Too many jobs in a GJOB window')
        if jobs.setdefault(job.number, job) != job:
            raise ValueError('Conflicting GJOB records')
        missing -= 1
    for match in OVERFLOW.finditer(data):
        ident, n = map(int, match.groups())
        if not (0 < ident <= fps.U32 and 0 < n <= fps.U32) or overflow.setdefault(ident, n) != n:
            raise ValueError('Invalid or conflicting GJOB overflow')
        missing -= 1
    if missing:
        raise ValueError('Malformed GJOB record')
    return jobs, overflow


def align(previous, current, jobs, start, stop, cp_ok, enabled):
    """Use a consecutive pair of producer snapshots, never a nearest timestamp."""
    ident, swap, begin, end, queued, observed, number, ticks = current
    row = dict(id=ident, swap=swap, begin_us=begin, end_entry_us=end, enqueue_us=queued,
               one_job=None, phases=None, submit=None)

    def skip(reason):
        return dict(row, status=reason)

    if previous is None or (swap - previous[1]) & fps.U32 != 1:
        return skip('missing_predecessor')
    if not (0 < previous[2] <= previous[3] <= previous[4] <= begin <= end <= queued):
        return skip('overlapping_or_invalid_swap')
    if not cp_ok:
        return skip('unqualified_cp')
    cp_us = _one_job(previous, current)
    if cp_us is None:
        return skip('no_single_retirement')
    delta = ticks - previous[7]
    row['one_job'] = dict(number=number, observed_us=observed, cp_ticks=delta, cp_us=cp_us,
                          begin_to_observed_us=observed-begin, observed_to_end_entry_us=end-observed)
    if not enabled:
        return skip('disabled')
    job = jobs.get(number)
    if job is None:
        return skip('missing_job')
    if (job.ident, job.observed, job.cp) != (ident, observed, delta):
        return skip('producer_mismatch')
    if job.issue < begin:
        return skip('issue_before_begin')
    if not start <= begin <= queued < stop:
        return skip('outside_method_window')
    row.update(issue_us=job.issue, submit_us=job.submitted, release_entry_us=job.release)
    # Compute each interval before summarizing, since its median cannot
    # in general be recovered by adding two independently sampled medians.
    row['submit'] = dict(begin_to_submit_us=job.submitted-begin,
                         submit_to_observed_us=observed-job.submitted,
                         submit_to_end_entry_us=end-job.submitted)
    # Only the host deltas partition Begin to SwapEnd entry. CP ticks are
    # already included in the wall interval and have no common absolute epoch.
    row['phases'] = dict(begin_to_issue_us=job.issue-begin, issue_to_submit_us=job.submitted-job.issue,
                         submit_to_release_entry_us=job.release-job.submitted,
                         release_entry_to_observed_us=observed-job.release,
                         observed_to_end_entry_us=end-observed, begin_to_end_entry_us=end-begin)
    return dict(row, status='matched')


def summarize(rows):
    def stats(field, names):
        items = [row[field] for row in rows if row[field] is not None]
        if not items:
            return None
        result = dict(samples=len(items))
        for key in names:
            v = sorted(item[key] for item in items)
            result[key] = dict(p50=fps._quantile(v, .5), p95=fps._quantile(v, .95),
                               mean=round(sum(v)/len(v), 3), maximum=v[-1])
        return result

    return dict(intervals=len(rows), panel_periods=sum(row['periods'] for row in rows),
                status=dict(Counter(row['status'] for row in rows)),
                one_job=stats('one_job', ('begin_to_observed_us', 'observed_to_end_entry_us', 'cp_us')),
                submit=stats('submit', ('begin_to_submit_us', 'submit_to_observed_us', 'submit_to_end_entry_us')),
                phases=stats('phases', ('begin_to_issue_us', 'issue_to_submit_us', 'submit_to_release_entry_us',
                                        'release_entry_to_observed_us', 'observed_to_end_entry_us',
                                        'begin_to_end_entry_us')))


def measure(data, gpu, matched_roles, enabled):
    jobs, overflow = records(data)
    if type(enabled) is not bool or (not enabled and (jobs or overflow)):
        raise ValueError('GJOB records disagree with the GPU build')
    clocks = window._clocks(data, overlap.HZ)
    if (gpu['hz'] != overlap.HZ or not clocks['panel_verified']
            or clocks['cp_qualified'] != gpu['clocks']['cp_qualified']):
        raise ValueError('Unverified panel or inconsistent CP clock')
    clients, preceding, _ = overlap._client_records(data)
    diag = Counter(malformed=data.count(b'NX769J TL p ') + data.count(b'NX769J TL l '))
    points, latches = fps._records(data, -1, diag)
    contacts = [c for c in fps._contacts(points, diag) if c[0] in gpu['ids']]
    if [c[0] for c in contacts] != gpu['ids'] or any(v for k, v in diag.items() if k != 'echoes'):
        raise ValueError('Damaged contacts or latches')
    details = fps.timeline_details(data)
    methods = window._methods(data, diag)
    if (diag['malformed_methods'] or diag['methods_conflicts']
            or data.count(b'NX769J TL d ') != sum(1 for _ in fps.DETAIL.finditer(data))):
        raise ValueError('Malformed method or DIRECT records')
    moving, gestures, peaks = [], [], []
    for contact, saved, role in zip(contacts, gpu['gestures'], matched_roles, strict=True):
        ident, down, up, moves, limit = contact
        gm = window._method_group(methods, ident, down, up, limit, diag)
        if (not gm or gm != saved['methods'] or (ident, down, up) !=
                (saved['id'], saved['down_us'], saved['up_us']) or role and role['id'] != ident):
            raise ValueError('Contact or method window differs from saved analysis')
        start = gm['start_us']
        stop = start + (gm['duration_ms']+1)*1000
        group = [r for r in latches if down <= r.us <= up]
        selected = []
        for a, b in zip(group, group[1:]):
            if bisect_right(moves, a.us) >= bisect_right(moves, b.us):
                continue
            pair = overlap._pair(ident, a, b, details, clients)
            previous = preceding.get(b.swap)
            # The first interval can straddle finger down. Only the exact
            # preceding latch can supply that earlier producer snapshot.
            if previous and (previous[4] != a.swap or (previous[0] != ident and a.swap >= down)):
                previous = None
            row = align(previous, clients[ident, b.swap], jobs, start, stop, clocks['cp_qualified'], enabled)
            row.update(latch_n=b.n, periods=pair['periods'], crosses_down=a.swap < down)
            selected.append(row)
        summary = summarize(selected)
        if (summary['intervals'], summary['panel_periods']) != (saved['intervals'], saved['panel_beats']):
            raise ValueError('Moving intervals differ from saved GPU window')
        moving.extend(selected)
        gestures.append(dict(id=ident, overflow=overflow.get(ident, 0) if enabled else None,
                             recorded=sum(j.ident == ident for j in jobs.values()), **summary))
        # GCPU can select a different swap. A dropped edge suppresses the
        # role peak only, leaving independently observed retirements intact.
        if role is None:
            peaks.append(None)
        else:
            hit = next((r for r in selected if r['swap'] == role['swap']), None)
            peaks.append(dict(id=ident, swap=role['swap'], gap_floor_us=role['gap_floor_us'],
                              interval=hit, end_scheduler=role.get('end_scheduler')))
    return dict(job_phases=enabled, moving=summarize(moving), gestures=gestures,
                by_period={name: summarize([r for r in moving if min(3, r['periods']) == k])
                           for k, name in enumerate(('one', 'two', 'long'), 1)},
                peaks=peaks, intervals=moving)


def report(run):
    # Revalidate the original receipt and GROLE/GCPU pairs, including drops.
    verified = roles.report(run)
    raw = closed_raw(run/'handset-cdc/cdc.raw')
    digest = sha256(raw).hexdigest()
    gpu = json.loads((run/'logs/gpu-window.json').read_bytes())
    gpu = gpu.get('candidate', gpu)
    build = json.loads((run/'logs/gpu-build.json').read_bytes())
    if (raw.count(overlap.BOOT_LEASE) != 1 or digest != verified['sha256'] or digest != gpu['sha256']
            or gpu['ids'] != verified['ids'] or build['metal_profile'] != 'mainline'
            or build['target'] != 'arm64e-apple-ios27.0'):
        raise ValueError('Expected one matched 24A446 mainline capture')
    result = measure(fps.timeline_console(raw), gpu, verified['matched_roles'], build.get('job_phases', False))
    return dict(run=run.name, sha256=digest, ids=gpu['ids'], excluded_roles=verified['excluded'], **result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    try:
        print(json.dumps(report(parser.parse_args().run), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))
