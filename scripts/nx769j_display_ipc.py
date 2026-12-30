"""Decode bounded 24A446 IPC timings for nx769j_display_motion.py --ipc.

Only the local role and header ID range are known. These samples cannot
identify transactions, pair two processes or establish queue latency.
All reported times are in microseconds. Intervals use floored endpoints.
"""
from collections import Counter
import re


UINT = rb'(\d{1,20})'
PREFIX = rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J CA'
HEADER = re.compile(PREFIX + rb'X id=%s us=%s stop=%s n=%s/%s failed=%s/%s valid=([01])(?=\r?\n)' %
                    ((UINT,) * 7))
SEND = re.compile(PREFIX + rb'S id=%s i=%s t=%s/%s/%s pair=([01])/%s/%s(?=\r?\n)' % ((UINT,) * 7))
RECEIVE = re.compile(PREFIX + rb'R id=%s i=%s t=%s/%s(?=\r?\n)' % ((UINT,) * 4))
BIN_WIDTH = 76800
BIN_COUNT = 256
BIN_HEADER = re.compile(rb'NX769J CAB id=(\d{1,10}) us=(\d{1,20}) v=2 stop=(\d{1,20}) '
                        rb'ticks=(\d{1,10}) w=76800 n=(\d{1,5})/(\d{1,5}) failed=0/0 valid=1')
BIN_GROUP = re.compile(rb'NX769J CAH id=(\d{1,10}) us=(\d{1,20}) v=2 p=([01]) h=([01]) '
                       rb'n=(\d{1,5}) burst=(\d{1,5}) t=(\d{1,8})/(\d{1,8})/(\d{1,8})/(\d{1,15}) '
                       rb'a=([a-f0-9]{64}) b=([a-f0-9]{64}) o=([a-f0-9]{64})')
BIN_ROW = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?(NX769J CA[BH] id=\d{1,10} [^\r\n]{1,480})\r?\n')
STAMP = rb'\[ *\d{1,14}\.\d{6}\]: '
LONG_SAMPLE = re.compile(STAMP + rb'(NX769J (?:CAH|CDM) id=(\d{1,10}) [^\r\n]{1,480})\r?\n')
NEXT_STAMP = re.compile(STAMP + rb'NX769J (?:CAH|CDT|CDE|GM) id=(\d{1,10}) ')


def strip_short_echoes(data):
    """Drop only an exact truncated duplicate after a complete timestamped row."""
    from nx769j_display_timer import MASK
    parts = []
    start = 0
    for m in LONG_SAMPLE.finditer(data):
        # Echoes have no terminating newline. The next timed row can begin
        # at the cursor advanced by the preceding match on this same line.
        if m.start() != start and data[m.start()-1:m.start()] != b'\n':
            continue
        end = m.end()
        successor = NEXT_STAMP.match(data, end+255)
        if (len(m[1]) > 255 and data[end:end+255] == m[1][:255]
                and successor and successor[1] == m[2]
                and (BIN_GROUP.fullmatch(m[1]) or MASK.fullmatch(m[1]))):
            parts.append(data[start:end])
            start = end+255
    if not parts:
        return data, 0
    count = len(parts)
    parts.append(data[start:])
    return b''.join(parts), count


def decode_group(row, ticks, bins):
    count, burst, first, last, peak, total = map(int, row.groups()[4:10])
    starts, ends, touched = (int(x, 16) for x in row.groups()[10:])
    if count == 0:
        if any((starts, ends, touched, first, last, peak, total, burst)):
            raise ValueError('Nonempty IPC masks for absent class')
    elif not (0 <= first <= last < ticks and 0 < burst <= count <= 65535
              and peak <= last-first and peak <= total <= peak*count
              and 0 < starts.bit_count() <= count and 0 < ends.bit_count() <= count
              and count <= starts.bit_count()*burst and not touched >> bins
              and not (starts | ends) & ~touched
              and (starts & -starts).bit_length()-1 == first//BIN_WIDTH
              and ends.bit_length()-1 == last//BIN_WIDTH
              and not (touched & ~(touched << 1)) & ~starts
              and not (touched & ~(touched >> 1)) & ~ends):
        raise ValueError('Inconsistent IPC occupancy or timing')
    return dict(count=count, burst=burst, first_ticks=first, last_ticks=last, peak_ticks=peak,
                total_ticks=total, starts=starts, ends=ends, touched=touched)


def decode_bins(data, ident, window_start, duration_ms):
    """Use only the requested gesture. A rejected adjacent window is independent."""
    key = b' id=%d ' % ident
    rows = Counter(m[1] for m in BIN_ROW.finditer(data) if key in m[1])
    expected = sum(data.count(b'NX769J CA' + kind + key) for kind in (b'B', b'H'))
    heads = [BIN_HEADER.fullmatch(s) for s in rows if s.startswith(b'NX769J CAB ')]
    if (len(rows) != 5 or max(rows.values()) > 2 or sum(rows.values()) != expected
            or len(heads) != 1 or not heads[0]):
        raise ValueError('Incomplete or rejected IPC histogram')
    gesture, start, stop, ticks, ns, nr = map(int, heads[0].groups())
    if not (0 < gesture == ident < 1 << 32 and 0 < start == window_start < stop < 1 << 64
            and 0 < ticks <= BIN_WIDTH*BIN_COUNT and max(ns, nr) <= 65535
            and 0 <= stop-start-ticks*5//96 <= 1 and ticks//19200 == duration_ms):
        raise ValueError('Wrong IPC histogram identity, count or clock')
    count = (ticks + BIN_WIDTH - 1)//BIN_WIDTH
    groups = [[None, None], [None, None]]
    for line in rows:
        if line.startswith(b'NX769J CAB '):
            continue
        match = BIN_GROUP.fullmatch(line)
        if not match or int(match[1]) != ident or int(match[2]) != start:
            raise ValueError('Mismatched IPC histogram row')
        direction, high = int(match[3]), int(match[4])
        if groups[direction][high] is not None:
            raise ValueError('Duplicate IPC histogram class')
        groups[direction][high] = decode_group(match, ticks, count)
    for group, total in zip(groups, (ns, nr)):
        if sum(item['count'] for item in group) != total:
            raise ValueError('Inconsistent IPC counts')
    return dict(version=2, start=start, stop=stop, ticks=ticks, bins=count, counts=[ns, nr],
                groups=groups)


def bin_overlap(window, left, right):
    """Only full 4 ms bins inside both rounded bounds support a timing claim."""
    if not window['start'] < left < right < window['stop']:
        return None
    interior = possible = 0
    for i in range(window['bins']):
        lo = window['start'] + 4000*i
        hi = lo + 4000
        if lo > left and hi < right and (i+1)*BIN_WIDTH <= window['ticks']:
            interior |= 1 << i
        if lo <= right and hi >= left:
            possible |= 1 << i
    result = dict(full_bins=interior.bit_count())
    for name, groups in zip(('sends', 'receives'), window['groups']):
        all_spans = groups[0]['touched'] | groups[1]['touched']
        result[name] = dict(touched=(all_spans & interior).bit_count(),
                            empty=(~all_spans & interior).bit_count(),
                            high_touched=(groups[1]['touched'] & interior).bit_count(),
                            boundary_touched=(all_spans & possible & ~interior).bit_count())
    return result


def entries(data, ident, pattern, marker):
    remaining = data.count(b'NX769J CA' + marker + b' id=%d ' % ident)
    result = {}
    for match in pattern.finditer(data):
        row = tuple(map(int, match.groups()))
        if row[0] != ident:
            continue
        remaining -= 1
        # Console echoes can duplicate a row. Conflicting samples are unusable.
        if max(row) >= 1 << 64 or result.setdefault(row[1], row) != row:
            raise ValueError('Conflicting IPC sample or oversized clock')
    if remaining:
        raise ValueError('Rejected or malformed IPC timing')
    return result


def sender_bounds(previous, at, done, sampled, cpu, asleep):
    if previous is None or previous['sampled'] > at:
        raise ValueError('Missing or unordered sender samples')
    elapsed = done - previous['returned']
    if cpu + asleep > sampled - previous['returned']:
        raise ValueError('Sender runtime exceeds observation brackets')
    leading = previous['sampled'] - previous['returned'] + 1
    trailing = sampled - done + 1

    def bounds(term, rounding=0):
        return [max(0, term - trailing), min(elapsed, term + leading + rounding)]

    # Charge bracket skew only once to the sum. Both counters can round down.
    low, high = bounds(cpu + asleep, 1)
    return dict(return_interval_floor_us=elapsed, cpu_floor_us=bounds(cpu),
                blocked_floor_us=bounds(asleep),
                runnable_non_cpu_floor_us=[max(0, elapsed - high - 1), elapsed - low])


def decode(data, ident, window_start, duration_ms):
    headers = entries(data, ident, HEADER, b'X')
    if list(headers) != [window_start]:
        raise ValueError('Missing or mismatched IPC timing window')
    _, start, stop, ns, nr, failed_send, failed_recv, valid = headers[window_start]
    if (not valid or failed_send or failed_recv or max(ns, nr) > 128 or not 0 < start < stop
            or not 0 <= stop - start - duration_ms * 1000 <= 1000):
        raise ValueError('Incomplete IPC window or invalid duration')
    sent = entries(data, ident, SEND, b'S')
    received = entries(data, ident, RECEIVE, b'R')
    if sorted(sent) != list(range(ns)) or sorted(received) != list(range(nr)):
        raise ValueError('Missing or extra IPC sample')
    tx, rx = [], []
    for i in range(ns):
        _, _, at, done, sampled, same, cpu, asleep = sent[i]
        if not start <= at <= done <= sampled <= stop or (not same and (cpu or asleep)):
            raise ValueError('Invalid send clock or unpaired CPU counters')
        pair = sender_bounds(tx[-1] if i else None, at, done, sampled, cpu, asleep) if same else None
        tx.append(dict(i=i, entry=at, returned=done, sampled=sampled, same_sender=pair))
    for i in range(nr):
        _, _, at, done = received[i]
        if not start <= at <= done <= stop:
            raise ValueError('Invalid receive clock')
        rx.append(dict(i=i, entry=at, returned=done))
    return dict(start=start, stop=stop, sends=tx, receives=rx)


def between(window, left, right):
    """Select strict interiors and report boundary overlaps independently."""
    if not window['start'] < left < right < window['stop']:
        return None
    result = {}
    for role in ('sends', 'receives'):
        inside, boundary = [], []
        for row in window[role]:
            if left < row['entry'] and row['returned'] < right:
                inside.append(row['i'])
            elif row['entry'] <= right and row['returned'] >= left:
                boundary.append(row['i'])
        result[role] = dict(inside=inside, boundary=boundary)
    return result


def window_report(data, ident, gm, down, up, rows):
    v2 = b'NX769J CAB id=%d ' % ident in data
    if v2 and any(b'NX769J CA' + k + b' id=%d ' % ident in data for k in (b'X', b'S', b'R')):
        raise ValueError('Mixed IPC formats')
    reader, select = (decode_bins, bin_overlap) if v2 else (decode, between)
    window = reader(data, ident, gm['start_us'], gm['duration_ms'])
    if gm['dropped'] or not window['start'] < up < window['stop']:
        raise ValueError('Incomplete GPU method evidence for IPC timing')
    window['unobserved_start_us'] = max(0, window['start'] - down)
    intervals = []
    for row in rows:
        if row['periods'] < 2:
            continue
        begin = down + row['down_to_begin_us']
        previous = begin - row['confirmation_to_begin_us']
        queued = begin - row['enqueue_to_begin_us']
        intervals.append(dict(swap=row['swap'], periods=row['periods'], begin_us=begin,
                              after_enqueue=select(window, queued, begin),
                              after_confirmation=select(window, previous, begin)))
    window['late_intervals'] = intervals
    return window
