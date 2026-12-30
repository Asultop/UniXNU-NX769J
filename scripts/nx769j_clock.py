"""Build a read-only RTC reference from timestamped NX769J CDC observations."""
import argparse
import json
from pathlib import Path
import re
import struct

NAME = 'nx769j-clock'
MARKER = b'NX769J CLOCK apid='
SLOT = struct.Struct('<24xQII')
START = 1704067200
END = 4102444800
RTC = re.compile(rb'^\[\s*[0-9.]+\]: NX769J RTC n=(\d+) apid=(\d+) status=0 raw=(\d+) ticks=(\d+) hz=(\d+)\s*$')


def sample(row, wall_ns, mono_ns):
    match = RTC.fullmatch(row)
    if match is None:
        return None
    n, apid, raw, ticks, hz = map(int, match.groups())
    return dict(index=n, apid=apid, raw=raw, ticks=ticks, hz=hz,
                utc_ns=wall_ns, monotonic_ns=mono_ns)


def reference(rows):
    """Select an observed integer-second pair from one uninterrupted run."""
    if len(rows) < 2:
        raise ValueError('two live PMK8550 readings required')
    keys = ('index', 'raw', 'apid', 'ticks', 'hz', 'utc_ns', 'monotonic_ns')
    for row in rows:
        if (not isinstance(row, dict) or any(type(row.get(k)) is not int for k in keys)
                or not 0 < row['raw'] < 0xffffffff or not 0 < row['index'] <= 0xffffffff
                or not 0 <= row['apid'] < 1024 or not 0 < row['ticks'] < 1 << 64
                or not 0 <= row['monotonic_ns'] < 1 << 64 or row['hz'] != 19200000
                or not START <= row['utc_ns'] // 10**9 < END):
            raise ValueError('invalid RTC observation')
    for a, b in zip(rows, rows[1:]):
        if b['index'] <= a['index'] or a['apid'] != b['apid']:
            raise ValueError('RTC route or order changed')
        wall = (b['utc_ns'] - a['utc_ns']) / 1e9
        elapsed = (b['monotonic_ns'] - a['monotonic_ns']) / 1e9
        delta = (b['ticks'] - a['ticks']) / a['hz']
        if (not 3 <= delta <= 90 or abs(delta - (b['raw'] - a['raw'])) > 1.05
                or abs(wall - elapsed) > .15 or abs(delta - elapsed) > .35):
            raise ValueError('unstable, delayed or reset clock sample')
    # PMK8550 reports whole seconds. The last sample may land just across
    # a second boundary. Pick an actual observed pair whose offset has the
    # smallest worst-case error over this run, preferring the latest tie.
    if rows[0]['raw'] < START <= rows[-1]['raw']:
        raise ValueError('RTC counter domain changed during calibration')
    ns = 10**9
    offsets = [r['utc_ns'] - r['raw'] * ns for r in rows]
    low, high = min(offsets), max(offsets)

    def score(i):
        offset = (offsets[i] // ns) * ns
        return max(high - offset, offset - low), -i

    selected = min(range(len(rows)), key=score)
    if score(selected)[0] > 2 * ns:
        raise ValueError('no RTC reference fits the observed run')
    b = rows[selected]
    return {'version': 1, 'board': 'nx769j', 'raw': b['raw'], 'utc': b['utc_ns'] // 10**9}


def continuity(rows, anchor):
    """Compare the saved handset calibration with independently timestamped rows."""
    wire(anchor)
    if anchor is None:
        raise ValueError('missing RTC reference')
    reference(rows)
    errors = []
    for row in rows:
        if row['raw'] < anchor['raw'] or anchor['raw'] < START <= row['raw']:
            raise ValueError('RTC reset or counter domain changed, recalibrate from a fresh session')
        predicted = anchor['utc'] + row['raw'] - anchor['raw']
        error = row['utc_ns'] - predicted * 10**9
        if predicted >= END or abs(error) > 2 * 10**9:
            raise ValueError('stale RTC reference or host clock mismatch, check UTC before recalibrating')
        errors.append(error)
    return {'samples': len(rows), 'last_raw': rows[-1]['raw'],
            'max_abs_host_minus_rtc_ms': round(max(map(abs, errors)) / 10**6, 3)}


def compare_boots(previous, current):
    """Separate a host UTC step from a handset reset on one host uptime.

    This is diagnostic only. It does not modify the saved calibration or
    relax the absolute UTC check in continuity().
    """
    reference(previous)
    reference(current)
    old, new = previous[-1], current[0]
    if old['apid'] != new['apid'] or old['raw'] < START <= new['raw']:
        raise ValueError('RTC route or counter domain changed')
    mono = new['monotonic_ns'] - old['monotonic_ns']
    pmic = new['raw'] - old['raw']
    if mono <= 0 or pmic <= 0 or abs(mono - pmic * 10**9) > 2 * 10**9:
        raise ValueError('host uptime or PMIC continuity lost')
    wall = new['utc_ns'] - old['utc_ns']
    return dict(raw_seconds=pmic, elapsed_ms=round(mono / 10**6, 3),
                host_utc_step_ms=round((wall - mono) / 10**6, 3),
                monotonic_minus_raw_ms=round((mono - pmic * 10**9) / 10**6, 3))


def wire(anchor):
    if anchor is None:
        return SLOT.pack(0, 0, 1)
    if (type(anchor) is not dict or set(anchor) != {'version', 'board', 'raw', 'utc'}
            or type(anchor['version']) is not int or anchor['version'] != 1
            or anchor['board'] != 'nx769j' or type(anchor['raw']) is not int
            or type(anchor['utc']) is not int or not 0 < anchor['raw'] < 0xffffffff
            or not START <= anchor['utc'] < END):
        raise ValueError('invalid NX769J clock reference')
    return SLOT.pack(anchor['utc'], anchor['raw'], 1)


def check(kernel, props, manifest, receipt):
    enabled = MARKER in kernel
    if enabled:
        if (props.get(NAME) != wire(manifest.get('clock_reference')) or
                'Nx769jClock.h' not in receipt.get('sources', {}) or
                b'_armdt_platform_clock_register\0' not in kernel):
            raise ValueError('incomplete NX769J clock binding')
    elif NAME in props or 'clock_reference' in manifest:
        raise ValueError('clock reference without Resident provider')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('samples', type=Path, help='time-stamped RTC observations from one CDC session')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--out', type=Path, help='write a new handset calibration')
    mode.add_argument('--check', type=Path, help='check a saved calibration against a later session')
    mode.add_argument('--previous', type=Path, help='compare two captures from one host uptime')
    args = parser.parse_args()
    rows = [json.loads(row) for row in args.samples.read_bytes().splitlines()]
    try:
        if args.previous:
            previous = [json.loads(row) for row in args.previous.read_bytes().splitlines()]
            print(json.dumps(compare_boots(previous, rows)))
        elif args.check:
            print(json.dumps(continuity(rows, json.loads(args.check.read_bytes()))))
        else:
            result = reference(rows)
            with args.out.open('x', encoding='utf-8') as target:
                json.dump(result, target, indent=2)
                target.write('\n')
    except ValueError as error:
        parser.error(str(error))
