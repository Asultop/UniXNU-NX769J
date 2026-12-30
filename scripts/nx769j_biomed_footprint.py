#!/usr/bin/env python3
"""Decode biomed, linkd, corpse delivery and lsd samples from one resident boot.

Ledger balances are bytes. The current callback reads without forcing a remote
CPU settlement. Matching endpoints do not make the component reads atomic.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

if __package__:
    from .nx769j_startup_timing import CLOCK, console, transport
else:
    from nx769j_startup_timing import CLOCK, console, transport


FIELDS = {
    'HWM': 'limit before after peak missing',
    'VM': 'kernel map hw ratio resident tables wired',
    'INT': 'internal compressed alt alt_c',
    'IO': 'io purge purge_c tagged tagged_c',
    'TAG': 'media media_c graphics graphics_c neural neural_c',
}
EXTRA = {'FLOW': 'fp_in fp_out int_in int_out failed', 'FAULTS': 'faults pageins cow'}
PATTERNS = {
    label: re.compile(label.encode() + rb' pid=([1-9]\d{0,9}) crossed=([01]) ' +
                      b' '.join(name.encode() + rb'=(-?\d{1,19})' for name in fields.split()) + rb'$')
    for label, fields in {**FIELDS, **EXTRA}.items()
}
SERVICE = {b'NX769J BIOME ': 'biomed', b'NX769J LINKD ': 'linkd'}
ACTIVE = re.compile(rb'memorystatus: (biomed|linkd) \[([1-9]\d{0,9})\] exceeded mem limit: '
                    rb'ActiveSoft (\d{1,10}) MB \(non-fatal\)$')
ALLOWED = re.compile(rb'(biomed|linkd)\[([1-9]\d{0,9})\] Corpse allowed \d+ of \d+')
REFUSED = re.compile(rb'(biomed|linkd)\[([1-9]\d{0,9})\] Corpse failure, too many ([1-9]\d{0,9})[ \t]*')
ENQUEUED = re.compile(rb'Full corpse enqueued for (biomed|linkd)')
FAILED = re.compile(rb'Failed to send exception EXC_CORPSE_NOTIFY\. error code: (-?\d{1,10}) for pid ([1-9]\d{0,9})')
BEGIN = re.compile(rb'NX769J DELIVERY begin name=(biomed|linkd) pid=([1-9]\d{0,9})')
END = re.compile(rb'NX769J DELIVERY end name=(biomed|linkd) pid=([1-9]\d{0,9}) kr=(-?\d{1,10}) ticks=(\d{1,20})')
REPORT = re.compile(rb'NX769J REPORT (exec|exit) n=([1-9]|1[0-6]) route=([1-4]) pid=([1-9]\d{0,9}) '
                    rb'gen=(\d{1,10}) status=0x([0-9a-f]{1,8}) ticks=([1-9]\d{0,19})')
CSYM = re.compile(rb'NX769J CSYM (exec|exit|io) n=([1-9]|[12]\d|3[0-2]) pid=([1-9]\d{0,9}) '
                  rb'gen=(\d{1,10}) (.{1,100})')
CSYM_LIFE = re.compile(rb'status=0x([0-9a-f]{1,8}) ticks=([1-9]\d{0,19})')
CSYM_IO = re.compile(b' '.join(k + rb'=([0-9a-f]{1,8})' for k in b'd o c t m'.split()) + rb' lost=([01])')
CSYM_OPS = ('mkdir', 'open_rw', 'create_rw', 'ftruncate', 'mmap_shared_rw')
WAIT_FIELDS = ('receive', 'sync_receive', 'send', 'semaphore', 'user_lock', 'parked', 'vm', 'other')
REPLY_LINKS = {0: 'unlinked', 1: 'destination_port', 2: 'workloop_knote',
               3: 'workloop_stash', 4: 'no_linkage', 6: 'unavailable'}
PEER_IMAGES = (None, 'launchd', 'cfprefsd', 'osanalyticshelper', 'ReportCrash', 'ReportMemoryException',
               'analyticsd', 'diagnosticd', 'logd', 'containermanagerd', 'lsd', 'runningboardd',
               'securityd', 'notifyd')
DEST_STATES = (None, 'invalid_or_cycle', 'lock_busy', 'inactive', 'limbo', 'in_transit',
               'no_active_space', 'no_positive_pid', 'active_receiver')
DEST_SERVICES = (None, 'analytics_helper', 'diagnostic_monitor', 'report_services', 'crash_report',
                 'memory_report', 'preferences', 'system_preferences', 'analytics', 'diagnostics',
                 'tailspin', 'power_control', 'power_xpc', 'notifications', 'core_symbolication',
                 'system_memory', 'diagnostic_services', 'metric_kit', 'metric_kit_source',
                 'crash_mover', 'ota_tasking', 'image_conversion', 'video_conversion')
RDEST = re.compile(rb'NX769J RDEST n=([1-9]|1[0-6]) pid=([1-9]\d{0,9}) gen=(\d{1,10}) '
                   rb'd=([1-8])/(\d{1,5})/(\d{1,2}) h=([0-8])/(\d{1,5})/(\d{1,2}) '
                   rb'r=(\d{1,10})/(\d{1,10})/(\d{1,2})(?: x=(\d{1,2})/(\d{1,2}))?')
RWAIT = re.compile(rb'NX769J RWAIT n=([1-9]|1[0-6]) pid=([1-9]\d{0,9}) gen=(\d{1,10}) '
                   rb'src=([012]) ok=([01]) seen=(\d{1,2}) miss=(\d{1,2}) more=([01]) wait=' +
                   b'/'.join([rb'(\d{1,2})'] * len(WAIT_FIELDS)) + rb' oldest=(\d{1,3})/(\d{1,20})'
                   rb'(?: s=(\d{1,20})/([0-3])(?: p=([0-46])/(\d{1,10})/(\d{1,10})/(\d{1,2}))?)?')
# Only timestamped VAR lines count. The observer can also echo each raw line.
UNSUPPORTED = re.compile(rb'^\[ *\d{1,10}\.\d{6}\]: NX769J VAR proc=lsd pid=([1-9]\d{0,9}) '
                         rb'sc=(38 op=0|92 op=3f) errno=45$')
LSD = re.compile(rb'NX769J LSDCLASS n=([1-8]) pid=([1-9]\d{0,9}) '
                 rb'fs=(none|apfs|hfs|bindfs|ramfs|devfs|other) reg=([01]) dir=([01]) '
                 rb'owner=([01]) ro=([01]) cp=([01]) root=([01]) getattr=(0|45)$')


def class_record(line):
    match = LSD.search(line)
    if not match:
        return None
    n, pid, fs, *flags, native = match.groups()
    reg, directory, owner, ro, cp, root = map(int, flags)
    if int(pid) > 0x7fffffff or (reg and directory) or (fs == b'none' and any((owner, ro, cp, root))):
        return None
    return dict(n=int(n), pid=int(pid), fs=fs.decode(), regular=bool(reg), directory=bool(directory),
                owner_data=bool(owner), read_only=bool(ro), protected=bool(cp), root=bool(root),
                getattr_errno=int(native), fcntl_errno=45)


def snapshot(pid, crossed, rows, limit_mib=12):
    result = dict(pid=pid, crossed=bool(crossed), missing_rows=sorted(FIELDS.keys() - rows.keys()),
                  conflicting_rows=sorted(k for k in FIELDS if k in rows and rows[k] is None))
    if result['missing_rows'] or result['conflicting_rows']:
        return result
    v = {key: value for label in FIELDS for key, value in zip(FIELDS[label].split(), rows[label])}
    result.update(values=v, native_4k=v['kernel'] == v['map'] == v['hw'] == 4096 and v['ratio'] == 1,
                  endpoints_match=v['before'] == v['after'])
    result[f'limit_{limit_mib}_mib'] = v['limit'] == limit_mib << 20
    if v['missing'] or not result['endpoints_match'] or min(v.values()) < 0:
        return result
    # Exclude file-backed resident memory, wired subtotals and network ledgers.
    # XNU charges owned nonvolatile objects separately from the pmap's internal
    # pages. Alternate accounting removes overlapping charges.
    parts = dict(internal=v['internal'] - v['alt'], compressed=v['compressed'] - v['alt_c'],
                 tables=v['tables'], iokit=v['io'])
    parts.update({name: v[name] + v[name + '_c'] for name in ('purge', 'tagged', 'media', 'graphics', 'neural')})
    result.update(components_bytes=parts, residual_bytes=v['before'] - sum(parts.values()),
                  above_limit_bytes=v['before'] - v['limit'])
    # Optional activity counters must never invalidate the original HWM sample.
    if EXTRA.keys() & rows.keys():
        result['activity_complete'] = False
        if all(rows.get(label) for label in EXTRA):
            flow = {key: value for k in EXTRA for key, value in zip(EXTRA[k].split(), rows[k])}
            if (not flow['failed'] and min(flow.values()) >= 0 and
                    flow['fp_in'] - flow['fp_out'] == v['before'] and
                    flow['int_in'] - flow['int_out'] == v['internal']):
                result.update(activity_complete=True, activity=flow)
    return result


def change(samples):
    if len(samples) != 2:
        return None
    a, b = samples
    if (a['pid'] != b['pid'] or a['crossed'] or not b['crossed'] or
            any('residual_bytes' not in s or not s['native_4k'] for s in samples) or
            a['values']['limit'] != b['values']['limit'] or
            a['above_limit_bytes'] > 0 or b['above_limit_bytes'] <= 0):
        return None
    result = dict(pid=a['pid'], footprint_bytes=b['values']['before'] - a['values']['before'],
                  components_bytes={k: v - a['components_bytes'][k] for k, v in b['components_bytes'].items()},
                  residual_bytes=b['residual_bytes'] - a['residual_bytes'])
    if a.get('activity_complete') and b.get('activity_complete'):
        delta = {k: v - a['activity'][k] for k, v in b['activity'].items() if k != 'failed'}
        if min(delta.values()) >= 0:
            result['activity'] = delta
    return result


class Deliveries:
    """Join PID-less enqueue lines and name-less failures only when unambiguous."""

    def __init__(self):
        self.events = {}
        self.limits = defaultdict(set)
        self.invalid = 0

    def record(self, body, stamp):
        if m := ACTIVE.fullmatch(body):
            name, pid, kind, values = m[1].decode(), int(m[2]), 'active_soft', (int(m[3]),)
        elif m := ALLOWED.fullmatch(body):
            name, pid, kind, values = m[1].decode(), int(m[2]), 'allowed', ()
        elif m := REFUSED.fullmatch(body):
            # XNU increments its local proposed count before rejecting the request.
            name, pid, kind, values = m[1].decode(), int(m[2]), 'refused', (int(m[3]),)
        elif m := ENQUEUED.fullmatch(body):
            name, pid, kind, values = m[1].decode(), 0, 'enqueue', ()
        elif m := FAILED.fullmatch(body):
            name, pid, kind, values = '', int(m[2]), 'failure', (int(m[1]),)
        elif m := BEGIN.fullmatch(body):
            name, pid, kind, values = m[1].decode(), int(m[2]), 'begin', ()
        elif m := END.fullmatch(body):
            name, pid, kind, values = m[1].decode(), int(m[2]), 'end', (int(m[3]), int(m[4]))
        else:
            self.invalid += body.startswith(b'NX769J DELIVERY ')
            return
        if (pid > 0x7fffffff or (values and not -(1 << 31) <= values[0] < (1 << 31)) or
                (kind == 'end' and values[1] >= 1 << 64) or (kind == 'failure' and not values[0])):
            self.invalid += 1
            return
        if kind == 'active_soft':
            self.limits[name].add((pid, values[0]))
        key = name, pid, kind
        # A raw echo can precede or follow the timestamped copy.
        old = self.events.setdefault(key, (stamp, values))
        if old is None:
            return
        if old[1] != values or (stamp is not None and old[0] not in (None, stamp)):
            self.events[key] = None
        elif old[0] is None:
            self.events[key] = stamp, values

    def reports(self):
        pairs = sorted({(n, p) for n, p, _ in self.events if n and p})
        by_name, by_pid = Counter(n for n, _ in pairs), Counter(p for _, p in pairs)
        for name, pid in pairs:
            matches = {k: v for (n, p, k), v in self.events.items() if
                       (n == name and p == pid) or (n == name and not p and by_name[name] == 1)
                       or (p == pid and not n and by_pid[pid] == 1)}
            times = {k: v[0] for k, v in matches.items() if v is not None}
            row = dict(service=name, pid=pid, times_us=times, status='result_not_observed')
            failed, end = matches.get('failure'), matches.get('end')
            refused = matches.get('refused')
            if (None in matches.values() or (refused and matches.keys() - {'refused', 'active_soft'}) or
                    (failed and end and failed[1][0] != end[1][0]) or
                    (times.get('begin') is not None and times.get('end') is not None and
                     times['begin'] > times['end'])):
                row['status'] = 'conflicting_records'
                yield row
                continue
            if refused:
                row.update(status='not_enqueued', reason='corpse_limit', attempted_count=refused[1][0])
            elif end:
                kr, ticks = end[1]
                row.update(status='failed' if kr else 'returned_success', kr=kr,
                           triage_ticks=ticks, triage_us=round(ticks * 5 / 96, 3) if ticks else None)
            elif failed:
                row.update(status='failed', kr=failed[1][0])
            for k in ('begin', 'failure'):
                start, stop = times.get('enqueue'), times.get(k)
                if start is not None and stop is not None and start <= stop:
                    row[f'enqueue_to_{k}_us'] = stop - start
            yield row


class Symbolication:
    """Exit-time aggregates for the exact service. Never infer a file from an operation."""

    def __init__(self):
        self.slots = defaultdict(dict)
        self.invalid = 0

    def record(self, body):
        m = CSYM.fullmatch(body)
        if not m:
            self.invalid += 1
            return
        event, n, pid, gen, details = m.groups()
        n, pid, gen = map(int, (n, pid, gen))
        fields = (CSYM_IO if event == b'io' else CSYM_LIFE).fullmatch(details)
        if not fields or not 1 < pid <= 0x7fffffff or gen >= 1 << 32:
            self.invalid += 1
            return
        if event == b'io':
            operations = {}
            for key, field in zip(CSYM_OPS, fields.groups()):
                word = int(field, 16)
                ok, failed, first, exists = word.to_bytes(4, 'little')
                if ((exists and key != 'mkdir') or bool(failed) != bool(first)
                        or (key == 'mkdir' and first == 17)):
                    self.invalid += 1
                    return
                operations[key] = dict(success=ok, failed=failed, first_errno=first or None)
                if key == 'mkdir':
                    operations[key]['already_exists'] = exists
            if not int(fields[1], 16) and any(int(f, 16) for f in fields.groups()[1:5]):
                self.invalid += 1
                return
            value = dict(operations=operations, lost=bool(int(fields[6])))
        else:
            status, ticks = int(fields[1], 16), int(fields[2])
            if ticks >= 1 << 64 or (event == b'exec' and status):
                self.invalid += 1
                return
            value = dict(ticks=ticks, status=status)
        events = self.slots[n]
        row = (pid, gen, value)
        if events.setdefault(event, row) != row:
            events[event] = None

    def reports(self):
        for n, events in sorted(self.slots.items()):
            if None in events.values() or len({item[:2] for item in events.values()}) != 1:
                yield dict(n=n, status='conflicting_records')
                continue
            pid, gen, _ = next(iter(events.values()))
            row = dict(n=n, pid=pid, generation=gen)
            if b'exec' in events:
                row['exec_ticks'] = events[b'exec'][2]['ticks']
            if b'exit' in events:
                stop = events[b'exit'][2]
                raw = stop['status']
                row.update(exit_ticks=stop['ticks'], wait_status=raw)
                if not raw & 0x7f:
                    row['exit_code'] = (raw >> 8) & 0xff
                elif (raw & 0x7f) != 0x7f:
                    row['signal'] = raw & 0x7f
            if b'exec' not in events or b'exit' not in events:
                row['status'] = 'exec_not_observed' if b'exec' not in events else 'exit_not_observed'
            elif row['exit_ticks'] < row['exec_ticks']:
                yield dict(n=n, status='conflicting_records')
                continue
            else:
                row.update(status='exit_observed',
                           elapsed_us=round((row['exit_ticks'] - row['exec_ticks']) * 5 / 96, 3))
                if b'io' in events:
                    row['cache_io'] = events[b'io'][2]
            yield row


class Receivers:
    """Join only a matching boot slot, executable route, PID and exec generation."""

    def __init__(self):
        self.slots = defaultdict(dict)
        self.invalid = 0
        self.waits = {}
        self.invalid_waits = 0
        self.destinations = {}
        self.invalid_destinations = 0
        self.matched_destinations = 0

    def record_destination(self, body):
        m = RDEST.fullmatch(body)
        if not m:
            self.invalid_destinations += 1
            return
        slot, pid, gen, state, queued, service, hop, pending, category, peer, version, image = map(int, m.groups()[:-2])
        ports = ((state, queued, service), (hop, pending, category))
        flags = m.groups()[-2:]
        service_max = 13 if flags[0] is None else len(DEST_SERVICES) - 1
        if (not 1 < pid <= 0x7fffffff or gen >= 1 << 32 or (state == 5) != bool(hop)
                or any(count > 65535 or label > service_max or (code < 4 and (count or label))
                       for code, count, label in ports)
                or (hop == 8) != bool(peer) or (not peer and (version or image))
                or peer > 0x7fffffff or version >= 1 << 32 or image >= len(PEER_IMAGES)):
            self.invalid_destinations += 1
            return
        # Counts describe the queue at the observation, never an individual request.
        direct, via = (dict(state=DEST_STATES[code], queued=count if code >= 4 else None,
                            service_category=DEST_SERVICES[label]) for code, count, label in ports)
        if flags[0] is not None:
            for dest, (code, _, label), bits in zip((direct, via), ports, map(int, flags)):
                kind = bits & 3
                if (bits > 31 or (code < 4 and bits) or (code >= 4 and not kind)
                        or (bits & 4 and code != 5) or (bits & 8 and kind != 3)
                        or ((label or bits & 16) and not bits & 8)):
                    self.invalid_destinations += 1
                    return
                if kind:
                    dest.update(port_kind=(None, 'other', 'bootstrap', 'service')[kind],
                                service_throttled=bool(bits & 16) if bits & 8 else None)
                    if code == 5:
                        dest['transfer'] = 'port_destroyed' if bits & 4 else 'ordinary'
        if hop:
            direct['via'] = via
            via.update(candidate_pid=peer or None, current_generation=version or None,
                       current_image=PEER_IMAGES[image])
        key = slot, pid, gen
        if self.destinations.setdefault(key, direct) != direct:
            self.destinations[key] = None

    def record_wait(self, body):
        m = RWAIT.fullmatch(body)
        if not m:
            self.invalid_waits += 1
            return
        slot, pid, gen, source, ok, seen, miss, more, *counts, oldest, ticks = map(int, m.groups()[:-6])
        sync_age, flags = (int(v or 0) for v in m.groups()[-6:-4])
        nonparked = sum(counts) - counts[5]
        if (not 1 < pid <= 0x7fffffff or gen >= 1 << 32 or seen > 16 or miss + sum(counts) > seen
                or (more and seen != 16) or (not ok and (source or seen)) or ticks >= 1 << 64
                or oldest > 0x22 or oldest in (0x0f, 0x15) or (oldest and not ticks)
                or (ticks and not nonparked) or sync_age > ticks or (flags and not sync_age)
                or (sync_age and (counts[1] != 1 or miss or more))):
            self.invalid_waits += 1
            return
        record = dict(source=('unknown', 'client_cancel', 'watchdog')[source], task_locked=bool(ok),
                      examined=seen, missed=miss, truncated=bool(more), waiting=dict(zip(WAIT_FIELDS, counts)),
                      oldest_hint=oldest if ticks else None, off_cpu_ticks=ticks if ticks else None,
                      off_cpu_ms=round(ticks / 19200, 3) if ticks else None)
        if sync_age:
            record['sync_receive'] = dict(off_cpu_ticks=sync_age, off_cpu_ms=round(sync_age / 19200, 3),
                                          timeout_requested=bool(flags & 1), timer_armed=bool(flags & 2))
        if m.groups()[-4] is not None:
            link, peer, generation, image = map(int, m.groups()[-4:])
            observed = source == 2 and sync_age > 0
            if ((not observed and link != 6) or (peer and link not in (1, 2, 4))
                    or (not peer and (generation or image)) or peer > 0x7fffffff
                    or generation >= 1 << 32 or image >= len(PEER_IMAGES)):
                self.invalid_waits += 1
                return
            if observed:
                # PID reuse can separate a historical copyout from the current image.
                record['sync_receive']['reply_link'] = dict(
                    state=REPLY_LINKS[link], candidate_pid=peer or None,
                    current_generation=generation or None, current_image=PEER_IMAGES[image])
        key = slot, pid, gen
        if self.waits.setdefault(key, record) != record:
            self.waits[key] = None

    def record(self, body):
        m = REPORT.fullmatch(body)
        if not m:
            self.invalid += 1
            return
        event, slot, route, pid, gen, status, ticks = m.groups()
        slot, route, pid, gen, ticks = map(int, (slot, route, pid, gen, ticks))
        status = int(status, 16)
        if (not 1 < pid <= 0x7fffffff or gen >= 1 << 32 or ticks >= 1 << 64 or
                (event == b'exec' and status)):
            self.invalid += 1
            return
        value = route, pid, gen, status, ticks
        pair = self.slots[slot]
        if pair.setdefault(event, value) != value:
            pair[event] = None

    def reports(self):
        for slot, pair in sorted(self.slots.items()):
            start, stop = pair.get(b'exec'), pair.get(b'exit')
            if None in pair.values() or (start and stop and
                                         (start[:3] != stop[:3] or start[4] > stop[4])):
                yield dict(n=slot, status='conflicting_records')
                continue
            route, pid, gen = (start or stop)[:3]
            row = dict(n=slot, service='ReportCrash' if route == 1 else 'ReportCrashService',
                       route=route, pid=pid, generation=gen)
            if start:
                row.update(exec_ticks=start[4], exec_us=round(start[4] * 5 / 96, 3))
            if stop:
                raw = stop[3]
                row.update(exit_ticks=stop[4], exit_us=round(stop[4] * 5 / 96, 3), wait_status=raw)
                signal = raw & 0x7f
                if not signal:
                    row['exit_code'] = (raw >> 8) & 0xff
                elif signal != 0x7f:
                    row['signal'] = signal
            if start and stop:
                row.update(status='exit_observed', elapsed_us=round((stop[4] - start[4]) * 5 / 96, 3))
                wait = self.waits.get((slot, pid, gen))
                if route != 1 and stop[3] == 0x4b00 and wait:
                    row['exit_snapshot'] = wait
                    # The snapshot follows the exit marker. Suppress the comparison
                    # if that skew makes the off-CPU sample exceed the lifetime.
                    sync = wait.get('sync_receive')
                    lifetime = stop[4] - start[4]
                    destination = self.destinations.get((slot, pid, gen))
                    link = sync.get('reply_link') if sync else None
                    if (destination and link and link['state'] == 'destination_port' and
                            (destination['state'] == 'active_receiver') == bool(link['candidate_pid'])):
                        sync = dict(sync, reply_link=dict(link, destination=destination))
                        row['exit_snapshot'] = dict(wait, sync_receive=sync)
                        self.matched_destinations += 1
                    if sync and sync['off_cpu_ticks'] <= lifetime:
                        percent = round(100 * sync['off_cpu_ticks'] / lifetime, 3)
                        row['exit_snapshot'] = dict(wait, sync_receive=dict(sync, off_cpu_percent_of_lifetime=percent))
            else:
                row['status'] = 'exit_not_observed' if start else 'exec_not_observed'
            yield row


def analyze(raw):
    diag = transport(raw)
    if diag['leases'] > 1:
        raise ValueError('Supply one boot per capture')
    groups, malformed = defaultdict(dict), Counter()
    deliveries = Deliveries()
    receivers = Receivers()
    symbols = Symbolication()
    probes, class_rows = Counter(), {}
    class_issues = 0
    diag.update(echoes=0, malformed=0)
    for line in console(raw, diag):
        if match := UNSUPPORTED.fullmatch(line):
            if int(match[1]) <= 0x7fffffff:
                probes[(int(match[1]), match[2])] += 1
        if b'NX769J LSDCLASS ' in line:
            row = class_record(line)
            if row is None:
                class_issues += 1
            elif class_rows.setdefault(row['n'], row) != row:
                class_rows[row['n']] = None
                class_issues += 1
        clock = CLOCK.match(line)
        body = line[clock.end():] if clock else line
        if body.startswith(b'NX769J REPORT '):
            receivers.record(body)
            continue
        if body.startswith(b'NX769J CSYM '):
            symbols.record(body)
            continue
        if body.startswith(b'NX769J RWAIT '):
            receivers.record_wait(body)
            continue
        if body.startswith(b'NX769J RDEST '):
            receivers.record_destination(body)
            continue
        if b'Corpse allowed' in body or b'Corpse failure' in body or body.startswith((
                b'memorystatus: ', b'Full corpse ', b'Failed to send exception ', b'NX769J DELIVERY ')):
            stamp = int(clock[1]) * 1000000 + int(clock[2]) if clock else None
            deliveries.record(body, stamp)
        prefix = next((key for key in SERVICE if body.startswith(key)), None)
        if not prefix:
            continue
        service = SERVICE[prefix]
        body = body[len(prefix):]
        for label, pattern in PATTERNS.items():
            match = pattern.fullmatch(body)
            if not match:
                continue
            pid, crossed, *values = map(int, match.groups())
            if pid > 0x7fffffff or not all(-(1 << 63) <= x < (1 << 63) for x in values):
                malformed[service] += 1
                break
            rows = groups[service].setdefault((pid, crossed), {})
            if label in rows:
                if rows[label] == values:
                    diag['echoes'] += 1
                else:
                    rows[label] = None
            else:
                rows[label] = values
            break
        else:
            malformed[service] += 1
    diag['malformed'] = sum(malformed.values())

    def report(service, limit_mib):
        samples = [snapshot(p, c, rows, limit_mib) for (p, c), rows in groups[service].items()]
        return dict(active_soft=[dict(pid=p, limit_mib=n) for p, n in sorted(deliveries.limits[service])],
                    snapshots=samples, warning_to_crossing=None if malformed[service] else change(samples))

    lsd = dict(unsupported=[dict(pid=p, crossarch_trap=probes[p, b'38 op=0'],
                                getprotectionclass=probes[p, b'92 op=3f'])
                            for p in sorted({k[0] for k in probes})],
               fd_samples=[row for _, row in sorted(class_rows.items()) if row], invalid_rows=class_issues)
    # Keep the original biomed fields and separate both ledgers even on PID reuse.
    result = dict(report('biomed', 12), linkd=report('linkd', 14), deliveries=list(deliveries.reports()),
                  invalid_delivery_rows=deliveries.invalid, lsd=lsd, transport=diag)
    if symbols.slots or symbols.invalid:
        result.update(coresymbolicationd=list(symbols.reports()), invalid_symbol_rows=symbols.invalid)
    if receivers.slots or receivers.invalid:
        result.update(report_processes=list(receivers.reports()), invalid_report_rows=receivers.invalid)
    if receivers.waits or receivers.invalid_waits:
        matched = sum('exit_snapshot' in row for row in result.get('report_processes', ()))
        result.update(invalid_wait_rows=receivers.invalid_waits, unmatched_wait_records=len(receivers.waits) - matched)
    if receivers.destinations or receivers.invalid_destinations:
        result.update(invalid_destination_rows=receivers.invalid_destinations,
                      unmatched_destination_records=len(receivers.destinations) - receivers.matched_destinations)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    print(json.dumps(analyze(parser.parse_args().capture.read_bytes()), indent=2))
