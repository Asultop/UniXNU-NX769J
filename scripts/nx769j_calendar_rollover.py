#!/usr/bin/env python3
"""Audit one saved 24A446 boot. A Home whitelist or a second boot cannot prove rollover.

The default fixed offset is the archived December chronod value. Neither EFI's
zone nor the collector's local date identifies the active SpringBoard zone.
Only the pinned December 2026 Home masks are recognized. No OCR or live input.
"""
import argparse
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

# The existing preview modules import their sibling decoders directly.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import nx769j_clock as clock
    from nx769j_cdc_boot import BOOT_LEASE, ObserverText
    from nx769j_display_widget_archive import local, require
    from nx769j_gop_live import Mini
    from nx769j_gop_preview import rgb888
finally:
    del sys.path[0]

US = 1_000_000
STAMP = re.compile(rb'^\[ *(\d{1,10})\.(\d{6})\]: NX769J (.*)$')
BOOT = re.compile(rb'CLOCK apid=51 status=0 raw=(\d+) efi=[1-4] zone=-?\d+ source=pmic-offset utc=(\d+)')
WALL = re.compile(rb'WALL n=(\d+) seconds=(\d+) usec=(\d+)')
# SHA-256 of one byte per mask pixel. References are R346-restart MINI 13
# (old widget), R337 MINI 12, R343 MINI 17 and R367 MINI 10. The icon
# is independent. December 21 and 28 share the same weekday mask.
WIDGET = {
    ('49891d5bb22de97e715ddab06871d9f8defbbd453460ac8f8e84dbf25b379e25',
     '3d450a2e90f1917df2c0a2ce4fee6c5da4ab29e4987ff2fe3baca750ec6731e8'): 21,
    ('b96d0e161940bff7f9172fd4044118606c73afb24dfb9cbd4129b06c0a733f2f',
     '10331c0ed905930e336996d629973a625f994c90bbc97653ee3df276d3b359f3'): 26,
    ('69c7d607efda4a5480c827a1bffde906930cc010131e0dcd38a369d64c5d5ea0',
     'a2d086084783f0e0ff9614539f78edeb55b088a827c618db1fef6a94b7dd8277'): 27,
    ('49891d5bb22de97e715ddab06871d9f8defbbd453460ac8f8e84dbf25b379e25',
     'ac3245aab9a217db4d88d13469446c75e2183e538e405d1320a10a51db4f7f7d'): 28,
}
ICON = {'03bfdd3b44016610e1c4748be08dce73fb573ff159c1a8b98e5b3f919af38119': 26,
        '414ea3a6337831e71804e5fece367991328f2ba4ca91d00007c219446398a12c': 27,
        'aa3351d80db562b8c2222bf6c5060d85299c49b254177a2716453ee9422788b1': 28}
LABELS = {'26c9d2b2dd9b273cb286c442d30648dc04c431a4ece37624d0e5c888342da325': 'named',
          'd4abbf077fa894c21e4fbc3879d514985fce3d000e2e02e9182b7808cd9578c1': 'waiting'}


def read(path, cap=1 << 20):
    before = local(path)
    require(0 < before[2] <= cap, 'Invalid input length')
    with path.open('rb') as f:
        data = f.read(before[2] + 1)
    require(len(data) == before[2] and local(path) == before, 'Input changed during read')
    return data


def masks(frame):
    """Decode only the five regions of a complete CRC-checked RGB565 MINI."""
    require((frame.width, frame.height, len(frame.pixels)) == (144, 320, 144 * 320 * 2),
            'Unexpected MINI geometry')

    def bits(left, top, right, bottom, predicate):
        rgb = rgb888(b''.join(frame.pixels[2*(144*y+left):2*(144*y+right)] for y in range(top, bottom)))
        return bytes(predicate(*pixel) for pixel in zip(*(iter(rgb),) * 3))

    def dark(r, g, b):
        return max(r, g, b) < 100

    def bright(r, g, b):
        return min(r, g, b) > 250

    areas = (bits(85, 27, 115, 35, lambda r, g, b: r > 200 and max(g, b) < 120),
             bits(85, 35, 107, 49, dark), bits(46, 109, 63, 122, dark),
             bits(23, 78, 49, 85, bright) + bits(93, 78, 119, 85, bright))
    day, number, icon, labels = (sha256(a).hexdigest() for a in areas)
    return WIDGET.get((day, number)), ICON.get(icon), LABELS.get(labels)


def decode(raw):
    require(raw.count(BOOT_LEASE) == 1, 'Expected one boot lease')
    frames, events = [], []

    def observe(frame):
        if frames:
            require(frame.sequence > frames[-1][0] and frame.us > frames[-1][1]
                    and frame.copy > frames[-1][2], 'Out-of-order MINI frames')
        frames.append((frame.sequence, frame.us, frame.copy, *masks(frame)))

    decoder, mini, tail = ObserverText(), Mini(observe), b''
    offset = raw.index(BOOT_LEASE) + len(BOOT_LEASE)
    for start in range(offset, len(raw), 256 << 10):
        parts = (tail + decoder.console(raw[start:start + (256 << 10)])).split(b'\n')
        tail = parts.pop()
        require(len(tail) <= 65536, 'Unterminated console line')
        for line in parts:
            if line.startswith(b'NX769J MINI '):
                mini.row(line)
            elif line.startswith(b'['):
                line = line.rstrip(b'\r')
                m = STAMP.fullmatch(line)
                if m and m[3].startswith((b'CLOCK apid=', b'CLOCK uncalibrated=', b'WALL ', b'RTC ')):
                    events.append((int(m[1]) * US + int(m[2]), line, m[3]))
    require(not mini.bad_rows, 'Corrupt MINI row')
    failed = bool(decoder.failure) or any(s in raw for s in (b'NX769J EARLY dropped=', b'NX769J WD RESET',
                                                               b'NX769J EARLY panic', b'panic(cpu'))
    return frames, events, dict(incomplete=mini.dropped + int(bool(mini.pending)), observer_fault=failed)


def timeline(events, rows, anchor):
    """Match timestamped PMIC readings and wall time with the host observation file."""
    clock.wire(anchor)
    clock.reference(rows)
    require(anchor and len(events) == 1 + 2 * len(rows), 'Missing or extra clock rows')
    start, _, line = events[0]
    boot = BOOT.fullmatch(line)
    require(boot, 'Expected a PMIC-based boot clock')
    counter, utc = map(int, boot.groups())
    require(anchor['raw'] <= counter <= rows[0]['raw'] and clock.START <= utc < clock.END and
            utc == anchor['utc'] + counter - anchor['raw'], 'Wrong clock reference')
    wall, delays, previous = [], [], start
    for i, row in enumerate(rows):
        sampled, line, _ = events[2*i + 1]
        stamp, _, body = events[2*i + 2]
        m = WALL.fullmatch(body)
        require(row['apid'] == 51 and clock.sample(line, row['utc_ns'], row['monotonic_ns']) == row and
                m and int(m[1]) == row['index'] and int(m[3]) < US, 'Unpaired RTC or WALL')
        require(previous < sampled <= stamp < sampled + 10000 and
                abs(sampled * row['hz'] - row['ticks'] * US) < 10000 * row['hz'] and
                abs((row['raw'] - counter) * US - (sampled - start)) <= 1050000, 'Clock order or ticks')
        value = int(m[2]) * US + int(m[3])
        require(abs(value - utc * US - (stamp - start)) < 10000, 'Inconsistent WALL progression')
        delays.append(abs(row['utc_ns'] - value * 1000))
        wall.append((stamp, value))
        previous = stamp
    try:
        drift = clock.continuity(rows, anchor)
    except ValueError as error:
        drift = {'error': str(error)}
    peak = max(abs(r['utc_ns'] - (anchor['utc'] + r['raw'] - anchor['raw']) * 10**9) for r in rows)
    return wall, dict(host_minus_xnu_max_abs_ms=round(max(delays)/1e6, 3), continuity=drift,
                      host_minus_rtc_max_abs_ms=round(peak/1e6, 3),
                      qualified='error' not in drift and max(delays) < 2_000_000_000)


def classify(frames, walls, offset_minutes, eligible):
    """Keep unbracketed frames diagnostic. Bound the midnight decision by two seconds."""
    require(type(offset_minutes) is int and -720 <= offset_minutes <= 840, 'Invalid fixed UTC offset')
    zone = timezone(timedelta(minutes=offset_minutes))
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    stamps = [v[0] for v in walls]

    def local_time(value):
        return (epoch + timedelta(microseconds=value)).astimezone(zone)

    first, last = (local_time(walls[i][1]) for i in (0, -1))
    crossed = first.date() != last.date()
    results, pair = [], None
    prior = None
    previous = None
    for seq, stamp, copy, widget, icon, labels in frames:
        if previous is not None and seq != previous + 1:
            prior = None
        previous = seq
        if widget is None and icon is None and labels is None:
            continue
        i = bisect_left(stamps, stamp)
        j = min(max(i, 1), len(walls)-1)
        left, right = walls[j-1], walls[j]
        bracket = left[0] <= stamp <= right[0]
        estimates = [t + stamp - ts for ts, t in (left, right)]
        t = local_time(sum(estimates)//2)
        stable = local_time(min(estimates)-2*US).date() == local_time(max(estimates)+2*US).date()
        if not stable:
            state = 'midnight_uncertain'
        elif (t.year, t.month) != (2026, 12):
            state = 'outside_reference_month'
        elif widget is None:
            state = 'unknown_widget'
        elif widget != t.day:
            state = 'widget_mismatch'
        elif icon is None:
            state = 'unknown_icon'
        elif icon != t.day:
            state = 'icon_mismatch'
        else:
            state = 'date_match'
        results.append(dict(seq=seq, sample_us=stamp, copy=copy, local=t.isoformat(), widget=widget,
                            icon=icon, labels=labels, bracketed=bracket, state=state))
        if crossed and eligible and bracket and labels == 'named' and state == 'date_match':
            if prior and t.date() == prior[0] + timedelta(days=1) and 0 < stamp-prior[1] <= 90*US:
                pair = [prior[2], seq]
            prior = (t.date(), stamp, seq)
    return dict(offset_minutes=offset_minutes, zone_verified=False, wall_range=[first.isoformat(), last.isoformat()],
                wall_crossed_midnight=crossed, rollover_pair=pair,
                status=('unqualified' if not eligible else 'same_boot_date_change' if pair else
                        'midnight_unresolved' if crossed else 'no_midnight_in_wall_samples'),
                mini_count=len(frames), counts=dict(Counter(item['state'] for item in results)), samples=results)


def check_home(proof, result):
    """Recheck the archived interaction's four MINI IDs against independently decoded dates."""
    seq, stamp = proof['seq'], proof['sample_us']
    require(proof['screen'] == 'home' and proof['action'] == 'desktop' and
            type(seq) is int and type(stamp) is int and seq >= 4, 'Invalid Home proof')
    ids = list(range(seq-3, seq+1))
    selection = proof['whitelist']
    require(isinstance(selection, list) and len(selection) == 4 and
            all(isinstance(r, list) and len(r) == 2 and type(r[0]) is int and r[0] == i
                for r, i in zip(selection, ids)), 'Nonconsecutive Home selection')
    # Do not take the old RGB scores as calendar evidence. A new day can
    # legitimately have a different mask or one we cannot identify yet.
    chosen = [s for s in result['samples'] if s['seq'] in ids]
    return dict(sequences=ids, date_consistent=(result['status'] != 'unqualified' and
                [s['seq'] for s in chosen] == ids and chosen[-1]['sample_us'] == stamp and
                all(s['state'] == 'date_match' and s['bracketed'] and s['labels'] == 'named' for s in chosen)))


def audit(run, *, installed=None, offset_minutes=-480):
    folder = run/'handset-cdc'
    data = read(folder/'record.json')
    record = json.loads(data)
    raw = read(folder/'cdc.raw', 256 << 20)
    require(record['bytes'] == record.get('rx', {}).get('bytes_read', len(raw)) == len(raw), 'Wrong CDC size')
    digest = sha256(raw).hexdigest()
    seals = run/'logs/closed.sha'
    if seals.exists():
        lines = read(seals).decode().replace('\\', '/').splitlines()
        for name, value in [('cdc.raw', digest), ('record.json', sha256(data).hexdigest())]:
            require([s[:64] for s in lines if s.endswith('/handset-cdc/' + name)] == [value], 'Wrong closed seal')
    require(record.get('restart', False) is bool(installed), 'Specify --installed only for restart captures')
    if installed:
        original = json.loads(read(installed/'handset-cdc/record.json'))
        restart = json.loads(read(folder/'restart.json'))
        reused = restart.get('reset') == 'only' or (
            'reset' not in restart and restart.get('mounted16') is True and record.get('reused') is True)
        require(reused and record['binding'] == original['binding'] == restart['binding']
                and re.fullmatch('[0-9a-f]{64}', record['binding']), 'Wrong restart binding')
    inputs = json.loads(read((installed or run)/'candidate/manifest.json'))['inputs']
    require(inputs['target'] == 'ios-27.0.1-24A446', 'Unexpected profile')
    rows = [json.loads(s) for s in read(folder/'rtc.jsonl').splitlines()]
    frames, events, transport = decode(raw)
    walls, timing = timeline(events, rows, inputs['clock_reference'])
    complete = record['reason'] == 'complete' and record.get('continuous', True) is True
    result = classify(frames, walls, offset_minutes, complete and timing['qualified'] and not transport['observer_fault'])
    proof = folder/'home-proof.json'
    result['home'] = check_home(json.loads(read(proof)), result) if proof.exists() else None
    result.update(run=run.name, cdc_sha256=digest, clock=timing, complete=complete, transport=transport,
                  scope='Recognized December 2026 MINI regions at an assumed fixed offset. No panel or zone proof.')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--installed', type=Path, help='Original installation directory for a restart capture')
    parser.add_argument('--offset-minutes', type=int, default=-480, help='Fixed UTC offset assumption, default -480')
    parser.add_argument('--require-home', action='store_true', help='Require four dated frames for a saved gesture')
    parser.add_argument('--require-rollover', action='store_true', help='Fail without a verified same-boot date change')
    args = parser.parse_args()
    try:
        result = audit(args.run, installed=args.installed, offset_minutes=args.offset_minutes)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    if (result['status'] == 'unqualified' or (args.require_rollover and not result['rollover_pair'])
            or (args.require_home and not (result['home'] and result['home']['date_consistent']))):
        raise SystemExit(1)
