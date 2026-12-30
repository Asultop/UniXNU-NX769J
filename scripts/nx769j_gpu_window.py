#!/usr/bin/env python3
"""Compare selected Resident gestures and timed GPU counters from saved CDC boots.

Example:
  python3 -B scripts/nx769j_gpu_window.py baseline.raw --ids 326008 326009 \
      --compare candidate.raw --compare-ids 328008 328009

IDs are local to each boot. TL b joins TL l by (gesture, enqueue time).
The first new latch does not establish which pixels changed. GC perf counts
the global work seen during conversion windows, including concurrent clients.
GCPU v1 covers recent Begin entries and successful End return edges. Runtime
comes from XNU recount. Time off CPU can include blocking and scheduling.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys

if __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_pacing as pacing
import nx769j_display_rate as rate
from nx769j_cdc_boot import BOOT_LEASE

fps = pacing.fps
GM = re.compile(rb'NX769J GM id=(\d{1,10}) p=([01]) us=(\d{1,20}) ms=(\d{1,10}) '
                rb's=(\d+)/(\d+)/(\d+) g=(\d+)/(\d+) w=(\d+)/(\d+) m=(\d+)/(\d+)/(\d+) '
                rb'b=(\d+)/(\d+) l=(\d+)/(\d+) x=(\d+)/(\d+)/(\d+) '
                rb'slow=(\d+) e=(\d+) d=(\d+)(?=[\r\n])')
KINDS = ('submit', 'conversion_submit', 'wait', 'mapping', 'buffer_lifetime')
M2 = re.compile(rb'NX769J M2 id=(\d{1,10}) p=([01]) us=(\d{1,20}) dt=(\d{1,10}) kib=(\d{1,10}) '
                rb'fl=(\d{1,3}) t=(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10})/(\d{1,10}) '
                rb'sp=(\d{1,10}) rc=([a-f0-9]{1,8}) n=(\d{1,10})/(\d{1,10}) drop=(\d{1,10})(?=[\r\n])')
M21 = re.compile(rb'NX769J M21 id=(\d{1,10}) us=(\d{1,20}) dt=(\d{1,10}) lock=(\d{1,10}) '
                 rb'retire=(\d{1,10}) dispatch=(\d{1,10}) other=(\d{1,10}) fail=([01]) drop=(\d{1,10})(?=[\r\n])')
M4 = re.compile(rb'NX769J M4 id=(\d{1,10}) us=(\d{1,20}) dt=(\d{1,10}) take=(\d{1,20}) give=(\d{1,20}) '
                rb'lock=(\d{1,10}) retire=(\d{1,10}) post=(\d{1,10}) bo=(\d{1,20}) src=([0-3]) '
                rb'meta=(\d{1,20}) fail=([01]) drop=(\d{1,10})(?=[\r\n])')
M4P = re.compile(rb'NX769J M4P id=(\d{1,10}) us=(\d{1,20}) spans=(\d{1,10}) cache=(\d{1,10}) '
                 rb'table=(\d{1,10}) owner=(\d{1,10})(?=[\r\n])')
GAP = re.compile(rb'NX769J GAP id=(\d{1,10}) swap=(\d{1,10}) gap_us=(\d{1,10}) cpu_us=(-1|\d{1,10}) '
                 rb'calls=(\d{1,10}) wait_us=(\d{1,10}) obj_us=(\d{1,10}) submit_us=(\d{1,10}) '
                 rb'probe=(\d{1,10})/(\d{1,10}) drop=(\d{1,10})(?=[\r\n])')
GCPU = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GCPU id=(\d{1,10}) v=1 p=([01]) us=(\d{1,20}) '
                  rb'n=(\d+)/(\d+)/(\d+)/(\d+)/(\d+)/(\d+) t=(\d+)/(\d+)/(\d+) '
                  rb'x=(\d+)/(\d+)/([0-5])/(\d+)/(\d+) drop=(\d+)(?=\r?\n)')
CPU_RESULTS = ('same_thread', 'same_thread_skew', 'changed_thread', 'missing_tid',
               'runtime_regression', 'exceeds_bracket')
GW = re.compile(rb'NX769J GW id=(\d{1,10}) waits=(\d{1,10}) polls=(\d{1,20}) extended=(\d{1,20})(?=[\r\n])')
GCLK = re.compile(rb'NX769J GCLK id=(\d{1,10}) n=(\d{1,2}) armed=(\d{1,2}) '
                  rb'sel=([0-9a-f]{1,8}) ctl=([0-9a-f]{1,8}) '
                  rb'f=(\d{1,2})/(\d{1,10})/(\d{1,10}) r=(\d{1,2})/(\d{1,10})/(\d{1,10}) '
                  rb't=(\d{1,2})/(\d{1,10})/(\d{1,10})(?=[\r\n])')
# Only an entire, newline-delimited payload with an explicit ID and all fields.
RAW_MOVE = re.compile(rb'\n([1-9]\d{0,9}) phase=2 x=(0|[1-9]\d{0,9}) y=(0|[1-9]\d{0,9}) '
                      rb'us=([1-9]\d{0,19})(?=\r?\n)')
SWIPE = re.compile(rb'NX769J SWIPE id=(\d{1,10}) event=([a-z]+) us=(\d{1,20}) '
                   rb'samples=(\d{1,10})(?=\r?\n)')
PREFIX = re.compile(rb'(?:^|\n)\[ *(\d{1,14})\.(\d{6})\]: $')
POWER = re.compile(rb'(?m)^\[ *(\d{1,14})\.(\d{6})\]: NX769J (?:'
                   rb'LOCALVBAT n=\d+ sid=7 status=(\S+) mv=(\d+) code=([0-9a-f]{2}) irq=([0-9a-f]{2})|'
                   rb'FAN demand hot=-?\d+ sample=([01]) mv=(\d+) us=(\d+))(?=[\r\n])')
COUNTERS = {
    'gc': (re.compile(rate.PERF.pattern + rb'(?=[\r\n])'), b'NX769J GC perf n=', 16,
           ('wall_us', 'gpu_us', 'stamp_0', 'valid', 'stamp_2', 'stamp_3', 'stamp_4',
            'global_cache_us', 'global_submit_kib', 'global_acquire_kib', 'global_jobs')),
    'producer': (rate.PRODUCER, b'NX769J PRODUCER n=', 32,
                 ('scoped', 'issue_us', 'observe_us', 'retire_us', 'cp_us', 'valid')),
}


def _put(rows, key, value, diag, kind):
    if key not in rows:
        rows[key] = value
    elif rows[key] == value:
        diag[kind+'_echoes'] += 1
    elif rows[key] is not None:
        rows[key] = None
        diag[kind+'_conflicts'] += 1


def _first(ident, start, end, rows, clients, diag):
    row = next((r for r in rows if start <= r.swap <= r.us <= end and r.swap), None)
    if row is None:
        diag['no_new_latch'] += 1
        return None
    first = dict(latch_n=row.n, panel_frame=row.frame, enqueue_us=row.swap, latch_us=row.us,
                 down_to_enqueue_us=row.swap-start, enqueue_to_latch_us=row.us-row.swap,
                 down_to_latch_us=row.us-start, client_swap=None, begin_us=None, end_us=None,
                 down_to_begin_us=None, begin_to_end_us=None, end_to_enqueue_us=None)
    key = ident, row.swap
    value = clients.get(key)
    if value is None:
        status = 'conflicting_begin' if key in clients else 'missing_begin'
    else:
        _, client, begin, finished, queued, *_ = value
        first['client_swap'] = client
        if not 0 < finished <= queued:
            status = 'bad_end_clock'
        else:
            first.update(end_us=finished, end_to_enqueue_us=queued-finished)
            if not 0 < begin <= finished:
                status = 'bad_begin_clock' if begin else 'missing_begin'
            else:
                status = 'ok'
                # An in-progress swap can begin before contact and enqueue after.
                first.update(begin_us=begin, down_to_begin_us=begin-start, begin_to_end_us=finished-begin)
    first['status'] = status
    if status != 'ok':
        diag['first_'+status] += 1
    return first


def _clocks(data, hz):
    panel = rate.paired_panel(data)
    if panel and panel['published_hz'] != hz:
        raise ValueError('Requested Hz differs from the recorded panel mode')
    records = [dict(enabled=bool(int(on)), state=int(state, 16), hz=int(freq))
               for on, state, freq in dict.fromkeys(rate.CP_CLOCK.findall(data))]
    valid = (len(records) == 1 and records[0]['enabled'] and records[0]['state'] & 5 == 5
             and records[0]['hz'] == 19200000)
    return dict(panel=panel, cp_records=records, cp_qualified=valid,
                panel_verified=bool(panel and panel['verified_120'] and hz == 120))


def _mean(total, n):
    return round(total/n, 3) if n else None


def _extra(data, pattern, name, diag, hex_fields=()):
    records = {}
    diag[name+'_malformed'] = data.count(b'NX769J ' + name.upper().encode() + b' id=')
    for row in pattern.finditer(data):
        ident, *values = (int(v, 16 if i in hex_fields else 10) for i, v in enumerate(row.groups()))
        if not 0 < ident <= fps.U32 or max(values) > fps.U64:
            continue
        diag[name+'_malformed'] -= 1
        _put(records, ident, values, diag, name)
    return records


def _allocations(data, diag):
    rows = {}
    diag['m2_malformed'] = data.count(b'NX769J M2 id=')
    for match in M2.finditer(data):
        ident, group, start, *values = (int(v, 16 if k == 13 else 10) for k, v in enumerate(match.groups()))
        if not 0 < ident <= fps.U32 or not 0 < start <= fps.U64 or max(values) > fps.U32:
            continue
        diag['m2_malformed'] -= 1
        _put(rows, (ident, group), (start, *values), diag, 'm2')
    return rows


def _cpu_records(data, diag):
    records = {}
    if b'NX769J GCPU ' not in data:
        return records
    diag['gcpu_malformed'] = data.count(b'NX769J GCPU ')
    for match in GCPU.finditer(data):
        if any(len(s) > 10 for s in match.groups()[3:]):
            continue
        ident, phase, start, *values = map(int, match.groups())
        if not 0 < ident <= fps.U32 or not 0 < start <= fps.U64 or max(values) > fps.U32:
            continue
        diag['gcpu_malformed'] -= 1
        _put(records, (ident, phase), (start, *values), diag, 'gcpu')
    return records


def _runtime_bounds(wall, low, high):
    # Each sum is independently floored once. Non-running time includes
    # descheduling as well as sleep. It cannot be added to method times.
    return dict(wall_us=wall, cpu_floor_bounds_us=[low, high],
                off_cpu_floor_bounds_us=[max(0, wall-high-1), wall-low])


def _cpu_phase(row, phase, methods, clients, caller):
    """Only the first two result codes contribute CPU bounds. The second
    accounts for a raw delta above the gap but inside both sampling brackets.
    The peak includes all statuses and must independently match the client.
    """
    if not methods:
        return None
    start, counts = row[0], row[1:7]
    wall, low, high, swap, dt, why, lo, hi, lost = row[7:]
    stop = start + (methods['duration_ms'] + 1)*1000
    valid = counts[0] + counts[1]
    if (start != methods['start_us'] or not counts[why] or sum(counts) > len(clients) - int(not phase)
            or (caller and lost != caller['dropped_edges'])
            or (phase and counts[1]) or high > wall or low > high or hi > dt or lo > hi
            or max(wall, dt) >= stop-start or (not valid and wall)
            or (valid and wall >= valid * (dt+1))
            or (why >= 2 and hi) or (why == 1 and hi != dt)
            or (why < 2 and (dt > wall or lo > low or hi > high or hi-lo > high-low+1))
            or (why < 2 and valid == 1 and (wall, low, high) != (dt, lo, hi))):
        return None
    matches = [j for j, v in enumerate(clients) if v and v[1] == swap]
    if len(matches) != 1:
        return None
    j = matches[0]
    _, _, begin, end, queued, *_ = clients[j]
    if not start <= begin <= end <= queued < stop:
        return None
    peak = dict(swap=swap, result=CPU_RESULTS[why], wall_us=dt,
                runtime=_runtime_bounds(dt, lo, hi) if why < 2 else None)
    if phase:
        # Successful End is sampled after enqueue. TL b end is method entry.
        if begin+dt+1 < queued or begin+dt >= stop:
            return None
        peak.update(begin_to_end_entry_us=end-begin, end_entry_to_enqueue_us=queued-end,
                    enqueue_to_edge_estimate_us=max(0, begin+dt-queued))
    else:
        previous = clients[j-1] if j else None
        if (not previous or (swap-previous[1]) & fps.U32 != 1 or
                not 0 < previous[2] <= previous[3] <= previous[4] <= begin-dt or begin-dt < start):
            return None
        if dt > 16667:
            if (not caller or (caller['swap'], caller['gap_us'], caller['dropped_edges']) != (swap, dt, lost)
                    or caller['cpu_us'] != (hi if why == 0 else None)):
                return None
        elif caller:
            return None
        peak['enqueue_to_edge_estimate_us'] = begin-dt-previous[4]
    return dict(counts=dict(zip(CPU_RESULTS, counts)), samples=sum(counts), bounded=valid,
                same_thread_runtime=_runtime_bounds(wall, low, high) if valid else None, peak=peak,
                dropped_edges=lost, dropped_methods=methods['dropped'])


def _edge_runtime(records, ident, methods, clients, caller, diag):
    """Never infer a reason for the historical GAP -1 sentinel."""
    rows = [records.get((ident, p)) for p in (0, 1)]
    if not any(rows):
        return None
    if all(rows) and rows[0][-1] != rows[1][-1]:
        diag['gcpu_drop_mismatch'] += 1
        return None
    group = [v for (i, _), v in clients.items() if i == ident]
    result = {}
    for phase, name in enumerate(('gap', 'in_swap')):
        if rows[phase]:
            sample = _cpu_phase(rows[phase], phase, methods, group, caller)
            if sample:
                result[name] = sample
            else:
                diag['invalid_gcpu'] += 1
    return result or None


def _allocation_peak(row, methods, owner, diag):
    """The peak ends at dispatch, before unlock and disposal. GM includes both."""
    if not row:
        return None
    start, elapsed, kib, flags, limit, create, wire, clean, lock, dispatch, spans, rc, taken, count, dropped = row
    total = limit + create + wire + clean + lock + dispatch
    gm = methods and methods[owner]
    # The span sample and GM use separate try-locks. A sample crossing a
    # window edge may have no completed GM to corroborate it.
    built, adopted = bool(flags & 32), bool(flags & 64)
    if (not gm or dropped != methods['dropped'] or start < methods['start_us']
            or start + elapsed > min(fps.U64, methods['start_us'] + methods['duration_ms']*1000 + 1000)
            or not 0 <= elapsed - total <= 5 or not 0 < count <= gm['buffer_lifetime']['count']
            or elapsed > gm['buffer_lifetime']['sum_us'] or elapsed > gm['slowest']['us']
            # lock includes the try-lock and possible scheduling before it.
            # GM times only IOLockLock after a failed try-lock.
            or dispatch > gm['lock_hold_us'] or (rc and not gm['nonzero'])
            or kib < 256 or flags > 127 or not int(adopted and not rc) <= taken <= count
            or (taken == count and (not adopted or rc))
            or ((flags & (2 | 4 | 16)) and not flags & 8)
            or (built and ((flags & 29) != 12 or kib % 4))
            or (adopted and (not built or not flags & 2 or rc or not 0 < spans <= kib // 4))):
        diag['invalid_m2'] += 1
        return None
    return dict(start_us=start, through_dispatch_us=elapsed, kib=kib, flags=flags,
                pages_prepared=bool(flags & 8), pages_taken=bool(flags & 2),
                tables_prepared=built, tables_adopted=adopted, spans=spans, status=rc,
                limit_us=limit, create_us=create, wire_us=wire, walk_and_clean_us=clean,
                lock_interval_us=lock, dispatch_us=dispatch, rounding_us=elapsed-total,
                sampled_allocations=count, successful_adoptions=taken, dropped=dropped)


def _slow_submit(ident, row, methods, clients, diag):
    """Use temporal overlap only. GM does not expose the competing lock owner."""
    if not row:
        return None
    start, elapsed, lock, retire, dispatch, other, failed, dropped = row
    end = start + elapsed
    gap = elapsed - lock - retire - dispatch - other
    owner = methods and methods['compositor']
    if (not owner or max(row[1:]) > fps.U32 or end > fps.U64 or elapsed <= 8333
            or not 0 <= gap <= 3 or start < methods['start_us']
            or end > methods['start_us'] + methods['duration_ms'] * 1000 + 1000
            or methods['dropped'] != dropped or owner['nonzero'] < failed
            or owner['submit']['max_us'] < elapsed or lock > owner['lock_wait_us']
            or retire + dispatch > owner['lock_hold_us']):
        diag['invalid_m21'] += 1
        return None
    overlap = []
    for (i, q), client in clients.items():
        if i != ident or not client:
            continue
        _, swap, begin, finish, *_ = client
        dt = min(finish, end) - max(begin, start)
        if 0 < begin <= finish <= q and dt > 0:
            overlap.append(dict(swap=swap, us=dt))
    result = dict(start_us=start, end_us=end, elapsed_us=elapsed,
                  lock_wait_us=lock, retire_sleep_us=retire, dispatch_us=dispatch,
                  other_us=other, rounding_us=gap, failed=bool(failed), dropped=dropped,
                  swap_overlap=overlap)
    if methods['other']:
        peak = methods['other']['slowest']
        # GM floors both the absolute start and the relative end time.
        # Also account for the sub-microsecond part of the call duration.
        lo = methods['start_us'] + peak['end_offset_ms'] * 1000
        hi = lo + 1000
        first, last = lo - peak['us'] - 1, hi - peak['us']
        if (peak['method'] and peak['us'] and first < end and hi > start
                and last >= methods['start_us']):
            result['other_peak'] = dict(method=peak['method'], elapsed_us=peak['us'],
                                        start_range_us=[max(methods['start_us'], first), last],
                                        end_range_us=[lo, hi], guaranteed_overlap=last < end and lo > start)
    return result


def _slow_free(row, methods, submit, diag):
    """Decode the other clients' longest free with its own measured mutex interval."""
    if not row:
        return None
    start, elapsed, take, give, lock, retire, post, size, source, meta, failed, dropped = row
    end = start + elapsed
    other = methods and methods['other']
    if (not other or max(elapsed, lock, retire, post, dropped) > fps.U32 or end > fps.U64
            or not methods['start_us'] <= start <= take <= give <= end + 1
            or end > methods['start_us'] + methods['duration_ms'] * 1000 + 1000
            or lock > take - start + 1 or retire > give - take + 1 or abs(give + post - end) > 1
            or methods['dropped'] != dropped or other['nonzero'] < failed
            or not other['buffer_lifetime']['count'] or other['buffer_lifetime']['sum_us'] < elapsed
            or lock > other['lock_wait_us'] or give - take > other['lock_hold_us'] + 1
            or bool(source) != bool(size) or (meta and not source)
            or elapsed > other['slowest']['us']
            or (other['slowest']['method'] == 4 and elapsed != other['slowest']['us'])):
        diag['invalid_m4'] += 1
        return None
    span = give - take
    result = dict(start_us=start, elapsed_us=elapsed, take_us=take, give_us=give, lock_wait_us=lock,
                  retire_sleep_us=retire, post_us=post, locked_span_us=span,
                  buffer_bytes=size, source=('none', 'owned', 'imported', 'pool')[source],
                  detached_metadata_bytes=meta, failed=bool(failed), dropped=dropped)
    if submit:
        # The M21 clock starts at entry, before lock acquisition starts.
        # The lock wait cannot occupy the entire call. Retirement sleeps
        # can also release the mutex during the M4 span.
        overlap = max(0, min(submit['end_us'], give) - max(submit['start_us'], take))
        result['submit_span_overlap_us'] = overlap
        result['possible_lock_wait_overlap_us'] = min(overlap, submit['lock_wait_us'])
    return result


def _free_phases(row, free, diag):
    """Attach accounting only to the same successful, uninterrupted owned free."""
    if not row:
        return None
    start, spans, cache, table, owner = row
    measured = cache + table + owner
    if (not free or free['start_us'] != start or free['retire_sleep_us'] or
            free['failed'] or free['dropped'] or free['source'] != 'owned' or
            not free['detached_metadata_bytes'] or not 0 < spans <= free['buffer_bytes'] // 4096 or
            max(row[1:]) > fps.U32 or measured > free['locked_span_us'] + 1):
        diag['invalid_m4p'] += 1
        return None
    return dict(spans=spans, cache_acquire_us=cache, smmu_update_us=table,
                owner_clear_us=owner, unclassified_us=max(0, free['locked_span_us'] - measured))


def _clock_audit(row, votes, qualified, diag):
    """Each bin sums CP cycles and paired 19.2 MHz XO ticks under one ACK level."""
    if not row:
        return None
    attempts, armed, selector, control, *bins = row
    valid = sum(bins[::3])
    if (not votes or not qualified or not valid <= armed <= attempts <= 16 or
            (valid and (selector != 0 or control != 1))):
        diag['invalid_gclk'] += 1
        return None
    result = dict(attempts=attempts, armed=armed, valid=valid, selector=selector, control=control)
    for i, level in enumerate(('floor', 'render', 'touch')):
        n, cycles, ticks = bins[3*i:3*i+3]
        if (not 9600*n <= ticks <= 960000*n or not n <= cycles <= 64*ticks or
                (n and not votes[level])):
            diag['invalid_gclk'] += 1
            return None
        result[level] = dict(jobs=n, cp_cycles=cycles, xo_ticks=ticks,
                             cp_effective_mhz=round(cycles*96/(ticks*5), 3) if ticks else None)
    return result


def _polling(row, methods, diag):
    if not row:
        return None
    waits, pauses, extended = row
    if not methods or not waits or waits != methods['compositor']['wait']['count'] or extended > pauses:
        diag['unmatched_gw'] += 1
        return None
    return dict(waits=waits, pauses=pauses, extended=extended, pauses_per_wait=_mean(pauses, waits))


def _prebegin(ident, start, end, moves, clients, by_enqueue, sample, methods, diag, hz):
    """Match adjacent client swaps. A new enqueue can start before prior confirmation."""
    rows = [v for (i, q), v in clients.items() if i == ident and start <= q <= end]
    counts = Counter(v[1] for v in rows if v)
    spans, moving = [], []
    caller = None
    for a, b in zip(rows, rows[1:]):
        if (not a or not b or counts[a[1]] != 1 or counts[b[1]] != 1 or
                (b[1]-a[1]) & fps.U32 != 1 or not 0 < a[2] <= a[3] <= a[4] <= b[2] <= b[3] <= b[4]):
            diag['excluded_prebegin'] += 1
            continue
        gap = b[2]-a[4]
        previous, current = by_enqueue.get(a[4]), by_enqueue.get(b[4])
        jobs = b[6]-a[6] if 0 < a[5] <= a[3] and b[2] <= b[5] <= b[3] and b[6] >= a[6] else None
        spans.append(dict(swap=b[1], previous_swap=a[1], previous_enqueue_us=a[4], begin_us=b[2],
                          gap_us=gap, begin_to_end_us=b[3]-b[2], jobs=jobs,
                          moves=sum(a[4] < t <= b[2] for t in moves),
                          previous_latch_to_begin_us=b[2]-previous.us if previous else None))
        if previous and current and previous.us < current.us <= end:
            beats = (current.frame-previous.frame) & fps.U32
            elapsed = current.us-previous.us
            if ((current.n-previous.n) & fps.U32 == 1 and beats and
                    abs(beats*1e6/hz-elapsed) <= 1e6/hz+elapsed*.01 and
                    any(previous.us < t <= current.us for t in moves)):
                moving.append((gap, b[3]-b[2], b[2]-previous.us, b[4]-a[4]))
        if sample and sample[0] == b[1] and methods:
            swap, wall, cpu, calls, wait, obj, submit, busy, probes, lost = sample
            t = methods['start_us']
            if (max(sample) <= fps.U32 and 16667 < wall <= gap and cpu <= wall and busy <= probes and
                    wait+obj+submit <= wall and (calls or not wait+obj+submit) and
                    t <= b[2]-wall <= b[2] < t + (methods['duration_ms']+1)*1000):
                caller = dict(swap=swap, gap_us=wall, cpu_us=cpu if cpu >= 0 else None, calls=calls,
                              wait_us=wait, obj_us=obj, submit_us=submit, busy=busy, probes=probes,
                              dropped_edges=lost, dropped_methods=methods['dropped'])
    if sample and not caller:
        diag['unmatched_gap'] += 1
    return dict(intervals=len(spans), median_us=statistics.median(v['gap_us'] for v in spans) if spans else None,
                peak=max(spans, key=lambda s: s['gap_us'], default=None), caller=caller), moving


def _pipeline(rows, hz):
    """Both enqueues and both confirmations must belong to the same contact."""
    short = [v for v in rows if v[0]*hz <= 1000000]
    return dict(intervals=len(rows), short_gaps=len(short),
                late_enqueue_after_short_gap=sum(v[3]*hz > 1000000 for v in short),
                begin_before_previous_latch=sum(v[2] < 0 for v in rows),
                begin_to_end_over_period=sum(v[1]*hz > 1000000 for v in rows),
                begin_to_end_median_us=statistics.median(v[1] for v in rows) if rows else None,
                previous_latch_to_begin_median_us=statistics.median(v[2] for v in rows) if rows else None)


def _snapshots(data, kind, diag):
    pattern, marker, _, _ = COUNTERS[kind]
    known, timed = {}, {}
    diag[kind+'_malformed'] = data.count(marker)
    for match in pattern.finditer(data):
        if any(len(v) > 20 for v in match.groups()):
            continue
        n, *values = map(int, match.groups())
        if not 0 < n <= fps.U32 or max(values) > fps.U64:
            continue
        diag[kind+'_malformed'] -= 1
        _put(known, n, values, diag, kind)
        stamp = PREFIX.search(data[max(0, match.start()-40):match.start()])
        if stamp:
            t = int(stamp[1])*1000000 + int(stamp[2])
            if n in timed and timed[n] != t:
                known[n] = None
                diag[kind+'_clock_conflicts'] += 1
            else:
                timed[n] = t
    diag[kind+'_untimed_only'] = len(known.keys()-timed.keys())
    # Wire order makes a clock regression visible. Never sort by sequence
    # to repair a reset or give an untimed echo its neighbour's timestamp.
    return [(t, n, known[n]) for n, t in timed.items()]


def _delta(records, kind, start, end, cp_qualified):
    _, _, stride, names = COUNTERS[kind]
    selected = [(t, n, v) for t, n, v in records if start <= t <= end]
    result = dict(status='insufficient', snapshots=len(selected))
    if not selected:
        return result
    first, last = selected[0], selected[-1]
    result.update(first_us=first[0], first_n=first[1], last_us=last[0], last_n=last[1])
    prev = None
    for t, n, v in selected:
        if v is None:
            return dict(result, status='conflict')
        if ((kind == 'gc' and sum(v[2:7]) != n) or
                (kind == 'producer' and max(v[0], v[-1]) > n)):
            return dict(result, status='invalid_counts')
        if prev:
            prior_t, prior_n, prior = prev
            if t <= prior_t or n <= prior_n or any(y < x for x, y in zip(prior, v)):
                return dict(result, status='counter_or_clock_regression')
            if n > (prior_n//stride+1)*stride:
                return dict(result, status='missing_snapshot')
            changes = dict(zip(names, (y-x for x, y in zip(prior, v))))
            if (max(changes['valid'], changes.get('scoped', 0)) > n-prior_n or
                    bool(changes['valid']) != bool(changes.get('gpu_us', changes.get('cp_us')))):
                return dict(result, status='invalid_delta')
        prev = t, n, v
    if len(selected) < 2:
        return result
    count = last[1]-first[1]
    delta = dict(zip(names, (y-x for x, y in zip(first[2], last[2]))))
    result.update(status='ok', delta=delta, elapsed_us=last[0]-first[0])
    if kind == 'gc':
        result.update(conversions=count, per_conversion={k: _mean(delta[k], count)
                      for k in names if k == 'wall_us' or k.startswith('global_')})
    else:
        result.update(jobs=count, per_job={k: _mean(delta[k], count)
                      for k in ('issue_us', 'observe_us', 'retire_us')})
    cp = delta['gpu_us' if kind == 'gc' else 'cp_us']
    result['cp_us_per_valid'] = _mean(cp, delta['valid']) if cp_qualified else None
    return result


def _methods(data, diag):
    groups = {}
    diag['malformed_methods'] = data.count(b'NX769J GM id=')
    for match in GM.finditer(data):
        if any(len(x) > 20 for x in match.groups()):
            continue
        ident, owner, start, duration, *v = map(int, match.groups())
        if not ident or ident > fps.U32 or not start or start+duration*1000 > fps.U64 or max(v) > fps.U32:
            continue
        calls = [v[0:3], v[3:5], v[5:7], v[7:10], v[10:12]]
        waited, held, method, longest, finished, slow, errors, dropped = v[12:]
        total = sum(item[0] for item in calls)
        if (max(slow, errors) > total or finished > duration or bool(method) != bool(total)
                or method not in (0, 2, 3, 4, 5, 6, 13, 14, 16, 19, 21)
                # Mainline records Flex in Submit and has no historical Owned flag.
                or (method == 21 and (not calls[0][0] or calls[0][2] != longest or calls[1][0]))
                or any((not c[0] and c[1]) or (len(c) == 3 and c[2] > c[1]) for c in calls)):
            continue
        diag['malformed_methods'] -= 1
        values = dict(lock_wait_us=waited, lock_hold_us=held, slow=slow, nonzero=errors,
                      slowest=dict(method=method, us=longest, end_offset_ms=finished))
        for name, (n, us, *peak) in zip(KINDS, calls):
            values[name] = dict(count=n, sum_us=us, mean_us=_mean(us, n))
            if peak:
                values[name]['max_us'] = peak[0]
        _put(groups, (ident, owner), ((start, duration, dropped), values), diag, 'methods')
    return groups


def _method_group(records, ident, start, end, stop, diag):
    owner, other = records.get((ident, 1)), records.get((ident, 0))
    if owner is None:
        diag['missing_compositor'] += 1
        return None
    if (ident, 0) in records and (other is None or other[0] != owner[0]):
        diag['mismatched_method_pair'] += 1
        return None
    t, duration, dropped = owner[0]
    if not start <= t <= end or t + duration*1000 > stop:
        diag['unmatched_methods'] += 1
        return None
    # p=0 is omitted when no other clients were observed. A missing line
    # cannot distinguish inactivity from a damaged record.
    return dict(start_us=t, duration_ms=duration, dropped=dropped,
                compositor=owner[1], other=other[1] if other else None)


def _summary(gestures):
    votes = [g['vote_polls'] for g in gestures if 'vote_polls' in g]
    methods = [g['methods'] for g in gestures if g['methods']]
    result = dict(vote_windows=len(votes), method_windows=len(methods), votes=None, compositor=None)
    # Avoid comparing partial sets when a group is absent in one boot.
    if len(votes) == len(gestures):
        keys = set.intersection(*(set(v) for v in votes)) - {'start_us', 'duration_ms'}
        result['votes'] = {key: sum(v[key] for v in votes) for key in sorted(keys)}
    if len(methods) == len(gestures):
        clients = [m['compositor'] for m in methods]
        result['dropped'] = sum(m['dropped'] for m in methods)
        totals = {key: sum(v[key] for v in clients)
                  for key in ('lock_wait_us', 'lock_hold_us', 'slow', 'nonzero')}
        for name in KINDS:
            n = sum(c[name]['count'] for c in clients)
            us = sum(c[name]['sum_us'] for c in clients)
            totals[name] = dict(count=n, sum_us=us, mean_us=_mean(us, n))
        result['compositor'] = totals
    return result


def _supply(data):
    # These are observations, not proof of subsequent policy admission.
    samples = []
    for s, us, state, voltage, code, irq, fresh, demand, duration in POWER.findall(data):
        if state:
            mv, raw = int(voltage), int(code, 16)
            valid = (state == b'valid' and not int(irq, 16) & 7 and
                     0 < raw < 127 and raw*49827//1000 == mv)
        else:
            mv = int(demand)
            valid = fresh == b'1' and 0 < mv <= 6279 and int(duration) <= 100000
        samples.append(dict(us=int(s)*1000000+int(us), source='periodic' if state else 'demand',
                            mv=mv if valid else None))
    return sorted(samples, key=lambda x: x['us'])


def analyze(blob, ids, hz=120, tail_ms=0):
    if not ids or any(not 0 < i <= fps.U32 for i in ids) or len(ids) != len(set(ids)):
        raise ValueError('Expected unique positive gesture IDs')
    if not 0 <= tail_ms <= 2000:
        raise ValueError('Counter tail must be 0 to 2000 ms')
    if blob.count(BOOT_LEASE) > 1:
        raise ValueError('Supply a single boot per capture')
    data = fps.timeline_console(blob)
    clocks = _clocks(data, hz)
    report = pacing.analyze(data, ids, hz)
    diag = Counter()
    points, latches = fps._records(data, -1, Counter())
    by_enqueue, pipeline = {}, []
    for latch in latches:
        if latch.swap:
            _put(by_enqueue, latch.swap, latch, diag, 'enqueue')
    contacts = [c for c in fps._contacts(points, Counter()) if c[0] in ids]
    if [c[0] for c in contacts] != list(ids):
        raise ValueError('Requested gestures must occur once, in chronological order')
    clients = {}
    for match in pacing.BEGIN.finditer(data):
        row = tuple(map(int, match.groups()))
        if max(row[:2]) <= fps.U32 and max(row[2:]) <= fps.U64:
            _put(clients, (row[0], row[4]), row, diag, 'client')
    methods = _methods(data, diag)
    allocations = _allocations(data, diag)
    gaps = _extra(data, GAP, 'gap', diag)
    runtime = _cpu_records(data, diag)
    polls = _extra(data, GW, 'gw', diag)
    gclks = _extra(data, GCLK, 'gclk', diag, hex_fields=(3, 4))
    slow_submits = _extra(data, M21, 'm21', diag)
    slow_frees = _extra(data, M4, 'm4', diag)
    free_phases = _extra(data, M4P, 'm4p', diag)
    supply = _supply(data)
    records = {kind: _snapshots(data, kind, diag) for kind in COUNTERS}
    def counters(start, end):
        return {kind: _delta(values, kind, start, end, clocks['cp_qualified'])
                for kind, values in records.items()}

    for gesture, (ident, start, end, moves, stop) in zip(report['gestures'], contacts):
        votes = gesture.get('vote_polls')
        if votes and votes['start_us'] + votes['duration_ms']*1000 > stop:
            gesture.pop('vote_polls')
            diag['vote_crosses_next_down'] += 1
        if 'vote_polls' not in gesture:
            diag['missing_votes'] += 1
        prior = [p for p in supply if start-6500000 <= p['us'] <= start]
        gesture['sid7'] = prior[-1:] + [p for p in supply if start < p['us'] <= end]
        path = [v for (t, finger), v in points if v and finger == ident and start <= t <= end]
        trace = hashlib.sha256(json.dumps(path, separators=(',', ':')).encode()).hexdigest()
        gesture.update(down_us=start, up_us=end, points=len(path), trajectory_sha256=trace,
                       start_xy=path[0][1:], end_xy=path[-1][1:],
                       methods=_method_group(methods, ident, start, end, stop, diag),
                       contact_counters=counters(start, end),
                       first=_first(ident, start, end, latches, clients, diag))
        gesture['polling'] = _polling(polls.get(ident), gesture['methods'], diag)
        gesture['method2'] = {
            key: _allocation_peak(allocations.get((ident, group)), gesture['methods'], key, diag)
            for group, key in enumerate(('other', 'compositor'))}
        gesture['method21'] = _slow_submit(ident, slow_submits.get(ident), gesture['methods'], clients, diag)
        gesture['method4'] = _slow_free(slow_frees.get(ident), gesture['methods'], gesture['method21'], diag)
        gesture['method4_phases'] = _free_phases(free_phases.get(ident), gesture['method4'], diag)
        gesture['clock_audit'] = _clock_audit(gclks.get(ident), gesture.get('vote_polls'),
                                              clocks['cp_qualified'], diag)
        gesture['prebegin'], matched = _prebegin(ident, start, end, moves, clients, by_enqueue,
                                                gaps.get(ident), gesture['methods'], diag, hz)
        edges = _edge_runtime(runtime, ident, gesture['methods'], clients, gesture['prebegin']['caller'], diag)
        if edges:
            gesture['edge_runtime'] = edges
        pipeline.extend(matched)
    report['contact_pipeline'] = _pipeline(pipeline, hz)
    if not clocks['cp_qualified']:
        for group in [report['moving'], *report['gestures']]:
            group['us'].pop('one_job_cp', None)
    lo, hi = contacts[0][1], contacts[-1][2]+tail_ms*1000
    if hi > fps.U64 or any(v and v[0] == 1 and lo <= t <= hi and i not in ids
                           for (t, i), v in points):
        raise ValueError('Counter window overlaps another contact or clock overflow')
    report['counter_window'] = dict(start_us=lo, end_us=hi, tail_ms=tail_ms,
        scope='Timed snapshots inside the full gesture span, including gaps. '
              'GC global fields include other clients during conversion windows.',
        **counters(lo, hi))
    report.update(sha256=hashlib.sha256(blob).hexdigest(), ids=list(ids), clocks=clocks,
                  summary=_summary(report['gestures']),
                  window_diagnostics=dict(diag))
    return report


def _change(a, b):
    return round(b-a, 3) if a is not None and b is not None else None


def _wire_points(blob, report):
    """Keep raw byte offsets. A prefix split or a partial field never creates a TL point."""
    if hashlib.sha256(blob).hexdigest() != report['sha256']:
        raise ValueError('Touch audit requires the exact analyzed capture')
    points = {}
    for match in fps.POINT.finditer(blob):
        ident, phase, x, y, time = map(int, match.groups())
        point = (ident, time, phase, x, y)
        if point in points:
            points[point][1] = match.start()
        else:
            points[point] = [match.start(), match.start()]
    return points, list(RAW_MOVE.finditer(blob)), list(SWIPE.finditer(blob))


def _confirmed_path(wire, gesture, samples):
    points, _, replies = wire
    ident = gesture['id']
    path = [p for p in points if p[0] == ident]
    if (len(path) != gesture['points'] or len(path) < 2 or
            path[0][1:3] != (gesture['down_us'], 1) or path[-1][1:3] != (gesture['up_us'], 3) or
            any(a[1] >= b[1] or points[a][1] >= points[b][0] for a, b in zip(path, path[1:]))):
        return None
    digest = hashlib.sha256(json.dumps([p[2:] for p in path], separators=(',', ':')).encode()).hexdigest()
    if digest != gesture['trajectory_sha256']:
        return None
    acks = [m for m in replies if int(m[1]) == ident]
    if len({m.groups() for m in acks}) != 1 or acks[0].start() <= points[path[-1]][1]:
        return None
    ack = acks[0]
    if ack[2] != b'end' or not path[-1][1] <= int(ack[3]) <= fps.U64 or int(ack[4]) != samples:
        return None
    return path


def _raw_difference(short_wire, short, long_wire, long, side):
    """Audit one missing movement payload. Never splice it into the measured trajectory."""
    if long['points'] != short['points'] + 1:
        return None
    points, fragments, _ = short_wire
    rows = [m for m in fragments if int(m[1]) == short['id']]
    if len(rows) != 1 or any(int(m[1]) == long['id'] for m in long_wire[1]):
        return None
    row = rows[0]
    _, x, y, t = map(int, row.groups())
    a = _confirmed_path(short_wire, short, long['points'])
    b = _confirmed_path(long_wire, long, long['points'])
    if not a or not b or max(x, y) > fps.U32:
        return None
    index = next((i for i in range(1, len(a)) if a[i-1][1] < t < a[i][1]), None)
    if index is None:
        return None
    prev, nxt = a[index-1], a[index]
    lo, hi = points[prev][1], points[nxt][0]
    if not lo < row.start(1) < hi or any(lo < p[0] < hi for p in points.values()):
        return None
    if (b[index][2:] != (2, x, y) or b[index][2:] in (b[index-1][2:], b[index+1][2:]) or
            any(p[2:] != b[i + int(i >= index)][2:] for i, p in enumerate(a))):
        return None
    return dict(side=side, raw_offset=row.start(1), raw_line=row[0][1:].decode('ascii'),
                phase=2, x=x, y=y, us=t, adjacent_us=[prev[1], nxt[1]], samples=long['points'])


def audit_touch(left_blob, baseline, right_blob, candidate):
    """Report strict matches and independent wire evidence without computing a performance delta."""
    if len(baseline['gestures']) != len(candidate['gestures']) or baseline['hz'] != candidate['hz']:
        raise ValueError('Gesture count or panel mode mismatch')
    left, right = _wire_points(left_blob, baseline), _wire_points(right_blob, candidate)
    pairs = []
    for a, b in zip(baseline['gestures'], candidate['gestures']):
        strict = a['trajectory_sha256'] == b['trajectory_sha256']
        pair = dict(ids=[a['id'], b['id']], points=[a['points'], b['points']], strict=strict)
        if not strict:
            fragment = (_raw_difference(right, b, left, a, 'candidate') if b['points'] < a['points']
                        else _raw_difference(left, a, right, b, 'baseline'))
            if fragment:
                pair['fragment'] = fragment
        pairs.append(pair)
    strict = sum(p['strict'] for p in pairs)
    fragments = sum('fragment' in p for p in pairs)
    return dict(strict_pairs=strict, fragment_pairs=fragments, unresolved_pairs=len(pairs)-strict-fragments,
                pairs=pairs)


def _differences(a, b, keys):
    if not a or not b:
        return None
    return {k: _change(a.get(k), b.get(k)) for k in keys}


def compare(baseline, candidate):
    """Use the same ordered trajectories. All counter deltas stay inside one boot."""
    a, b = baseline, candidate
    if len(a['gestures']) != len(b['gestures']) or a['hz'] != b['hz']:
        raise ValueError('Gesture count or panel mode mismatch')
    left, right = a['counter_window'], b['counter_window']
    if left['tail_ms'] != right['tail_ms']:
        raise ValueError('Counter tail mismatch')
    conditions = set()
    if not all(x['clocks']['cp_qualified'] for x in (a, b)):
        conditions.add('cp_clock_unqualified')
    if not all(x['clocks']['panel_verified'] for x in (a, b)):
        conditions.add('panel_rate_unverified')
    pairs = []
    for x, y in zip(a['gestures'], b['gestures']):
        if x['trajectory_sha256'] != y['trajectory_sha256']:
            raise ValueError(f"Different or incomplete touch traces for {x['id']} and {y['id']}")
        pair = dict(ids=[x['id'], y['id']], duration_us=[g['up_us']-g['down_us'] for g in (x, y)],
                    confirmed_fps=_change(x['confirmed_fps'], y['confirmed_fps']),
                    first_us=_differences(x['first'], y['first'],
                        ('down_to_begin_us', 'begin_to_end_us', 'end_to_enqueue_us',
                         'enqueue_to_latch_us', 'down_to_latch_us')))
        if any(g['first'] is None or g['first']['status'] != 'ok' for g in (x, y)):
            conditions.add('incomplete_first_frame')
        if abs(pair['duration_us'][0]-pair['duration_us'][1])*a['hz'] > 1000000:
            conditions.add('contact_durations_differ_over_one_beat')
        levels = [sorted({p['mv'] for p in g['sid7'] if p['mv'] is not None}) for g in (x, y)]
        pair['sid7_mv'] = levels
        if not all(levels):
            conditions.add('supply_context_missing')
        elif levels[0] != levels[1]:
            conditions.add('supply_context_differs')
        pair['vote_counts'] = [[g['vote_polls'][k] for k in ('floor', 'render', 'touch')]
                               if 'vote_polls' in g else None for g in (x, y)]
        if all(pair['vote_counts']):
            u, v = pair['vote_counts']
            if any(m*sum(v) != n*sum(u) for m, n in zip(u, v)):
                conditions.add('vote_mix_differs')
        pairs.append(pair)
    for kind in COUNTERS:
        if left[kind]['status'] != 'ok' or right[kind]['status'] != 'ok':
            conditions.add(kind+'_delta_unavailable')
    votes = [x['summary']['votes'] for x in (a, b)]
    floor = [round(v['floor']/v['samples'], 5) if v else None for v in votes]
    if not all(votes):
        conditions.add('incomplete_votes')
    elif any(votes[0][k]*votes[1]['samples'] != votes[1][k]*votes[0]['samples']
             for k in ('floor', 'render', 'touch')):
        conditions.add('vote_mix_differs')
    methods = [r['summary']['compositor'] for r in (a, b)]
    if not all(methods):
        conditions.add('incomplete_methods')
    if any(r['summary'].get('dropped') for r in (a, b)):
        conditions.add('method_samples_dropped')
    means = [{k: v['mean'] for k, v in r['moving']['us'].items()} for r in (a, b)]
    return dict(direction='candidate minus baseline', conditions=sorted(conditions), pairs=pairs,
                floor_poll_share=floor,
                confirmed_fps=_change(a['moving']['confirmed_fps'], b['moving']['confirmed_fps']),
                moving_mean_us=_differences(*means, ('swap_begin_to_end', 'one_job_cp', 'producer_check',
                                                    'conversion', 'enqueue_interval', 'post_to_confirmation')),
                compositor_mean_us=_differences(*[{k: m[k]['mean_us'] for k in KINDS} if m else None
                                                   for m in methods], KINDS),
                gc_per_conversion=_differences(left['gc'].get('per_conversion'), right['gc'].get('per_conversion'),
                    ('wall_us', 'global_cache_us', 'global_submit_kib', 'global_acquire_kib', 'global_jobs')),
                producer_per_job=_differences(left['producer'].get('per_job'), right['producer'].get('per_job'),
                    ('issue_us', 'observe_us', 'retire_us')))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--ids', required=True, nargs='+', type=int)
    parser.add_argument('--compare', type=Path)
    parser.add_argument('--compare-ids', nargs='+', type=int)
    parser.add_argument('--audit-touch', action='store_true',
                        help='check raw movement fragments separately, without a performance comparison')
    parser.add_argument('--hz', type=int, choices=(60, 120), default=120)
    parser.add_argument('--tail-ms', type=int, default=0, help='extend only the group counter window after last up')
    args = parser.parse_args()
    if bool(args.compare) != bool(args.compare_ids):
        parser.error('Supply --compare and --compare-ids together')
    if args.audit_touch and not args.compare:
        parser.error('--audit-touch requires both captures')
    try:
        left = args.capture.read_bytes()
        a = analyze(left, args.ids, args.hz, args.tail_ms)
        if args.compare:
            right = args.compare.read_bytes()
            b = analyze(right, args.compare_ids, args.hz, args.tail_ms)
            if args.audit_touch:
                a = dict(touch_audit=audit_touch(left, a, right, b), baseline=a, candidate=b)
            else:
                a = dict(comparison=compare(a, b), baseline=a, candidate=b)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(a, indent=2))


if __name__ == '__main__':
    main()
