#!/usr/bin/env python3
"""Replay the bounded 24A446 Spotlight updater trace from saved CDC files."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct
import zlib

if __package__:
    from . import nx769j_loader_timing as loader
    from .nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport
else:
    import nx769j_loader_timing as loader
    from nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport


LIMIT = 24  # nx769j_class_observation uses one counter across all updater PIDs.
CLASS = re.compile(rb'NX769J CLASS updater pid=([1-9]\d{0,9}) set=([01]) regular=([01]) '
                   rb'supported=([01]) value=(\d{1,10}) error=(-?\d{1,10})')
EXIT = re.compile(rb'NX769J exit pid=([1-9]\d{0,9}) name=spotlightknowledged\.updater '
                  rb'status=0x([0-9a-f]{1,8}) reason=(\d{1,10})/0x([0-9a-f]{1,16})')
CORPSE = re.compile(rb'spotlightknowledged\.updater\[([1-9]\d{0,9})\] Corpse '
                    rb'(allowed \d+ of \d+|failure, too many \d+)[ \t]*')
REBOOT = b'NX769J reboot pid=0 name=kernel_task flags=0x0'
PAGING = b'PMRD: sysPowerDownHandler message kIOMessageSystemPagingOff'


def shutdown_prefix(raw):
    """Validate a single in-flight 512-byte MINI fragment across the CPU1 greeting."""
    if not raw.startswith(b'\nNX769J MINI V1 '):
        return 0
    end = b'NX769J EARLY kernel_bootstrap_thread\r\n'
    block = raw[:4096]
    if (not block.startswith(b'\r\n' + BOOT_LEASE, 512) or block.count(end) != 1 or
            block.find(end) < 512 + len(BOOT_LEASE)):
        raise ValueError('invalid MINI and observer boundary')
    suffix, lf, _ = block.partition(end)[2].partition(b'\n')
    # Rejoin only the preview for CRC validation. The actual scan and its
    # SHA-256 always use the complete original stream, including the prefix.
    match = re.fullmatch(rb'NX769J MINI V1 ([1-9]\d{0,9}) ([1-9]\d{0,9}) ([1-9]\d{0,19}) '
                         rb'(0|[1-9]\d{0,2}) ([0-9a-f]{8}) ([0-9a-f]{576})',
                         block[1:512] + suffix)
    if not lf or not suffix or not match:
        raise ValueError('incomplete MINI at shutdown')
    seq, copy, ticks, row = map(int, match.groups()[:4])
    if max(seq, copy) >= 1 << 32 or ticks >= 1 << 64 or row >= 320:
        raise ValueError('invalid MINI coordinates')
    wire = struct.pack('<IIQIIII', seq, copy, ticks, row, 1, 144, 320)
    if zlib.crc32(wire + bytes.fromhex(match[6].decode())) != int(match[5], 16):
        raise ValueError('invalid MINI checksum at shutdown')
    return 512


def boot_header(raw, *, shutdown=False):
    """CPU1 repeats the four firmware rows on a new lease in the same boot."""
    offset = shutdown_prefix(raw) if shutdown else 0
    block = raw[offset:4096].lstrip(b'\r\n')
    if raw.count(b'NX769J DARWINBOOT') != 1 or not block.startswith(BOOT_LEASE):
        raise ValueError('expected one 24A446 observer lease per file')
    rows = block.split(b'\r\n')
    if len(rows) < 8 or rows[1:3] != [loader.OWNER, loader.LOADER]:
        raise ValueError('incomplete resident loader header')
    for row, (tag, fields) in zip(rows[3:7], (
            (loader.PERF, loader.COUNTERS), (loader.WORK, loader.STAGES),
            (loader.PRE, loader.EARLIER), (loader.ENTRY, loader.ENTRY_FIELDS))):
        loader._fields(row, tag, fields)
    return rows[3:7]


def scan(raw):
    diag = transport(raw)
    samples, exits, corpses, issues = [], [], [], set()
    timed, untimed = Counter(), Counter()
    reboot = paging = first = last = None
    for line in console(raw, diag):
        stamp = CLOCK.match(line)
        if stamp:
            t = int(stamp[1])*1_000_000 + int(stamp[2])
            if first is None:
                first = t
            last = t
            body = line[stamp.end():]
            if body == REBOOT:
                reboot = t
            if body == PAGING:
                paging = t
        else:
            body = line
        if b'updater' not in body:
            continue
        query, exit_row, corpse = CLASS.fullmatch(body), EXIT.fullmatch(body), CORPSE.fullmatch(body)
        if not (query or exit_row or corpse):
            if (body.startswith(b'NX769J CLASS updater ') or
                    b' name=spotlightknowledged.updater ' in body or
                    body.startswith(b'spotlightknowledged.updater[') and b' Corpse ' in body):
                issues.add('malformed_updater_row')
            continue
        if not stamp:
            untimed[body] += 1
            continue
        timed[body] += 1
        if query:
            pid, setting, regular, supported, value, error = map(int, query.groups())
            if (not supported and value) or (error and supported):
                issues.add('inconsistent_attribute_flags')
            samples.append((t, pid, setting, regular, supported, error))
        elif exit_row:
            pid, status, namespace, code = (int(v, b) for v, b in zip(exit_row.groups(), (10, 16, 10, 16)))
            # launchd can receive SIGTERM after other processes have exited.
            shutdown = reboot is not None and paging is not None and reboot <= paging <= t
            exits.append(dict(time_us=t, pid=pid, status=status, reason_namespace=namespace,
                              reason_code=code, after_shutdown_markers=shutdown))
        else:
            corpses.append(dict(time_us=t, pid=int(corpse[1]), allowed=corpse[2].startswith(b'allowed')))
    if untimed - timed:
        issues.add('unmatched_untimed_row')
    if diag['drop_reports'] or diag['partial_drop_markers']:
        issues.add('console_loss')
    return dict(sha256=hashlib.sha256(raw).hexdigest(), transport=diag, first_us=first,
                last_us=last, reboot_us=reboot, paging_off_us=paging, exits=exits,
                corpses=corpses, untimed_rows=sum(untimed.values()), issues=sorted(issues)), samples


def decode(cdc, shutdown=None):
    header = boot_header(cdc)
    if shutdown is not None and boot_header(shutdown, shutdown=True) != header:
        raise ValueError('firmware timings identify different boots')
    main, samples = scan(cdc)
    streams = {'main': main}
    if shutdown is not None:
        stop, extra = scan(shutdown)
        if shutdown.startswith(b'\nNX769J MINI V1 '):
            stop['verified_mini_prefix_bytes'] = 512
        if main['last_us'] is None or stop['first_us'] is None or main['last_us'] >= stop['first_us']:
            raise ValueError('missing, overlapping or reversed capture times')
        streams['shutdown'] = stop
        samples.extend(extra)
    if len(samples) > LIMIT:
        raise ValueError('timestamped rows exceed the per-boot observer limit')
    by_pid = {}
    for t, pid, setting, regular, supported, error in samples:
        item = by_pid.setdefault(pid, dict(pid=pid, first_us=t, get_regular=0, get_other=0,
                                           set_regular=0, set_other=0, native_unsupported=0,
                                           native_errors=0))
        item['last_us'] = t
        item[('set_' if setting else 'get_') + ('regular' if regular else 'other')] += 1
        item['native_unsupported'] += int(not error and not supported)
        item['native_errors'] += int(error != 0)
    for stream in streams.values():
        for event in stream['exits'] + stream['corpses']:
            event['pid_seen_in_class_trace'] = event['pid'] in by_pid
    return dict(streams=streams, timed_class_rows=len(samples), trace_limit=LIMIT,
                limit_observed=len(samples) == LIMIT, processes=list(by_pid.values()),
                index_progress='unmeasured')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cdc', type=Path)
    parser.add_argument('--shutdown', type=Path, help='separate later lease from this boot')
    args = parser.parse_args()
    try:
        report = decode(args.cdc.read_bytes(), args.shutdown.read_bytes() if args.shutdown else None)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
