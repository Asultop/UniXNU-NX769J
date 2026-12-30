#!/usr/bin/env python3
"""Audit the sampled compositor BO peak against one closed 24A446 CDC capture."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

if __package__:
    from . import nx769j_gpu_window as window
    from .nx769j_display_widget_trace import closed_raw
else:
    import nx769j_gpu_window as window
    from nx769j_display_widget_trace import closed_raw


STAGES = ('limit', 'create', 'wire', 'clean', 'lock', 'dispatch', 'discard')
BO = re.compile(rb'NX769J BO id=(\d{1,10}) us=(\d{1,20}) kib=(\d{1,10}) dt=(\d{1,10}) '
                rb't=(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10}) '
                rb'sp=(\d{1,10}) q=(\d{1,10}) fl=(\d{1,10}) rc=([a-f0-9]{1,8}) '
                rb'n=(\d{1,10})/(\d{1,10})(?=[\r\n])')
TAGS = re.compile(rb'NX769J (GM|GV|BO) ')
U32, U64 = window.fps.U32, window.fps.U64


def parse_bo(match, walk):
    values = [int(v, 16 if index == 14 else 10) for index, v in enumerate(match.groups())]
    ident, start, kib, elapsed, *fields = values
    times = dict(zip(STAGES, fields[:7]))
    spans, queries, flags, status, adopted, measured = fields[7:]
    pages = kib // 4
    wc, taken, cleaned, offered, staged, used, contiguous = [bool(flags & (1 << i)) for i in range(7)]
    residual = elapsed - sum(times.values())
    if not start or start + elapsed > U64 or max(ident, kib, elapsed, *fields) > U32:
        raise ValueError('bo_range')
    # The seven adjacent intervals and the end-to-end duration are each
    # truncated once. Saturated counters cannot establish this identity.
    if elapsed == U32 or not 0 <= residual <= 6:
        raise ValueError('bo_stage_sum')
    batched = bool(flags & 128)
    prefix = flags >> 9
    if (flags & 256 or prefix > 2 or (taken and not offered) or (offered and contiguous)):
        raise ValueError('bo_flags')
    if prefix and (kib != 83968 or not offered or wc or contiguous or walk in (0, 2)):
        raise ValueError('bo_prefix')
    if not measured or not int(used) <= adopted <= measured - int(not used):
        raise ValueError('bo_counts')
    if (not offered and (queries or times['wire'] or times['clean'])) or (wc and (cleaned or queries)):
        raise ValueError('bo_preparation')
    if (offered and (not kib or kib % 4 or (not wc and not 1 <= queries <= pages))) or (
            cleaned and not offered):
        raise ValueError('bo_queries')
    if (spans > pages or (contiguous and spans) or
            (not status and (not kib or kib % 4 or (not contiguous and not spans))) or
            (status and spans)):
        raise ValueError('bo_spans')
    if kib < 256 and elapsed < 2000:
        raise ValueError('bo_sampling')
    eligible = offered and not wc and kib >= 256
    if (staged and not eligible) or (used and (
            not staged or not taken or not cleaned or status or not 0 < spans <= queries)):
        raise ValueError('bo_adoption')
    if batched and (not used or not spans == queries == pages):
        raise ValueError('bo_batch')
    if walk == 0 or (walk == 2 and (staged or adopted)) or (walk == 1 and staged != eligible):
        raise ValueError('bo_mode')
    peak = max(times.values())
    return dict(start_us=start, end_us=start+elapsed, kib=kib, elapsed_us=elapsed,
                wire_prefix=('none', 'normal', 'empty')[prefix],
                stages_us=times, rounding_us=residual,
                largest=[k for k, v in times.items() if v == peak] if peak else [],
                spans=spans, prepare_queries=queries, flags=flags, status=status,
                write_combined=wc, offered=offered, taken=taken, cleaned=cleaned,
                staged=staged, used=used, contiguous=contiguous, batch_cleaned=batched,
                adopted=adopted, measured=measured)


def parse_gm(match):
    ident, owner = int(match[1]), int(match[2])
    value = window._methods(match[0] + b'\n', Counter()).get((ident, owner))
    if value is None:
        raise ValueError('gm_counters')
    (start, ms, dropped), counts = value
    slowest = counts['slowest']
    method, peak, offset = slowest['method'], slowest['us'], slowest['end_offset_ms']
    if (ms > U32 or peak > (offset+1)*1000 or (counts['slow'] > 0) != (peak >= 2000)
            or counts['mapping']['max_us'] > peak or counts['submit']['max_us'] > peak):
        raise ValueError('gm_peak')
    possible = {2: ('buffer_lifetime',), 4: ('buffer_lifetime',), 6: ('wait',),
                5: ('submit',), 19: ('submit', 'conversion_submit')}.get(method, ('mapping',))
    if method and not any(counts[k]['count'] and counts[k]['sum_us'] >= peak for k in possible):
        raise ValueError('gm_kind')
    return dict(start_us=start, duration_ms=ms, dropped=dropped, **counts)


def parse(data, walk, diag):
    records = {'GV': {}, 'GM': {}, 'BO': {}}
    invalid = {}
    patterns = {'GV': window.pacing.VOTES, 'GM': window.GM, 'BO': BO}
    for token in TAGS.finditer(data):
        name = token[1].decode()
        match = patterns[name].match(data, token.start(), token.start()+420)
        if not match:
            diag['malformed_' + name] += 1
            prefix = re.match(rb'id=(\d{1,10})(?!\d)', data[token.end():token.end()+14])
            if prefix:
                invalid.setdefault(int(prefix[1]), set()).add('malformed_' + name)
            continue
        ident = int(match[1])
        if not ident:
            diag['unscoped_' + name] += 1
            continue
        key = (ident, int(match[2])) if name == 'GM' else ident
        try:
            if name == 'GM':
                value = parse_gm(match)
            elif name == 'GV':
                value = window.pacing.vote_polls(match[0] + b'\n', Counter()).get(ident)
                if value is None:
                    raise ValueError('gv_counters')
            else:
                value = parse_bo(match, walk)
        except ValueError as error:
            invalid.setdefault(ident, set()).add(str(error))
            continue
        window._put(records[name], key, value, diag, name)
        if records[name][key] is None:
            invalid.setdefault(ident, set()).add('conflicting_' + name)
    return records, invalid


def end_limit(record):
    # us floors the start and ms floors the duration, independently.
    return record['start_us'] + (record['duration_ms'] + 1) * 1000


def first_swaps(data, diag):
    """Join a complete TL b to TL l only by the common enqueue timestamp."""
    latches, swaps, first = {}, {}, {}
    for match in window.fps.LATCH.finditer(data):
        row = tuple(map(int, match.groups()))
        if max(row[0:2] + row[3:6]) <= U32 and 0 < row[6] <= row[2] <= U64:
            window._put(latches, row[6], row, diag, 'latch')
    for match in window.pacing.BEGIN.finditer(data):
        row = tuple(map(int, match.groups()))
        if max(row[:2]) <= U32 and max(row[2:]) <= U64:
            window._put(swaps, (row[0], row[4]), row, diag, 'swap')
    for (ident, q), row in sorted(swaps.items()):
        if row and latches.get(q) and 0 < row[2] <= row[3] <= q:
            first.setdefault(ident, dict(swap=row[1], begin_us=row[2], end_us=row[3],
                                         queued_us=q, latch_us=latches[q][2]))
    return first


def audit_window(ident, records, invalid, first, walk):
    votes = records['GV'].get(ident)
    gm, other = (records['GM'].get((ident, p)) for p in (1, 0))
    bo = records['BO'].get(ident)
    errors = set(invalid.get(ident, ()))
    gaps = set()
    if not gm:
        gaps.add('missing_compositor')
    if not votes:
        gaps.add('missing_votes')
    if gm and other and any(gm[k] != other[k] for k in ('start_us', 'duration_ms', 'dropped')):
        errors.add('mismatched_gm_owners')
    if gm and votes and max(gm['start_us'], votes['start_us']) >= min(end_limit(gm), end_limit(votes)):
        gaps.add('disjoint_gm_gv')
    if gm and gm['dropped']:
        gaps.add('dropped_calls')
    if not bo and gm and walk and gm['slowest']['method'] == 2 and gm['slowest']['us'] >= 2000:
        gaps.add('missing_slow_allocation')
    related = None
    if bo:
        for kind, row in (('gm', gm), ('gv', votes)):
            if row and not row['start_us'] <= bo['start_us'] <= bo['end_us'] <= end_limit(row):
                gaps.add('outside_' + kind)
        if gm:
            life, slowest = gm['buffer_lifetime'], gm['slowest']
            if (life['count'] < bo['measured'] or life['sum_us'] < bo['elapsed_us']
                    or slowest['us'] < bo['elapsed_us'] or (bo['status'] and not gm['nonzero'])):
                # BO and GM use separate nonblocking attempts under the meter
                # gate. A missing GM observation cannot invalidate the raw BO.
                gaps.add('incompatible_gm_totals')
            if slowest['method'] == 2:
                lo = gm['start_us'] + slowest['end_offset_ms']*1000
                hi = lo + 1000
                # The outer method encloses the BO sample. No call ID or
                # thread joins them, even when the intervals fit exactly.
                related = (bo['end_us'] <= hi and bo['start_us'] + slowest['us'] + 1 >= lo
                           and bo['elapsed_us'] <= slowest['us'])
        if bo['status']:
            errors.add('allocation_error')
    item = dict(id=ident, votes=votes, compositor=gm, other=other, peak=bo,
                compatible_method2_interval=related, errors=sorted(errors), gaps=sorted(gaps),
                qualified=bool(bo and not errors and not gaps))
    if bo and first and gm and first['begin_us'] <= end_limit(gm) and first['end_us'] >= gm['start_us']:
        item['first_observed_swap'] = dict(first,
            encloses_peak=first['begin_us'] <= bo['start_us'] and bo['end_us'] <= first['end_us'])
    return item


def analyze(raw, *, walk=None, ids=None):
    if raw.count(window.BOOT_LEASE) > 1:
        raise ValueError('Expected a single boot')
    if walk not in (None, 0, 1, 2):
        raise ValueError('Unexpected BO mode')
    data = window.fps.timeline_console(raw)
    diag = Counter()
    records, invalid = parse(data, walk, diag)
    observed = set(invalid) | set(records['GV']) | set(records['BO']) | {k[0] for k in records['GM']}
    if ids is None:
        ids = sorted(observed)
    elif not ids or any(not 0 < i <= U32 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('Expected distinct positive 32-bit gesture IDs')
    first = first_swaps(data, diag)
    windows = [audit_window(i, records, invalid, first.get(i), walk) for i in ids]
    valid = [w for w in windows if w['qualified']]
    peaks = [w['peak'] for w in valid]
    errors = sum(bool(w['errors']) for w in windows)
    gaps = sum(bool(w['gaps']) for w in windows)
    malformed = sum(v for name, v in diag.items() if name.startswith('malformed_'))
    status = 'failed' if errors else 'partial' if gaps or malformed or not peaks else 'consistent_samples'
    summary = dict(status=status, windows=len(windows), bo_windows=sum(bool(w['peak']) for w in windows),
                   qualified_peaks=len(peaks), error_windows=errors, incomplete_windows=gaps,
                   batch_cleaned_peaks=sum(b['batch_cleaned'] for b in peaks),
                   measured=sum(b['measured'] for b in peaks), adopted=sum(b['adopted'] for b in peaks),
                   largest_stage_counts=dict(Counter(b['largest'][0] if len(b['largest']) == 1 else 'tie'
                                                     for b in peaks)),
                   longest_peak_id=max(valid, key=lambda w: w['peak']['elapsed_us'])['id'] if valid else None)
    return dict(sha256=sha256(raw).hexdigest(), expected_walk=walk, summary=summary,
                windows=windows, diagnostics=dict(diag))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='sealed cdc.raw with final record.json')
    parser.add_argument('--walk', type=int, choices=(0, 1, 2), help='expected nx-bo-walk boot argument')
    parser.add_argument('--ids', type=int, nargs='+', help='restrict the report to these gesture IDs')
    args = parser.parse_args()
    try:
        summary = {}
        raw = closed_raw(args.capture, summary)
        if raw.count(window.BOOT_LEASE) != 1:
            raise ValueError('Expected one 24A446 boot lease')
        report = analyze(raw, walk=args.walk, ids=args.ids)
        report['receipt'] = summary
    except (OSError, ValueError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0 if report['summary']['status'] == 'consistent_samples' else 1


if __name__ == '__main__':
    raise SystemExit(main())
