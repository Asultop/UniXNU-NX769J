#!/usr/bin/env python3
"""Audit observed 24A446 Resident direct scanout in a closed CDC capture."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from nx769j_cdc_boot import BOOT_LEASE
from nx769j_display_rate import PIXEL, SCAN, pixel_proofs
from nx769j_display_widget_trace import closed_raw
from nx769j_frame_cost import COST_RE
from nx769j_swap_timing import WAIT
from nx769j_ui_fps import DETAIL, LATCH, U32, U64, timeline_console


# The worker sequence and the confirmed flip number are independent domains.
# Preserve record order for handoffs. A status reader samples counters separately.
TOKEN = re.compile(rb'NX769J (DIRECT|PIXEL|SCAN|FLUSH|QUEUE|LEASE|PRESENT|RECHECK|'
                   rb'COST|TL [ldw]|GC failure|GPU drain)(?= |[\r\n]|$)')
STAMP = re.compile(rb'\[ *(\d{1,10})\.(\d{6})\]: *$')
EDL_READY = re.compile(rb'\r\nNX769J EDL READY ([0-9a-f]{16})\r\n')
EDL_STOPPING = re.compile(rb'\r\nNX769J EDL STOPPING ([0-9a-f]{16})\r\n')
EDL_QUIESCED = re.compile(rb'\r\nNX769J EDL QUIESCED ([0-9a-f]{16}) ([0-9a-f]{16})\r\n')
STATE = rb'front=(-1|[012]) pending=(-1|[012]) lease=(-1|[012])'
FORMS = {
    'resident': rb'DIRECT resident=([01]) panel_hz=(\d+) mask=([0-9a-f]+)',
    'mapped': rb'DIRECT mapped slot=([012]) bytes=(\d+)',
    'confirmed': (rb'DIRECT confirmed=(\d+) slot=([012]) frame=(\d+) us=(\d+) '
                  rb'post_us=(\d+) panel_hz=(\d+) intervals=(\d+) fps_milli=(\d+)'),
    'posts': rb'DIRECT posts=(\d+) confirmed=(\d+) pending=([01])',
    'paused': rb'DIRECT paused ' + STATE,
    'restored': rb'DIRECT restored frame=(\d+) off=([01])',
    'resumed': rb'DIRECT resumed slot=([012])',
    'off': rb'DIRECT off=([a-z]+) ' + STATE,
    'fallback': rb'DIRECT fallback slot=([012]) status=(\d+)',
    'quarantine': rb'DIRECT quarantine slot=(-1|[012]) status=([0-9a-f]+)',
    'map_failed': rb'DIRECT map failed slot=([012])',
    'failure': rb'GC failure stage=(\d+) sequence=(\d+)',
    'queue': rb'QUEUE swaps=(\d+) retired=(\d+) full=(\d+) timeouts=(\d+) wakes=(\d+) missed=(\d+)',
    'lease': (rb'LEASE issue=(\d+) timing=(\d+) reply=(\d+) reserved=([0-3]) '
              rb'asked=([0-3]) done=([0-3]) fail=([01]) off=([01])'),
    'present': rb'PRESENT offers=(\d+) completions=(\d+) copies=(\d+) panel_hz=(\d+)',
    'staging': (rb'PRESENT offers=(\d+) completions=(\d+) fps_milli=(\d+) panel_hz=(\d+) '
                rb'waits=(\d+) deferred=(\d+) cpu=(\d+) copy_us=(\d+)'),
    'recheck': rb'RECHECK armed=(\d+) signals=(\d+) resumes=(\d+)',
    'drain': rb'GPU drain parked=([01]) result=([01]) issued=(\d+) hardware=(\d+) elapsed_ms=(\d+)',
}
PATTERNS = {key: re.compile(b'NX769J ' + value + rb'(?=[\r\n])') for key, value in FORMS.items()}
PATTERNS.update(pixel=PIXEL, scan=SCAN, cost=COST_RE, latch=LATCH, detail=DETAIL, wait=WAIT)
HEX = {'pixel': (5, 6, 7), 'scan': (3,), 'resident': (2,), 'quarantine': (1,)}
WIDE = {'queue': range(6), 'lease': (0, 1), 'recheck': range(3), 'confirmed': (3, 4, 7),
        'staging': (2, 7), 'cost': (0, 1), 'latch': (2, 6), 'detail': (1, 2, 3, 4),
        'wait': (2, 3), 'failure': (1,)}
SNAPSHOTS = {
    'queue': 'swaps retired full timeouts wakes missed',
    'posts': 'posts confirmed pending',
    'lease': 'issue timing reply reserved asked done fail off',
    'present': 'offers completions copies panel_hz',
    'staging': 'offers completions fps_milli panel_hz waits deferred cpu copy_us',
    'recheck': 'armed signals resumes',
    'drain': 'parked result issued hardware elapsed_ms',
}


def stopping_exchange(data, frame):
    """Only the matching, closed physical shutdown can delimit an interrupted echo."""
    token = frame[1]
    if not int(token, 16) & 1 or int(token, 16) <= 1:
        return False
    if any(data.count(b'NX769J EDL ' + name + b' ') != 1
           for name in (b'READY', b'STOPPING', b'QUIESCED')):
        return False
    ready = EDL_READY.search(data, 0, frame.start())
    done = EDL_QUIESCED.search(data, frame.end())
    return (ready is not None and done is not None and ready[1] == token == done[1]
            and done[2] == b'0000000000091e5b' and b'NX769J EDL ERROR' not in data)


def observer_echo(data, pos, previous, shutdown):
    """Recognize one framed observer message only in a byte-exact adjacent echo."""
    split = data.find(b'\r', pos, pos + len(previous))
    if split <= pos or data[pos:split] != previous[:split-pos]:
        return None
    if data.startswith(b'\r\nNX769J EDL READY ', split):
        frame, kind = EDL_READY.match(data, split), 'edl_ready_echoes'
    elif data.startswith(b'\r\nNX769J EDL STOPPING ', split):
        frame, kind = EDL_STOPPING.match(data, split), 'edl_stopping_echoes'
        if not shutdown or not frame or not stopping_exchange(data, frame):
            return False
    else:
        return None
    suffix = previous[split-pos:]
    if (frame and data.startswith(suffix, frame.end()) and
            data.startswith((b'\n', b'\r\n'), frame.end() + len(suffix))):
        return kind
    return False


def records(data, diag, shutdown=False):
    """Drop the adjacent console echo. Keep identical later timed snapshots."""
    previous = None
    timed_end = -3
    for token in TOKEN.finditer(data):
        pos = token.start()
        stamp = STAMP.search(data, max(0, pos-32), pos)
        us = int(stamp[1]) * 1000000 + int(stamp[2]) if stamp else None
        # CPU1 can interrupt CPU0 inside a field. Keep console offsets intact
        # and require every byte of the immediately preceding timed record.
        if (us is None and previous and 1 <= pos - timed_end <= 2 and
                data[timed_end:pos] in (b'\n', b'\r\n')):
            echo = observer_echo(data, pos, previous, shutdown)
            if echo is not None:
                if echo:
                    diag['echoes'] += 1
                    diag[echo] += 1
                else:
                    # A split last number can itself look like a complete row.
                    diag['malformed_' + token[1].decode()] += 1
                previous = None
                continue
        for kind, pattern in PATTERNS.items():
            match = pattern.match(data, pos, pos + 300)
            if not match:
                continue
            if us is None and previous == match[0]:
                diag['echoes'] += 1
                previous = None
                break
            previous = match[0] if us is not None or kind in SNAPSHOTS else None
            timed_end = match.end() if us is not None else -3
            values = []
            for i, field in enumerate(match.groups()):
                if kind == 'off' and i == 0:
                    values.append(field.decode())
                    continue
                n = int(field, 16 if i in HEX.get(kind, ()) else 10)
                if n > (U64 if i in WIDE.get(kind, ()) else U32):
                    raise ValueError(f'Out of range {kind} field at console byte {pos}')
                values.append(n)
            yield kind, tuple(values), pos, us, match[0]
            break
        else:
            previous = None
            diag['malformed_' + token[1].decode()] += 1


def ranges(numbers):
    """Inclusive observed number intervals. Never expand a sparse counter span."""
    out = []
    for n in numbers:
        if not out or n != out[-1][1] + 1:
            out.append([n, n])
        else:
            out[-1][1] = n
    return out


def rotation(samples, faults, label):
    """Only successive numbers with observed slots can establish three pages."""
    runs = []
    for number, slot in samples:
        if not runs or number != runs[-1]['last'] + 1:
            runs.append(dict(first=number, last=number, first_slot=slot, ordered=None))
            continue
        run = runs[-1]
        run['last'] = number
        if run['ordered'] is None:
            run['ordered'] = True
        if (run['first_slot'] + number - run['first']) % 3 != slot:
            run['ordered'] = False
            faults.append(f'{label} slot order at {number}')
    for run in runs:
        run['three_pages'] = run['last'] - run['first'] >= 2 and run['ordered']
    return dict(observations=len(samples), runs=runs,
                gaps=[[a['last']+1, b['first']-1] for a, b in zip(runs, runs[1:])
                      if a['last'] + 1 < b['first']],
                three_pages_observed=any(r['three_pages'] for r in runs))


def pixel_samples(rows, conflicts, faults, missing):
    """Check both SCAN phases even if the conversion report is missing."""
    groups = defaultdict(dict)
    payload = []
    for kind, values, _, _, line in rows:
        seq = values[0]
        phase = 'worker' if kind == 'pixel' else ('latched' if values[2] else 'before')
        payload.append(line)
        groups[seq][phase] = values
    checks = {p['seq']: p['status'] for p in pixel_proofs(b'\n'.join(payload) + b'\n')}
    samples = []
    for seq, entries in groups.items():
        slots = {v[1] for v in entries.values()}
        status = checks.get(seq, 'unpaired')
        if ('pixel', seq) in conflicts or ('scan', seq) in conflicts:
            status = 'conflict'
        elif not seq or len(slots) != 1:
            status = 'slot_or_sequence'
        elif 'worker' in entries and entries['worker'][2:5] != (0, U32, U32):
            status = 'conversion'
        elif any(v[4] != 1 for key, v in entries.items() if key != 'worker'):
            status = 'equal_zero'
        elif len({v[6] if key == 'worker' else v[3] for key, v in entries.items()}) != 1:
            status = 'hash'
        elif list(entries) != [name for name in ('worker', 'before', 'latched') if name in entries]:
            status = 'order'
        if status != 'match':
            (missing if status == 'unpaired' else faults).append(f'worker seq {seq} {status}')
        sample = dict(seq=seq, slots=sorted(slots), status=status)
        for key, v in entries.items():
            sample[key] = f'{v[6] if key == "worker" else v[3]:08x}'
        samples.append(sample)
    return dict(observed=len(samples), matched=sum(s['status'] == 'match' for s in samples),
                independent_flush_write_observed=False, samples=samples)


def timings(latches, details, confirmed, faults, missing):
    fences = []
    verified = []
    for n, v in latches.items():
        _, frame, us, fence, gpu, copy, swap = v
        if n in confirmed and confirmed[n][2:4] != (frame, us):
            faults.append(f'DIRECT and TL disagree at latch {n}')
            continue
        if not n or not 0 < swap <= us or copy or fence + gpu > us - swap + 1:
            faults.append(f'invalid TL latch {n}')
            continue
        if n not in details:
            continue
        _, entry, fenced, ready, posted = details[n]
        if not (swap <= entry <= fenced <= ready <= posted <= us
                and abs(fenced - entry - fence) <= 1 and abs(ready - fenced - gpu) <= 1):
            faults.append(f'invalid fence or GPU timing at latch {n}')
            continue
        verified.append(n)
        fences.append(fence)
    unmatched = sorted(latches.keys() ^ details.keys())
    if unmatched:
        missing.append('unpaired TL latch or detail')
    return dict(latches=len(latches), paired=len(verified), paired_ranges=ranges(verified),
                unpaired_ranges=ranges(unmatched), max_fence_us=max(fences, default=None))


def segment(mode, rows, conflicts, faults, missing):
    """A mode boundary splits all consecutive runs, including one in progress."""
    result = dict(mode=mode, first_console_byte=rows[0][2], last_console_byte=rows[-1][2])
    by_kind = defaultdict(dict)
    pixel_rows = []
    snapshots = defaultdict(list)
    for record in rows:
        kind, v, _, us, _ = record
        if kind in ('pixel', 'scan'):
            pixel_rows.append(record)
        elif kind in ('latch', 'detail', 'confirmed', 'cost'):
            if (kind, v[0]) in conflicts:
                continue
            if kind == 'confirmed' and (not v[0] or not v[3] or v[2] == U32):
                faults.append(f'invalid confirmed number or frame {v[0]}')
            if kind == 'cost' and (not v[0] or not v[1]):
                faults.append(f'invalid cost sequence {v[0]}')
            by_kind[kind][v[0]] = v
        elif kind in SNAPSHOTS:
            row = dict(zip(SNAPSHOTS[kind].split(), v), stamp_us=us)
            snapshots[kind].append(row)
            if kind == 'lease' and (row['fail'] or row['off']):
                faults.append('lease failed or disabled')
            if kind == 'drain' and (not row['result'] or row['issued'] != row['hardware']):
                faults.append('GPU drain failed or outstanding')
        elif kind == 'wait' and not v[-1]:
            faults.append('TL wait failed')
    for kind, samples in snapshots.items():
        result[kind] = dict(samples=len(samples), last=samples[-1])
    queue = snapshots['queue']
    costs = by_kind['cost']
    confirms = by_kind['confirmed']
    latches = by_kind['latch']
    if queue:
        result['queue']['max_outstanding_sample'] = max(q['swaps'] - q['retired'] for q in queue)
        if any(q['retired'] > q['swaps'] for q in queue):
            missing.append('skewed QUEUE snapshot')
    if snapshots['posts']:
        result['posts']['pending_samples'] = sum(s['pending'] for s in snapshots['posts'])
        if any(s['confirmed'] > s['posts'] for s in snapshots['posts']):
            missing.append('skewed DIRECT snapshot')
    timeouts = dict(queue_max=max((q['timeouts'] for q in queue), default=None),
                    cost_max=max((c[-1] for c in costs.values()), default=None),
                    cost_samples=len(costs))
    if timeouts['queue_max'] or timeouts['cost_max']:
        faults.append('nonzero QUEUE or COST timeout')
    result['timeouts'] = timeouts
    result['timeline'] = timings(latches, by_kind['detail'], confirms, faults, missing)
    result['direct'] = rotation([(n, v[1]) for n, v in confirms.items()], faults, 'DIRECT')
    result['direct']['samples'] = [dict(n=n, slot=v[1], frame=v[2], us=v[3], panel_hz=v[5])
                                   for n, v in confirms.items()]
    result['direct']['observed_high'] = max([*confirms, *latches,
                                             *(s['confirmed'] for s in snapshots['posts'])], default=None)
    result['pixels'] = pixel_samples(pixel_rows, conflicts, faults, missing)
    sampled = [(s['seq'], s['slots'][0]) for s in result['pixels']['samples'] if s['status'] == 'match']
    result['scan_rotation'] = rotation(sampled, faults, 'SCAN')
    return result


def observations(data, diag, faults, prior, shutdown=False):
    unique, seen, conflicts = [], {}, set()
    pixels = defaultdict(list)
    for row in records(data, diag, shutdown):
        kind, v = row[:2]
        if kind in ('pixel', 'scan', 'confirmed', 'latch', 'detail', 'cost'):
            key = kind, v[0], v[2] if kind == 'scan' else None
            if key in prior:
                raise ValueError(f'Overlapping capture files at {kind} sequence {v[0]}')
            if key in seen:
                if v != seen[key]:
                    faults.append(f'conflicting {kind} sequence {v[0]}')
                    conflicts.add((kind, v[0]))
                continue
            seen[key] = v
        if kind in ('pixel', 'scan'):
            pixels[v[0]].append(row)
        unique.append(row)
    prior.update(seen)
    return unique, pixels, conflicts


def audit_part(raw, prior, *, shutdown=False):
    data = timeline_console(raw)
    diag = Counter()
    faults, missing = [], []
    segments, events, rows = [], [], []
    state = 'unknown'
    paused = None
    terminal = False
    last = {}
    unique, pixels, conflicts = observations(data, diag, faults, prior, shutdown)
    for record in unique:
        kind, v, pos, us, _ = record
        if kind in ('posts', 'queue', 'confirmed', 'latch', 'detail', 'cost', 'pixel'):
            # Each counter has its own origin. Do not infer one from another.
            counters = v if kind == 'queue' else v[:2] if kind == 'posts' else v[:1]
            if kind in last and any(a > b for a, b in zip(last[kind], counters)):
                faults.append(f'{kind} counter regressed')
            last[kind] = counters
        if kind in ('pixel', 'scan'):
            if kind == 'scan' and paused is not None and (
                    not v[2] or paused['restored'] or v[1] != paused['pending']):
                faults.append(f'unexpected SCAN while paused at worker seq {v[0]}')
            # Pause can land between preflight and the last retained latch.
            # Assign a worker sample to the segment containing its final row.
            group = pixels[v[0]]
            if record is group[-1]:
                rows.extend(group)
            continue
        if kind in ('confirmed', 'latch'):
            if terminal:
                faults.append(f'{kind} after permanent stop')
            if paused is not None:
                if paused['pending'] < 0 or paused['restored'] or (
                        kind == 'confirmed' and v[1] != paused['pending']):
                    faults.append(f'unexpected {kind} while paused')
                if paused.setdefault('old_latch', v[0]) != v[0]:
                    faults.append('multiple new latches while paused')
        if kind not in ('paused', 'resumed', 'restored', 'off', 'fallback', 'failure',
                        'quarantine', 'map_failed', 'resident'):
            rows.append(record)
            continue
        event = dict(kind=kind, stamp_us=us, console_byte=pos)
        events.append(event)
        if kind == 'resident':
            event.update(enabled=v[0], panel_hz=v[1], mask=v[2])
            if v[0] and not terminal:
                state = 'active'
            else:
                state = 'disabled'
                terminal = True
            continue
        if rows:
            segments.append(segment(state, rows, conflicts, faults, missing))
            rows = []
        if kind == 'paused':
            if terminal or paused is not None:
                faults.append('pause outside active direct mode')
            if len({x for x in v if x >= 0}) != sum(x >= 0 for x in v):
                faults.append('overlapping page owners at pause')
            event.update(front=v[0], pending=v[1], lease=v[2])
            paused = dict(needs_restore=max(v[:2]) >= 0, pending=v[1], restored=False)
            state = 'paused'
        elif kind == 'restored':
            event.update(frame=v[0], off=v[1])
            if v[1]:
                terminal = True
                state = 'disabled'
                faults.append('restore with direct off')
            elif terminal:
                faults.append('live restore after permanent stop')
            if paused is not None:
                paused['restored'] = True
        elif kind == 'resumed':
            event.update(slot=v[0])
            if terminal or paused is None:
                faults.append('resume without an eligible pause')
            elif paused['needs_restore'] and not paused['restored']:
                missing.append('resume lacks retained-page GOP restore')
            paused = None
            if not terminal:
                state = 'active'
        else:
            if kind == 'off':
                event.update(reason=v[0], front=v[1], pending=v[2], lease=v[3])
            elif kind == 'failure':
                event.update(stage=v[0], sequence=v[1])
            else:
                event.update(slot=v[0])
                if len(v) > 1:
                    event.update(status=v[1])
            faults.append('DIRECT ' + (v[0] if kind == 'off' else kind))
            state, terminal = 'disabled', True
    if rows:
        segments.append(segment(state, rows, conflicts, faults, missing))
    if paused is not None and not terminal:
        missing.append('capture ended while paused')
    if any(key.startswith('malformed_') for key in diag):
        missing.append('malformed or unsupported display record')
    if not segments and not events:
        missing.append('no display observations')
    return dict(bytes=len(raw), sha256=sha256(raw).hexdigest(), segments=segments,
                events=events, end_state=state if events else 'unknown', diagnostics=dict(diag),
                faults=list(dict.fromkeys(faults)), incomplete=list(dict.fromkeys(missing)))


def analyze(raw, shutdown=None):
    """Keep attachment boundaries visible, including the replayed EFI banner."""
    if raw.count(BOOT_LEASE) > 1:
        raise ValueError('Multiple CDC boot leases')
    prior = set()
    parts = {'cdc': audit_part(raw, prior)}
    if shutdown is not None:
        # Reopening CDC replays the boot preamble. Check the measured EFI
        # stamps instead of treating a second banner as an extra boot.
        banner = re.compile(rb'NX769J EFI (?:PERF|ENTRY) [^\r\n]{1,300}(?=[\r\n])')
        if shutdown == raw or shutdown.count(BOOT_LEASE) > 1 or (BOOT_LEASE in shutdown and (
                len(banner.findall(raw)) != 2 or banner.findall(raw) != banner.findall(shutdown))):
            raise ValueError('Shutdown does not match the CDC boot preamble')
        parts['shutdown'] = audit_part(shutdown, prior, shutdown=True)
        if BOOT_LEASE not in shutdown or BOOT_LEASE not in raw:
            parts['shutdown']['incomplete'].append('shutdown boot preamble unverified')
    segments = [s for p in parts.values() for s in p['segments']]
    events = Counter(e['kind'] for p in parts.values() for e in p['events'])
    faults = [err for p in parts.values() for err in p['faults']]
    incomplete = [err for p in parts.values() for err in p['incomplete']]
    three = any(s['direct']['three_pages_observed'] for s in segments)
    matched = sum(s['pixels']['matched'] for s in segments)
    queue = [s['timeouts']['queue_max'] for s in segments if 'queue' in s]
    costs = [s['timeouts']['cost_max'] for s in segments if s['timeouts']['cost_samples']]
    if not three:
        incomplete.append('no consecutive three-page DIRECT observations')
    if not matched:
        incomplete.append('no matching worker and SCAN samples')
    if not queue or not costs:
        incomplete.append('missing QUEUE or COST timeout counters')
    if not any(s['timeline']['paired'] for s in segments):
        incomplete.append('no paired fence timings')
    direct_timeouts = sum(e.get('reason') == 'timeout' for p in parts.values() for e in p['events'])
    summary = dict(status='failed' if faults else 'partial' if incomplete else 'consistent_samples',
                   three_pages_observed=three, confirmed_slot_rows=sum(s['direct']['observations'] for s in segments),
                   observed_confirmed_high=max((s['direct']['observed_high'] or 0 for s in segments), default=0),
                   timeline_pairs=sum(s['timeline']['paired'] for s in segments),
                   pixel_sequences=sum(s['pixels']['observed'] for s in segments), matched=matched,
                   queue_timeout_max=max(queue, default=None), cost_timeout_max=max(costs, default=None),
                   direct_timeouts=direct_timeouts, events=dict(events), faults=faults, incomplete=incomplete)
    return dict(summary=summary, files=parts)


def stable_read(path):
    before = path.stat()
    if path.is_symlink() or not path.is_file() or not 0 < before.st_size <= 512 << 20:
        raise ValueError('Expected a nonempty regular capture file up to 512 MiB')
    data = path.read_bytes()
    after = path.stat()
    if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size or len(data) != after.st_size:
        raise ValueError('Capture changed during read')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--shutdown', type=Path)
    args = parser.parse_args()
    try:
        receipt = args.capture.with_name('record.json')
        checked = args.capture.name == 'cdc.raw' and receipt.exists()
        raw = closed_raw(args.capture) if checked else stable_read(args.capture)
        report = analyze(raw, stable_read(args.shutdown) if args.shutdown else None)
        report['files']['cdc']['receipt_checked'] = checked
    except (OSError, ValueError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0 if report['summary']['status'] == 'consistent_samples' else 1


if __name__ == '__main__':
    raise SystemExit(main())
