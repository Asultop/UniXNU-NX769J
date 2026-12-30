#!/usr/bin/env python3
"""Report large physical cache operations in a closed 24A446 gesture trace.

The size counters cover all clients. Matching a byte count cannot identify
a surface or prove that a CPU cache operation belongs to one conversion.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from nx769j_display_widget_trace import closed_raw
from nx769j_ui_fps import timeline_console, U32, U64


ROW = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GCLEAN id=(\d+) v=1 mode=([01]) '
                 rb'us=(\d+) n=(\d+) kib=(\d+) t=(\d+)/(\d+) src=(\d+)/(\d+)/(\d+)/(\d+) '
                 rb'w=(\d+)/(\d+)/(\d+)/(\d+) cancel=(\d+)/(\d+)/(\d+) err=(\d+) drop=(\d+)(?=\r?\n)')
SOURCE_KIB = 8960 * 2480 // 1024


def ratio(total, count):
    return round(total / count, 3) if count else None


def parse(data, windows, groups):
    """Use the matching method window. Never mix trace modes or accept dropped samples."""
    if not windows or type(groups) is not bool:
        raise ValueError('Missing method windows or build mode')
    samples = {}
    missing = data.count(b'NX769J GCLEAN ')
    for match in ROW.finditer(data):
        fields = match.groups()
        limits = [U64 if i in (2, 4) else U32 for i in range(len(fields))]
        if any(len(v) > 20 or int(v) > limit for v, limit in zip(fields, limits)):
            raise ValueError('Oversized cache counter')
        ident, mode, start, *v = map(int, fields)
        if not ident or not start or mode != groups:
            raise ValueError('Wrong mode or missing identity')
        if samples.setdefault(ident, (start, *v)) != (start, *v):
            raise ValueError('Conflicting cache reports')
        missing -= 1
    if missing:
        raise ValueError('Malformed cache report')

    rows = []
    for ident, expected in windows.items():
        if ident not in samples or samples[ident][0] != expected:
            raise ValueError(f'Missing or mismatched method window for {ident}')
        start, n, kib, total, peak, rd, ci, inv, source_us, *tail = samples[ident]
        workers, canceled, errors, dropped = tail[:4], tail[4:7], tail[7], tail[8]
        if errors or dropped:
            raise ValueError(f'Incomplete cache samples for {ident}')
        if (sum(workers) != n or any(c > sum(workers[i+1:]) for i, c in enumerate(canceled))
                or rd > n or kib < rd * SOURCE_KIB + (n-rd) * 2048 or max(peak, source_us) > total
                or (not rd and source_us) or (not n and (kib or total))):
            raise ValueError(f'Inconsistent cache counters for {ident}')
        rows.append(dict(id=ident, start_us=start, reads=n, read_kib=kib, read_us=total,
                         mean_us=ratio(total, n), peak_us=peak, source_size_reads=rd,
                         source_size_ci=ci, source_size_iv=inv, source_size_read_us=source_us,
                         source_size_mean_us=ratio(source_us, rd), workers=workers, canceled=canceled))

    summary = {k: sum(row[k] for row in rows) for k in
               ('reads', 'read_kib', 'read_us', 'source_size_reads', 'source_size_ci',
                'source_size_iv', 'source_size_read_us')}
    for key in ('workers', 'canceled'):
        summary[key] = [sum(values) for values in zip(*(row[key] for row in rows), strict=True)]
    summary['max_read_us'] = max(row['peak_us'] for row in rows)
    summary['read_mean_us'] = ratio(summary['read_us'], summary['reads'])
    summary['source_size_mean_us'] = ratio(summary['source_size_read_us'], summary['source_size_reads'])
    return dict(mode=int(groups), windows=rows, totals=summary)


def report(run):
    raw = closed_raw(run / 'handset-cdc/cdc.raw')
    logs = run / 'logs'
    gpu = json.loads((logs / 'gpu-window.json').read_bytes())
    gpu = gpu.get('candidate', gpu)
    build = json.loads((logs / 'gpu-build.json').read_bytes())
    windows = {g['id']: g['methods']['start_us'] for g in gpu['gestures']}
    digest = sha256(raw).hexdigest()
    if digest != gpu['sha256'] or list(windows) != gpu['ids'] or build['clean_trace'] is not True:
        raise ValueError('Wrong build or GPU capture')
    return dict(run=run.name, sha256=digest,
                **parse(timeline_console(raw), windows, build['clean_groups']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.run), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
