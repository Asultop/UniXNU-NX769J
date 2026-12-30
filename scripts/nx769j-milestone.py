#!/usr/bin/env python3
"""One boot capture, one verdict per porting milestone.

The capture report prints what the capture contains; this script says what that
means for the order the port is being brought up in, so a boot either advances a
milestone or names the reason it did not.

Usage: nx769j-milestone.py CAPTURE [--sidecar SCREEN.CDCSHOT]   |   --selftest
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

from nx769j_cdc_boot import EARLY_MARKER, ObserverText
from nx769j_cdc_panic import PanicDetector
from nx769j_gop_preview import captures

HERE = Path(__file__).resolve().parent
RING_POINTERS = re.compile(r"rptr/wptr ([0-9a-f]+)/([0-9a-f]+) shadow ([0-9a-f]+)")
GAUGE_TARGET = re.compile(r'(?:now )?ppid ([0-9a-f]{4}) r ([0-9a-f]{2})\b')
GAUGE_SAMPLE = re.compile(r'(\d+)% (\d+) mV, (\d+) report\(s\), (\d+) reject\(s\)')
GAUGE_BOOT_SCAN = re.compile(r'NX769J BATT scanned (\d+) mapped peripherals, (\d+) consistent voltage pairs')
GAUGE_PAIR = ('0060', 'a0')  # Default board configuration, not proof of a fuel gauge.
SHOT_REQUEST = re.compile(r"NX769J SHOT1 [0-9a-f]{8}\b")
SHOT_REFUSED = re.compile(r"NX769J SHOT \S+ (?:request refused|no frame)")
POWERUP_COUNT = re.compile(r"pwrup list: (\d+) registers")
RING_BASE = re.compile(r"cp ring: base ([0-9a-fA-F]{8})")
GPU_OWNERS = ('backboardd', 'SpringBoard', 'Preferences', 'WidgetRenderer_Default', 'WidgetRenderer_Home', 'Weather', 'WeatherWidget', 'CalendarWidget', 'Poster', 'unknown', 'vktest', 'mtltest')
GPU_DISCOVERY = re.compile(r'NX769J GPU discovery (' + '|'.join(GPU_OWNERS) + r') name (\d+) class (\d+)'
                           r' plugin (\d+) created (\d+) status ([0-9a-f]{8}) other (\d+) type ([0-9a-f]{8})\b')
GPU_JOBS = re.compile(r'NX769J GPU jobs (' + '|'.join(GPU_OWNERS) + r')'
                      r' submit (\d+) last \d+/\d+ retire (\d+) last \d+/\d+ drop (\d+) last \d+/\d+')
GPU_MACF = re.compile(r'IOUC AGXDeviceUserClient failed MACF in process pid \d+, backboardd'
                      r'|Sandbox: backboardd\(\d+\) deny\(\d+\) iokit-open-user-client AGXDeviceUserClient')
SIDE_KEY_USAGES = {'power': 0x30, 'volume up': 0xe9, 'volume down': 0xea}
SIDE_KEY_EDGE = re.compile(r'NX769J KEYS (recovery )?(power|volume up|volume down) (down|up)'
                           r' ts ([1-9]\d*) callback (yes|no)\b')
SIDE_KEY_QUEUE = re.compile(r'NX769J KEYS HID queue accepted event \d+ page 0x0*c usage 0x([0-9a-f]+)'
                            r' (down|up) ts ([1-9]\d*)\b')


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def report_module():
    return load_script('nx769j-capture-report')


def frame_verdict(console, sidecar):
    screen = load_script('capture-nx769j-screen')
    reply_console = bytearray()
    try:
        pixels = screen.verify_sidecar(console, sidecar, console_out=reply_console)
    except (OSError, RuntimeError, ValueError) as exc:
        return 'FAIL', str(exc), ''
    detail = f'{screen.WIDTH}x{screen.HEIGHT}, {len(pixels)} RGB bytes verified against the raw log'
    return 'PASS', detail, reply_console.decode('utf-8', errors='replace')


def compositor_verdict(text):
    counts = {name: tuple(map(int, (submit, retire, drop)))
              for name, submit, retire, drop in GPU_JOBS.findall(text)}
    denied = GPU_MACF.search(text)
    reason = 'last native submissions/retirements/drops: ' + ', '.join(
        name + ' ' + ('%d/%d/%d' % counts[name] if name in counts else 'not sampled')
        for name in GPU_OWNERS)
    discovery = {owner: row for owner, *row in GPU_DISCOVERY.findall(text)}
    for owner, (names, classes, plugin, created, status, other, kind) in discovery.items():
        reason += f'; {owner} name/class {names}/{classes}, plugin requests {plugin}, driver objects {created}'
        if int(plugin):
            reason += f', last driver status {status}'
        if int(other):
            reason += f', other {other} last type {kind}'
    backboard_retire = counts.get('backboardd', (0, 0, 0))[1]
    if denied and not backboard_retire:
        return 'FAIL', 'backboardd AGXDeviceUserClient open denied; ' + reason
    if any(any(counts.get(name, ())) for name in GPU_OWNERS[:2]):
        return 'PARTIAL', reason + '; no job-to-presented-surface match'
    return 'PARTIAL', reason + '; no system client submissions observed'


def side_key_pairs(text, *, direct=False):
    """On D94AP callback=yes is handleReport success. SweetHID also needs its queue record."""
    queued = {(int(usage, 16), direction, int(stamp))
              for usage, direction, stamp in SIDE_KEY_QUEUE.findall(text)}
    edges = sorted({(int(stamp), name, direction, bool(recovery), callback == 'yes')
                    for recovery, name, direction, stamp, callback in SIDE_KEY_EDGE.findall(text)})
    paired, held = set(), {}
    for stamp, name, direction, recovery, callback in edges:
        reached = callback and not recovery and (direct or (SIDE_KEY_USAGES[name], direction, stamp) in queued)
        if direction == 'down':
            held[name] = reached
        elif held.pop(name, False) and reached:
            paired.add(name)
    return paired - held.keys()


def gauge_auto_verdict(text):
    pair = None
    last_report = None
    verdict = ('FAIL', 'no automatic reading line in the capture')
    for line in re.findall(r'NX769J BATT auto: ([^\r\n]*)', text):
        if target := GAUGE_TARGET.match(line):
            new_pair = target.groups()
            if new_pair != pair or line.startswith('now '):
                last_report = None
                verdict = ('PARTIAL', line)
            pair = new_pair
            if pair != GAUGE_PAIR:
                verdict = ('FAIL', 'reads %s/%s, expected configured pair %s/%s' % (pair + GAUGE_PAIR))
        elif sample := GAUGE_SAMPLE.match(line):
            percent, mv, reports, _rejects = map(int, sample.groups())
            if pair is None:
                verdict = ('PARTIAL', 'sample present without its configured address')
            elif pair == GAUGE_PAIR:
                if percent > 100 or not 3000 <= mv <= 4500 or not reports:
                    verdict = ('FAIL', 'implausible automatic sample: ' + sample[0])
                    last_report = None
                else:
                    if last_report != reports:
                        state = 'PASS' if last_report is not None and reports > last_report else 'PARTIAL'
                        verdict = (state, sample[0])
                        last_report = reports
        elif 'gauge is not answering' in line:
            verdict = ('FAIL', line)
            last_report = None
        elif line.startswith('off after '):
            pair = None
            last_report = None
            verdict = ('PARTIAL', line)
    return verdict


def observer_frames(raw, text):
    partial = []
    try:
        frames = list(captures(raw, on_incomplete=partial.append))
    except ValueError as exc:
        return 'FAIL', str(exc)
    copies = [f'{frame.copy} {frame.width}x{frame.height}' +
              (f' at {frame.us} us' if frame.us is not None else ' (untimed)') for frame in frames]
    # An entire image can be lost before the first row reaches the observer.
    metadata = {f.sequence: (f.copy, f.us) for f in frames}
    announced = re.findall(r'NX769J GOP sample=([1-9]|1[0-2]) copy=(\d{1,10}) us=(\d{1,20})\b', text)
    for seq, copy, us in dict.fromkeys(announced):
        if int(seq) not in metadata:
            partial.append(f'no complete image for sample {seq}')
        elif metadata[int(seq)] != (int(copy), int(us)):
            return 'FAIL', f'copy or clock mismatch for sample {seq}'
    if not copies:
        return 'PARTIAL', '; '.join(partial) or 'no complete GOP preview captured'
    detail = 'CRC-checked GOP copies: ' + ', '.join(copies) + '; inspect pixels separately'
    return ('PARTIAL' if partial else 'PASS'), '; '.join([detail, *partial])


def observer_timing(text):
    # Only compare the copy callback's monotonic clock. USB arrival, host
    # wall time and a stopped panel overlay are not display timers.
    prefix = r'^(?:\[ *\d+\.\d+\]: )?NX769J GOP phase='
    first = set(re.findall(prefix + r'logo copy=(\d{1,10}) us=(\d{1,20})\r?$', text, re.M))
    end = set(re.findall(prefix + r'other copy=(\d{1,10}) us=(\d{1,20}) last_logo_us=(\d{1,20})\r?$', text, re.M))
    if not first and not end:
        return
    if len(first) != 1 or len(end) != 1:
        yield 'GOP timing', 'PARTIAL', 'missing or conflicting phase markers; no duration inferred'
        return
    initial, start = map(int, first.pop())
    changed, other, last = map(int, end.pop())
    if not (0 < initial < changed <= 0xffffffff and 0 < start <= last <= other < 1 << 64):
        yield 'GOP timing', 'FAIL', 'inconsistent device copy order or timestamps'
        return
    yield 'GOP timing', 'INFO', (f'logo samples {start}..{last} us (span {last - start} us); '
                                 f'first other copy {changed} at {other} us; not a lock-screen timestamp')


def observer_bar(text):
    """Report edges of the measured pixel pattern, never an unlock or a dwell time."""
    pattern = (r'^(?:\[ *\d+\.\d+\]: )?NX769J GOP bar=([01]) copy=(\d{1,10}) us=(\d{1,20}) '
               r'prev=(\d{1,10}) prev_us=(\d{1,20})\r?$')
    # XNU commonly publishes each line once with and once without a timestamp.
    events = dict.fromkeys(re.findall(pattern, text, re.M))
    if not events:
        return
    last_copy = last_us = 0
    last_bar = None
    edges = []
    for record in events:
        bar, copy, us, prev, prev_us = map(int, record)
        if not prev and not prev_us and last_copy < copy <= 0xffffffff and last_us < us < 1 << 64:
            # A cleared display or skipped copy starts a fresh baseline.
            last_copy, last_us, last_bar = copy, us, bar
            continue
        if not (last_copy < copy <= 0xffffffff and last_copy <= prev < copy and
                last_us <= prev_us < us < 1 << 64 and bool(prev) == bool(prev_us) and
                (prev != last_copy or prev_us == last_us)):
            yield 'GOP bar', 'FAIL', 'inconsistent pixel sample order or timestamps'
            return
        if prev:
            if copy != prev + 1 or last_bar is None or bar == last_bar:
                yield 'GOP bar', 'PARTIAL', 'missing pixel observations; no timing inferred'
                return
            state = 'present' if bar else 'absent'
            edges.append(f'{state} at copy {copy}, edge in ({prev_us}, {us}] us (gap {us - prev_us} us)')
        last_copy, last_us, last_bar = copy, us, bar
    detail = '; '.join(edges) if edges else f'initial sample={last_bar}, no edge observed'
    yield 'GOP bar', 'INFO', f'{detail}; pixel pattern only'


def observer_blanks(text):
    pattern = (r'^(?:\[ *\d+\.\d+\]: )?NX769J GOP blank=(\d{1,2}) '
               r'after_copy=(\d{1,10}) us=(\d{1,20})\r?$')
    last_number = last_copy = last_us = 0
    events = []
    for record in dict.fromkeys(re.findall(pattern, text, re.M)):
        number, copy, us = map(int, record)
        if not (last_number < number <= 16 and last_copy <= copy <= 0xffffffff and last_us < us < 1 << 64):
            yield 'GOP blank', 'FAIL', 'inconsistent clear order or timestamps'
            return
        events.append(f'#{number} after copy {copy} at {us} us')
        last_number, last_copy, last_us = number, copy, us
    if events:
        yield 'GOP blank', 'INFO' if last_number == len(events) else 'PARTIAL', '; '.join(events)


def observer_spans(text):
    """Report only contiguous observations closed by the next copy or a GOP clear."""
    prefix = r'^(?:\[ *\d+\.\d+\]: )?NX769J GOP '
    pattern = (prefix + r'span=(bar|band) first=(\d{1,10}) last=(\d{1,10}) before_us=(\d{1,20}) '
               r'start_us=(\d{1,20}) last_us=(\d{1,20}) end_us=(\d{1,20}) by=(copy|clear)\r?$')
    records = dict.fromkeys(re.findall(pattern, text, re.M))
    for name in ('bar', 'band'):
        last_copy = last_end = 0
        runs = []
        for row in records:
            if row[0] != name:
                continue
            first, final, before, start, last, end = map(int, row[1:-1])
            if not (last_copy < first <= final <= 0xffffffff and last_end <= start and
                    (not before or last_end <= before) and before < start <= last <= end < 1 << 64 and
                    (first == final) == (start == last)):
                yield f'GOP {name} spans', 'FAIL', 'inconsistent pixel run order or timestamps'
                break
            # The first and last positive copies bound the observed span. The
            # old negative sample and the next event bound the outer window.
            outer = f'{end - before} us' if before else 'unknown (no baseline)'
            runs.append(f'copies {first}..{final}: observed {last - start} us, outer {outer}, by {row[-1]}')
            last_copy, last_end = final, end
        else:
            if runs:
                yield f'GOP {name} spans', 'INFO', '; '.join(runs) + '; pixel samples only'
    samples = dict.fromkeys(re.findall(prefix + r'sample=([1-9]|1[0-2]) copy=(\d{1,10}) us=(\d{1,20}) '
                                      r'capture_us=(\d{1,20})\r?$', text, re.M))
    if samples:
        details = ', '.join(f'#{n} {elapsed} us' for n, _, _, elapsed in samples)
        yield 'GOP sampling', 'INFO', f'post-copy work before enqueue: {details}; excludes USB'


def observer_settings(progress):
    """A completed Settings launch requires separate UI evidence."""
    for pid, events in progress.settings_events.items():
        detail = ', '.join(row[0] for row in events.values())
        if 'activation' in events and 'exit' in events:
            start, end = events['activation'][1], events['exit'][1]
            if start is not None and end is not None and end >= start:
                detail += f'; activation to exit {end - start} us'
        failed = any(row[2] for row in events.values())
        yield 'Settings', 'FAIL' if failed else 'PARTIAL', f'PID {pid}: {detail}'


def io_routes_valid(match, walk):
    """Cross-check only the successful legacy UFS walk, not live DMA ownership."""
    if walk is None:
        return False
    groups, used, slot, bank, reuse = walk
    banks = int(match[1])
    if not (2 <= banks <= 128 and 0 < bank < banks):
        return False
    occupied = {}
    for sid, raw in ((0x40, match[2]), (0x4a0, match[3])):
        fields = raw.split(',')
        hits, index, cb, kind = map(int, fields[:4])
        mask = int(fields[4], 16)
        if not hits:
            if index or cb or kind or mask:
                return False
            continue
        if (hits != 1 or index >= groups or index == slot or mask > 0x7fff or
                not ((sid ^ 0x60) & ~mask) or (cb != 0 if kind else cb >= banks or cb == bank)):
            return False
        occupied[sid] = index, cb, kind, mask
    if len({r[0] for r in occupied.values()}) + reuse > used:
        return False
    # A slot that covers both SIDs must appear identically in both tuples.
    for sid, route in occupied.items():
        peer = occupied.get(0x4a0 if sid == 0x40 else 0x40)
        if not ((0x40 ^ 0x4a0) & ~route[3]):
            if peer != route:
                return False
        elif peer and route[0] == peer[0]:
            return False
    return True


def observer_inventory(text):
    """One row per cold survey, whether or not the serial echo survived."""
    walk = None
    route = r'([0-9]{1,3},[0-9]{1,3},[0-9]{1,3},[0-2],[0-9a-f]{1,4})'
    records = (
        ('Wi-Fi GCC', 'WIFI gcc', r'status=0 reads=18 core=[0-9a-f]{1,8} phy=[0-9a-f]{1,8} '
         r'off=[0-7]?[0-9a-f] writes=0', 'no PCIe link inferred'),
        ('BT GCC', 'BT gcc', r'status=0 reads=10 se=[0-9a-f]{1,8} off=1?[0-9a-f] writes=0',
         'no UART access inferred'),
        ('WCN keys', 'WCN rails', r'valid=ff reads=([1-9][0-9]{0,3}) writes=0', 'lookup only'),
        ('WCN pins', 'WCN pins', r'status=0 reads=28 mux=[0-9a-f]{1,7} oe=[0-7]?[0-9a-f] '
         r'in=[0-7]?[0-9a-f] latch=[0-7]?[0-9a-f] writes=0', 'TLMM snapshot only'),
        ('WCN streams', 'WCN smmu', r'source=ufs groups=([0-9]{1,3}) valid=([0-9]{1,3}) match=([0-7]) '
         r'mask=([0-7]) multi=([0-7]) cb=([0-7]) bypass=([0-7]) fault=([0-7]) '
         r'ufs=([0-9]{1,3}),([0-9]{1,3}) reuse=([01]) extra=0', 'legacy planner view only, no DMA grant'),
        ('IO streams', 'IO smmu', r'source=ufs banks=([0-9]{1,3}) usb=' + route + ' ipa=' + route + ' extra=0',
         'USB and IPA legacy matches only, no DMA grant'),
        ('L14B control', 'ADSP L14B', r'rc=0 complete=3 raw=c80,1,7 match=7 held=0(?: wait=0)?',
         'VRM comparison only, not ARC authorization'),
        ('ADSP requests', 'ADSP rail-check', r'before=([0-7],[0-4],[0-3]) active=7,4,3 after=\1 '
         r'rc=0 release=0 held=0', 'HLOS requests only, not DSP Ready'),
    )
    for label, key, pattern, limit in records:
        # These are one-shot messages. Never let a later success hide a fault.
        rows = re.finditer(r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J ' + re.escape(key) +
                           r' ([^\r\n]*)\r?$', text, re.M)
        first = next(rows, None)
        if first is None:
            continue
        value = first[1]
        if any(row[1] != value for row in rows):
            yield label, 'PARTIAL', 'conflicting one-shot records'
            continue
        match = re.fullmatch(pattern, value)
        valid = match and (key != 'WCN rails' or int(match[1]) <= 8192)
        if match and key == 'WCN smmu':
            groups, used, found, mask, multi, cb, bypass, fault, slot, bank, reuse = map(int, match.groups())
            routes = set(re.findall(r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J UFS RO SMMU '
                                    r'slot=([0-9]+) bank=([0-9]+) reuse=([01]) ', text, re.M))
            valid = (1 <= groups <= 128 and used + (1 - reuse) <= groups and slot < groups and bank < 128 and
                     used >= reuse + bool(found) + bool(multi) and (cb | bypass | fault) == found and
                     not (mask | multi) & ~found and not ((cb & bypass) | (cb & fault) | (bypass & fault)) & ~multi and
                     routes == {(str(slot), str(bank), str(reuse))})
            if valid:
                walk = groups, used, slot, bank, reuse
        if match and key == 'IO smmu':
            valid = io_routes_valid(match, walk)
        yield label, 'INFO' if valid else 'PARTIAL', f'{value[:145]}; {limit}'


def observer_ufs_link(text):
    """Report a single local attribute sample, allowing an identical console echo."""
    rows = set(re.findall(r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J UFS RO link ([^\r\n]*)\r?$', text, re.M))
    if not rows:
        return
    pattern = (r'rc=([0-5]) count=([0-6]) code=([0-9a-f]{1,2}) lanes=([12]),([12]) '
               r'gear=([1-5]),([1-5]) series=([12]) mode=([14][14])')
    match = re.fullmatch(pattern, next(iter(rows))) if len(rows) == 1 else None
    if not match or match.groups()[:3] != ('0', '6', '0'):
        state = 'FAIL' if any(row.startswith(('rc=3 ', 'rc=4 ', 'rc=5 ')) for row in rows) else 'PARTIAL'
        yield 'UFS link', state, next(iter(rows))[:150] if len(rows) == 1 else 'conflicting local samples'
        return
    tx, rx, tg, rg, series, mode = match.groups()[3:]
    yield 'UFS link', 'INFO', (f'TX G{tg} x{tx}, RX G{rg} x{rx}, Rate {"AB"[int(series)-1]}, '
                              f'PA_PWRMode 0x{mode}')


def observer_ufs_reuse(text):
    """The shadow stores tags only. These are potential hits, not avoided reads."""
    latest = (0, 0, 0, 0, 0)
    for row in re.finditer(r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J UFS RO shadow slots=4096 '
                           r'reads=([0-9]{1,20}) blocks=([0-9]{1,20}) full=([0-9]{1,20}) '
                           r'hits=([0-9]{1,20}) singles=([0-9]{1,20})\r?$', text, re.M):
        current = tuple(map(int, row.groups()))
        reads, blocks, full, hits, singles = (a - b for a, b in zip(current, latest))
        # Print happens after unlocking. Drop duplicate and out-of-order echoes.
        if reads <= 0 or reads % 16384 or max(current) >= 1 << 64:
            continue
        if not (0 <= singles <= reads and 0 <= full <= reads):
            continue
        # All non-singles have 2..32 blocks. Every miss needs a missing block.
        if not 2 * reads - singles <= blocks <= singles + 32 * (reads - singles):
            continue
        if full + max(0, full - singles) <= hits <= blocks - (reads - full):
            latest = current
    reads, blocks, full, hits, singles = latest
    if reads:
        yield 'UFS shadow', 'INFO', (f'4096 tags; full {full}/{reads} ({full/reads:.2%}), '
                                     f'blocks {hits}/{blocks} ({hits/blocks:.2%}), '
                                     f'single {singles}/{reads} ({singles/reads:.2%}); no reads skipped')


def observer_ufs_cache(text):
    """The two windows share a cache; each physical checkpoint is unique."""
    prefix = r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J UFS RO '
    failure = re.search(prefix + r'failure ([^\r\n]+)', text, re.M)
    if failure:
        yield 'UFS failure', 'FAIL', failure[1][:144]
    sizes = set(re.findall(prefix + r'cache bytes=([^\r\n]*)\r?$', text, re.M))
    latest = (0, 0, 0, 0)
    invalid = False
    counters = re.compile(r'4096 physical=([0-9]{1,20}) singles=([0-9]{1,20}) '
                          r'hits=([0-9]{1,20}) rejected=([0-9]{1,20})')
    for row in re.finditer(prefix + r'cache slots=([^\r\n]*)\r?$', text, re.M):
        match = counters.fullmatch(row[1])
        if not match:
            invalid = True
            continue
        current = tuple(map(int, match.groups()))
        if current == latest or (current[0] < latest[0] and all(a <= b for a, b in zip(current, latest))):
            continue  # Logging after unlock can reorder timestamped and plain echoes.
        physical, singles, hits, rejected = (a - b for a, b in zip(current, latest))
        # Every verified single-block miss needs one physical command. No hit
        # limit per command: repeated reads of a hot block need no transport.
        if (physical <= 0 or physical % 16384 or rejected < 0 or not 0 <= hits <= singles <= physical + hits
                or max(current) >= 1 << 64 or current[0] + current[2] >= 1 << 64):
            invalid = True
            continue
        latest = current
    physical, singles, hits, rejected = latest
    if not sizes and not physical and not invalid:
        return
    if sizes == {'0'} and not physical and not invalid:
        yield 'UFS cache', 'INFO', 'allocation unavailable; physical-read fallback'
    elif sizes != {'16777216'}:
        yield 'UFS cache', 'PARTIAL', 'missing, invalid or conflicting allocation evidence'
    elif not physical:
        yield 'UFS cache', 'PARTIAL', '16 MiB allocated; no valid counter sample'
    else:
        logical = physical + hits
        rate = f'{hits/singles:.2%}' if singles else 'n/a'
        state = 'FAIL' if rejected or failure else 'PARTIAL' if invalid else 'INFO'
        yield 'UFS cache', state, (f'16 MiB; physical {physical}, hits {hits}/{logical} ({hits/logical:.2%}), '
                                   f'verified singles {hits}/{singles} ({rate}), rejected {rejected}' +
                                   ('; inconsistent sample' if invalid else ''))


def observer_ufs_ahead(text):
    """Pair cumulative read-ahead counters with verified cache checkpoints."""
    prefix = r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J UFS RO '
    rows = re.findall(prefix + r'ahead ([^\r\n]*)\r?$', text, re.M)
    if not rows:
        return
    cache = {}
    invalid = False
    failed = bool(re.search(prefix + r'failure ', text, re.M))
    for row in re.findall(prefix + r'cache slots=([^\r\n]*)\r?$', text, re.M):
        m = re.fullmatch(r'4096 physical=([0-9]{1,20}) singles=([0-9]{1,20}) '
                         r'hits=([0-9]{1,20}) rejected=([0-9]{1,20})', row)
        if not m:
            invalid = True
            continue
        physical, singles, hits, rejected = map(int, m.groups())
        if rejected >= 1 << 64:
            invalid = True
            continue
        failed |= rejected != 0
        if cache.setdefault(physical, (singles, hits)) != (singles, hits):
            invalid = True
    points = {}
    formats = set()
    for row in rows:
        m = re.fullmatch(r'physical=([0-9]{1,20}) bursts=([0-9]{1,20}) fetched=([0-9]{1,20}) '
                         r'consumed=([0-9]{1,20})(?: resumed=([0-9]{1,20}))?', row)
        if not m:
            invalid = True
            continue
        formats.add(m[5] is not None)
        physical, *values = map(int, m.groups('0'))
        if physical not in cache or points.setdefault(physical, values) != values:
            invalid = True
    # Both reports are emitted under one sample number, but their plain and
    # timestamped echoes may arrive out of order. Do not bridge lost pairs.
    invalid |= cache.keys() != points.keys()
    invalid |= len(formats) != 1
    last = (0,) * 7
    for physical, (bursts, fetched, used, resumed) in sorted(points.items()):
        singles, hits = cache[physical]
        point = physical, singles, hits, bursts, fetched, used, resumed
        commands, requests, cached, runs, blocks, first_hits, delayed = (a-b for a, b in zip(point, last))
        if (max(point) >= 1 << 64 or physical + hits >= 1 << 64 or commands <= 0 or commands % 16384 or
                not 0 <= delayed <= runs <= requests - cached <= commands or not runs <= blocks <= runs * 3 or
                not 0 <= first_hits <= cached or used > fetched):
            invalid = True
            continue
        invalid |= commands != 16384
        last = point
    physical, _, _, bursts, fetched, used, resumed = last
    invalid |= physical != max(cache, default=0) or not physical
    yield 'UFS read-ahead', 'FAIL' if failed else 'PARTIAL' if invalid else 'INFO', (
        f'physical {physical}, bursts {bursts}, consumed {used}/{fetched} extra blocks' +
        (f', resumed {resumed}' if formats == {True} else '') +
        ('; root read failure or rejection' if failed else '') +
        ('; inconsistent or missing checkpoint' if invalid else ''))


def observer_gpu_controls(text):
    """Cross-check the non-graphics SCTLR snapshot against the complete cold walk."""
    prefix = r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J GPU SMMU '
    def lines(name):
        return set(re.findall(prefix + name + r' ([^\r\n]*)\r?$', text, re.M))

    rows = lines('controls')
    if not rows:
        return
    banks = {}
    for row in rows:
        match = re.fullmatch(r'first=(2|6|10|14|18) values=([0-9a-f]{1,8}(?:,[0-9a-f]{1,8}){3}) mapped=0', row)
        if not match:
            break
        for offset, raw in enumerate(match[2].split(',')):
            banks[int(match[1]) + offset] = int(raw, 16)
    if len(rows) != 5 or len(banks) != 20:
        yield 'GPU contexts', 'PARTIAL', 'missing, malformed or conflicting CB2..21 rows'
        return
    common, any_bits, retained = 0xffffffff, 0, 0
    for index, value in banks.items():
        common &= value
        any_bits |= value
        if value:
            retained |= 1 << index
    if any_bits & 1:
        yield 'GPU contexts', 'FAIL', 'enabled context in an inactive snapshot'
        return
    scan = '4 reads=140 last=35000 valid=0 nonfault=0 sid5=0 active=0 slot=255 cb=255 mapped=0'
    summary = f'smr=0 all=0 any=0 cb={retained:x} all={common:x} any={any_bits:x} mapped=0'
    if set(re.findall(prefix + r'scan=([^\r\n]*)\r?$', text, re.M)) != {scan} or lines('retained') != {summary} or retained != 0x3ffffc:
        yield 'GPU contexts', 'PARTIAL', 'incomplete or inconsistent busy survey'
        return
    yield 'GPU contexts', 'INFO', (f'CB2..21 disabled, {len(set(banks.values()))} distinct SCTLR values, '
                                   f'common={common:x} union={any_bits:x}, no cold bank')


def observer_touch_delivery(text):
    """Count accepted tip transitions separately from sensor and report counts."""
    prefix = r'^(?:\[ *[0-9]+\.[0-9]+\]: )?NX769J TOUCH delivery '
    rows = re.findall(prefix + r'([^\r\n]*)\r?$', text, re.M)
    if not rows:
        return
    last = (0,) * 6
    invalid = False
    for row in rows:
        m = re.fullmatch(r'presses=([0-9]{1,10}) lifts=([0-9]{1,10}) active=([0-9]{1,2}) '
                         r'pending=([0-9a-f]{1,3}) refused=([0-9]{1,10}) retries=([0-9]{1,10})', row)
        if not m:
            invalid = True
            continue
        current = tuple(int(x, 16 if i == 3 else 10) for i, x in enumerate(m.groups()))
        presses, lifts, active, pending, refused, retries = current
        if (presses - lifts != active or active > 10 or pending >= 1024 or pending.bit_count() > active
                or max(current) >= 1 << 32 or retries > 3 * refused
                or any(current[i] < last[i] for i in (0, 1, 4, 5))):
            invalid = True
            continue
        last = current
    presses, lifts, active, pending, refused, retries = last
    state = 'PARTIAL' if invalid or pending or active or refused else 'PASS' if presses else 'INFO'
    yield 'touch delivery', state, (f'{presses} presses, {lifts} lifts, {active} active, pending {pending:x}, '
                                    f'{refused} refused, {retries} retries' + (' (inconsistent)' if invalid else ''))


def observer_hardware(text):
    """Report the D94AP hardware stages independently. Never infer user-visible actions."""
    # Each window shares the same cumulative, single-slot transport counters.
    # Ignore stale echoes. One command covers between one and 32 4 KiB blocks.
    latest = (0, 0, 0, 0)
    spins = None
    for row in re.findall(r'^(?:\[ *\d+\.\d+\]: )?NX769J UFS RO reads=(\d{1,20}) blocks=(\d{1,20}) '
                          r'read_us=(\d{1,20}) pauses=(\d{1,20})(?: spins=(\d{1,20}))?\r?$', text, re.M):
        current = tuple(map(int, row[:4]))
        fast = int(row[4]) if row[4] else None
        count, blocks, elapsed, pauses = (n - old for n, old in zip(current, latest))
        if (count > 0 and count % 16384 == 0 and count <= blocks <= 32 * count and elapsed > 0 and
                pauses >= 0 and max(current) < 1 << 64):
            if fast is not None and not 0 <= fast - (spins or 0) <= min(64 * count, pauses):
                continue
            if latest[0] and (fast is None) != (spins is None):
                continue
            latest, spins = current, fast
    count, blocks, elapsed, pauses = latest
    if count:
        mode = '' if spins is None else f'; {spins} yields, {pauses - spins} paced'
        yield 'UFS reads', 'INFO', (f'{count} reads, {blocks} blocks, {elapsed} us, {pauses} poll pauses; '
                                   f'{elapsed/count:.1f} us/read, {pauses/count:.2f} pauses/read{mode}')
    yield from observer_ufs_link(text)
    yield from observer_ufs_reuse(text)
    yield from observer_ufs_cache(text)
    yield from observer_ufs_ahead(text)
    yield from observer_inventory(text)
    yield from observer_gpu_controls(text)
    yield from observer_timing(text)
    yield from observer_bar(text)
    yield from observer_blanks(text)
    yield from observer_spans(text)
    totals = re.findall(r'NX769J GOP totals swaps=(\d+) refused=(\d+) copies=(\d+) retired=(\d+) '
                        r'blanks=(\d+) errors=(\d+)\b', text)
    # ram07 predates periodic totals. Do not infer any unreported counts.
    events = re.findall(r'NX769J GOP retired=(\d+) copies=(\d+) blanks=(\d+) errors=(\d+)\b', text)
    if totals or events:
        prefix, refused = '', 0
        if totals:
            swaps, refused, copies, retired, blanks, errors = map(int, totals[-1])
            prefix = f'{swaps} swaps, {refused} refused, '
        else:
            retired, copies, blanks, errors = map(int, events[-1])
        state = 'PASS' if copies and retired and not refused else 'PARTIAL'
        if errors or 'NX769J GOP transfer failure=' in text:
            state = 'FAIL'
        yield 'GOP transfers', state, prefix + f'{copies} CPU copies, {retired} retired, {blanks} blanks, {errors} errors'
    elif 'NX769J GOP ' in text:
        yield 'GOP transfers', 'PARTIAL', 'no retirement captured'

    registered = {}
    for device, prefix in (('keys', ''), ('touch', 'touch ')):
        states = list(re.finditer(r'NX769J HID ' + prefix + r'interface=([01]) driver=([01]) '
                                  r'registered=([01]) active=([01])\b', text))
        if not states:
            continue
        last = states[-1]
        ready = last.groups() == ('1', '1', '1', '1')
        if ready:
            # Kernel and serial echo can duplicate the final state. Use the first
            # ready line after the last inactive or unregistered observation.
            start = next((m.end() for m in reversed(states) if m.groups() != last.groups()), 0)
            registered[device] = text[text.index(last[0], start):]
        yield 'HID ' + device, 'PASS' if ready else 'PARTIAL', last[0]

    polls = re.findall(r'NX769J KEYS polls (\d+) events (\d+) faults (\d+)\b', text)
    if polls or 'keys' in registered or 'NX769J KEYS parked after' in text:
        paired = side_key_pairs(registered.get('keys', ''), direct=True)
        if 'NX769J KEYS parked after' in text:
            yield 'side keys', 'FAIL', 'sampler parked after bus faults'
        else:
            sample = '%s polls, %s events, %s faults; ' % polls[-1] if polls else ''
            detail = sample + 'post-registration callback pairs: ' + (', '.join(sorted(paired)) or 'none')
            yield 'side keys', 'PASS' if paired == SIDE_KEY_USAGES.keys() else 'PARTIAL', detail

    if 'NX769J TOUCH ' in text or 'touch' in registered:
        running = all(item in text for item in ('NX769J TOUCH chip BERLIN patch 9916R',
                      'drv 18 sen 40, touch data 0x10308', 'NX769J TOUCH running:'))
        samples = re.findall(r'NX769J TOUCH polls (\d+) frames (\d+) contacts (\d+) downs (\d+) '
                             r'bad (\d+)/(\d+) resets (\d+)\b', text)
        detail = 'GT9916R polling not established'
        if samples:
            detail = '%s polls, %s frames, %s contacts, %s downs, bad %s/%s, %s resets' % samples[-1]
        polling = running and samples and int(samples[-1][0]) > 0
        yield 'Goodix polling', 'PASS' if polling else 'PARTIAL', detail
        reports = re.findall(r'NX769J HID report=3 contacts=(?:[1-9]|10) status=0x([0-9a-f]+) '
                             r'accepted=(\d+) refused=(\d+)\b', registered.get('touch', ''))
        accepted = reports and int(reports[-1][0], 16) == 0 and int(reports[-1][1]) > 0
        ok = polling and int(samples[-1][3]) and accepted and int(reports[-1][2]) == 0
        detail = ('accepted %s, refused %s; check lift and UI separately' % reports[-1][1:] if reports
                  else 'no post-registration report 3 observed')
        yield 'touch reports', 'PASS' if ok else 'PARTIAL', detail

    yield from observer_touch_delivery(text)

    # Neither probe is part of the CPU-only RAM build. Absence is not a failed sweep.
    for name, marker in (('power gauge', 'NX769J BATT '), ('GPU', 'NX769J GPU ')):
        detail = 'records present; inspect separately' if marker in text else 'not observed in this capture'
        yield name, 'INFO', detail


def verdicts(text, *, frame=None):
    out = []

    # The first milestone is the one every later row assumes: a kernel that hands the
    # boot to userland and stays up. A panic anywhere outranks a UI that appeared before
    # it, so the panic is read first.
    observer = None
    raw = text if isinstance(text, bytes) else text.encode('utf-8')
    if EARLY_MARKER in raw:
        if raw.count(EARLY_MARKER) != 1:
            return [('first light', 'FAIL', 'multiple D94AP boots in one capture')]
        raw = raw[raw.index(EARLY_MARKER):]
        observer = ObserverText()
        text = (observer.console(raw) + observer.pending).decode('utf-8', errors='replace')
    elif isinstance(text, bytes):
        text = text.decode('utf-8', errors='replace')
    detector = PanicDetector()
    observed = text + '\n' + frame[2] if frame and frame[0] == 'PASS' else text
    detector.observe(observed.encode('utf-8'))
    panic = detector.reason()
    # A kernel log can name a system path before the first process runs.
    userland = text.count('process: launchd:1 ') if observer else (
        text.count('memorystatus_update') + text.count('/System/Library/'))
    if panic:
        out.append(("first light", "FAIL", "the boot panicked: " + panic))
    elif observer and observer.failure:
        out.append(('first light', 'FAIL', observer.failure))
    elif userland:
        out.append(("first light", "PASS",
                    "kernel handed over and userland ran (%d userland line(s))" % userland))
    elif observer:
        reached = observer.progress.last or observer.stage or 'DarwinBoot handoff'
        out.append(('first light', 'PARTIAL', reached + ', no user space confirmed'))
    elif "Darwin Kernel Version" in text:
        out.append(("first light", "PARTIAL", "kernel banner present, no user space confirmed"))
    else:
        out.append(("first light", "FAIL", "no kernel output in the capture"))
    if observer and observer.progress.events:
        out.append(('XNU checkpoints', 'INFO', ' -> '.join(observer.progress.events.values())))
    if observer:
        out.extend(('DarwinBoot', 'INFO', detail) for detail in observer.progress.handoff)
        for name, pids in sorted(observer.progress.helper_pids.items()):
            count = str(len(pids)) + ('+' if len(pids) == 64 else '')
            out.append((name.decode(), 'INFO', f'{count} distinct PIDs with corpse records'))
        out.append(('cdc frames', *observer_frames(raw, text)))
        out.extend(observer_hardware(text))
        out.extend(observer_settings(observer.progress))
        return out
    requests = len(SHOT_REQUEST.findall(text))
    refused = len(SHOT_REFUSED.findall(text))
    if frame is not None:
        out.append(('cdc frames', *frame[:2]))
    elif refused:
        out.append(("cdc frames", "FAIL", "%d refusal(s) and no verified reply" % refused))
    elif requests:
        out.append(("cdc frames", "PARTIAL", "request logged, but no raw screenshot reply was supplied"))
    else:
        out.append(("cdc frames", "FAIL", "no raw screenshot reply was supplied"))

    report = report_module()
    keys = "\n".join(report.keys_section(observed))
    base = report.keys_baseline_module().verdicts(observed)
    wrong = [(name, why) for name, state, why in base if state == "INCONSISTENT"]
    phantom = [(name, why) for name, state, why in base if state == "PRESSED"]
    clean = base and all(state == "RELAXED" for _n, state, _w in base)
    parked = re.search(r'KEYS parked after (\d+) faults', observed)
    paired = side_key_pairs(observed)
    if wrong:
        # A field that disagrees with its own raw bytes means the line cannot be
        # read as evidence for anything, so it is settled before the rest.
        out.append(("side keys", "FAIL",
                    "the baseline line contradicts itself: %s %s" % wrong[0]))
    elif parked:
        # Parking is the sampler's last-line defence: it stops polling, so a
        # delivered self test edge no longer means a press can be delivered.
        out.append(("side keys", "FAIL", "the sampler parked after %s faults" % parked.group(1)))
    elif paired == SIDE_KEY_USAGES.keys():
        out.append(("side keys", "PASS", "all three physical press/release pairs reached the HID queue; check the UI separately"))
    elif paired:
        missing = ', '.join(name for name in SIDE_KEY_USAGES if name not in paired)
        out.append(("side keys", "PARTIAL", "matched physical HID pairs; still missing: " + missing))
    elif phantom:
        out.append(("side keys", "PARTIAL", "%s read pressed at boot; verify release and polarity" % phantom[0][0]))
    elif "presses:" in keys and "none in this capture" not in keys:
        out.append(("side keys", "PARTIAL", "physical edges observed without matching HID press/release pairs"))
    elif clean:
        # The bus answered and every line read relaxed at boot. That is the state a
        # press has to change, so it is progress without being the milestone.
        out.append(("side keys", "PARTIAL",
                    "the sampler answered and every line read relaxed at boot"))
    elif "the delivery path works" in keys:
        out.append(("side keys", "PARTIAL", "the boot self test was delivered and nothing was pressed"))
    elif "refused the edge" in keys:
        out.append(("side keys", "FAIL", "the button service refused the self test edge"))
    else:
        out.append(("side keys", "FAIL", "no key line in the capture"))

    scan = [line for line in text.splitlines() if "BATT scan:" in line]
    boot_scans = GAUGE_BOOT_SCAN.findall(text)
    if not scan:
        if boot_scans:
            mapped, pairs = boot_scans[-1]
            out.append(('gauge scan', 'PASS' if int(pairs) else 'PARTIAL',
                        f'boot scan: {mapped} mapped peripherals, {pairs} consistent voltage pairs'))
        else:
            out.append(("gauge scan", "FAIL", "no scan line in the capture"))
    elif any("candidate(s) from" in line for line in scan):
        summary = scan[-1].split("NX769J BATT scan: ", 1)[-1]
        if " 0 candidate" in scan[-1]:
            out.append(("gauge scan", "PARTIAL", "the range was read and no window ranks: " + summary))
        else:
            out.append(("gauge scan", "PASS", summary))
    else:
        out.append(("gauge scan", "PARTIAL", "the scan stopped after " + scan[-1].split("NX769J BATT scan: ", 1)[-1]))

    auto = gauge_auto_verdict(text)
    out.append(('gauge auto', *auto))

    gauge = "\n".join(report.gauge_section(text, 1))
    sweep = "\n".join(report.sweep_section(text))
    if auto[0] == 'PASS':
        out.append(('power gauge', 'PASS', 'repeated valid samples from the configured address'))
    elif 'gauge candidate: ppid' in gauge:
        detail = 'heuristic only: ' + gauge.splitlines()[-1]
        if boot_scans and boot_scans[-1][1] == '0':
            detail += '; the boot scan found no consistent voltage pair'
        out.append(('power gauge', 'PARTIAL', detail))
    elif "gaps:" in sweep:
        out.append(("power gauge", "FAIL", "incomplete sweep: " + sweep.split("gaps: ", 1)[1]))
    else:
        out.append(("power gauge", "FAIL", "the sweep covered the bus and no window ranks as the gauge"))

    # A probe can finish while the device transmits a frame. Include the
    # verified sidecar console bytes in the same run as the raw log.
    blit, air, xproc, stream, quartz = report.metal_verdicts(observed, include_quartz=True)
    for name, (state, reason) in [('gpu Vulkan', report.vulkan_verdict(observed)),
                                  ('gpu Metal blit', blit), ('gpu Metal AIR', air),
                                  ('gpu Metal xproc', xproc), ('gpu Metal streams', stream),
                                  ('gpu QuartzCore', quartz)]:
        out.append((name, 'PARTIAL' if state == 'INCOMPLETE' else state, reason))
    out.append(('gpu system compositor', *compositor_verdict(observed)))

    gpu = "\n".join(report.gpu_section(text))
    ring = "\n".join(report.ring_decode(text, None))
    refused_init = re.search(r'cp init: refused ([0-9a-f]+)', text)
    # Any progress counts, so the furthest read pointer in the capture is the one to judge:
    # a later sample can read zero because the ring went quiet after the first burst.
    seen = [(int(r, 16), int(w, 16), int(s, 16)) for r, w, s in RING_POINTERS.findall(text)]
    rptr, wptr, shadow = max(seen) if seen else (None, None, None)
    # A sampled packet does not prove that the CP advanced or that a draw completed.
    consumed = rptr is not None and (rptr > 0 or shadow > 0)
    if refused_init:
        out.append(("gpu stream", "FAIL", "CP_INIT refused with %s: no command stream started" %
                    refused_init.group(1)))
    elif "desync at" in ring:
        out.append(("gpu stream", "FAIL", "lost alignment: " + ring.split("desync at ", 1)[1].splitlines()[0]))
    elif "overruns the window" in ring:
        out.append(("gpu stream", "PARTIAL", "window too short: " +
                    ring.split("overruns the window", 1)[1].splitlines()[0].strip()))
    elif consumed:
        out.append(("gpu stream", "PASS", "CP progress only (rptr %x, wptr %x, shadow %x)"
                    % (rptr, wptr, shadow)))
    elif rptr is not None and "opcode error" in gpu and "type 7 opcode" in ring:
        out.append(("gpu stream", "PARTIAL",
                    "the CP read none of the %d published words; the sampled opcode is only a candidate" % wptr))
    elif rptr is not None:
        out.append(("gpu stream", "FAIL",
                    "the ring was published and the CP read none of it (rptr 0, shadow %x)" % shadow))
    elif "no NX769J GPU exec line" in gpu:
        out.append(("gpu stream", "FAIL", "no execution line: the GPU path reached no ring"))
    else:
        out.append(("gpu stream", "PARTIAL", "no ring window in the capture"))
    packed = POWERUP_COUNT.search(text)
    if not packed:
        out.append(("gpu power-up list", "PARTIAL", "no power-up line: the CP path did not run"))
    elif int(packed.group(1)) == 17:
        out.append(("gpu power-up list", "PASS", "17 registers reached CP_ME_INIT"))
    else:
        out.append(("gpu power-up list", "FAIL",
                    "the CP got %s registers and the pinned list has 17" % packed.group(1)))

    base = RING_BASE.search(text)
    if not base:
        out.append(("gpu ring base", "PARTIAL", "no ring line: the ring was never attached"))
    elif int(base.group(1), 16) == 0:
        out.append(("gpu ring base", "FAIL", "CP_RB_BASE reads 0: the CP has no ring"))
    else:
        out.append(("gpu ring base", "PASS", "CP_RB_BASE %s" % base.group(1)))
    return out


def render(rows):
    width = max(len(name) for name, _state, _why in rows)
    lines = []
    for name, state, why in rows:
        lines.append("  %s  %-7s %s" % (name.ljust(width), state, why))
    counts = {}
    for _name, state, _why in rows:
        counts[state] = counts.get(state, 0) + 1
    lines.append("summary: " + ", ".join("%d %s" % (n, s.lower()) for s, n in sorted(counts.items())))
    return "\n".join(lines)


FULL = ("NX769J SHOT1 00000010\n"
        "NX769J KEYS power down\n"
        "NX769J KEYS pon 00 gpio 01 events 2 faults 0 worst 101 ms delivered 2 refused 0\n"
        "NX769J SPMI api 533 ppid 0013 owner 0\n"
        "NX769J SPMI api 559 ppid 0060 owner 0\n"
        "NX769J SPMI sweep slave 0 first 00 count 32: 2 mapped peripherals\n"
        "NX769J SPMI sweep slave 0 first a0 count 32: 2 mapped peripherals\n"
        "NX769J SPMI p 0060 r a0: 00 40 00 00 00 00 00 40 00 00 00 00 00 00\n"
        "NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 "
        "opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000\n"
        "NX769J GPU pm4 header 70660001 word 00000000\n"
        "pwrup list: 17 registers\n"
        "cp ring: base 03050000 cntl 0000020a\n"
        "NX769J GPU ring base 11c words 8: "
        + " ".join(["00000000"] * 4 + ["70670000"] + ["00000000"] * 3) + "\n")


def selftest():
    radio = 'NX769J WIFI gcc status=0 reads=18 core=22f801 phy=222801 off=3f writes=0\n'
    bt = 'NX769J BT gcc status=0 reads=10 se=80004000 off=1 writes=0\r\n'
    wcn = 'NX769J WCN rails valid=ff reads=2848 writes=0\n'
    rails = 'NX769J ADSP rail-check before=0,0,0 active=7,4,3 after=0,0,0 rc=0 release=0 held=0\n'
    vrm = 'NX769J ADSP L14B rc=0 complete=3 raw=c80,1,7 match=7 held=0\n'
    streams = ('NX769J UFS RO SMMU slot=106 bank=70 reuse=0 dma=0\n'
               'NX769J WCN smmu source=ufs groups=128 valid=4 match=7 mask=3 '
               'multi=2 cb=4 bypass=3 fault=2 ufs=106,70 reuse=0 extra=0\n')
    assert list(observer_inventory(streams))[0][1] == 'INFO'
    for old, new in [('groups=128', 'groups=129'), ('bank=70', 'bank=69'), ('cb=4', 'cb=0'), ('multi=2', 'multi=0'),
                     ('mask=3', 'mask=b'), ('extra=0', 'extra=1'), ('valid=4', 'valid=1')]:
        assert list(observer_inventory(streams.replace(old, new)))[0][1] == 'PARTIAL'
    io = 'NX769J IO smmu source=ufs banks=71 usb=1,4,12,0,1f ipa=1,5,0,2,0 extra=0\n'
    empty = 'NX769J IO smmu source=ufs banks=71 usb=0,0,0,0,0 ipa=0,0,0,0,0 extra=0\n'
    def io_state(text):
        rows = [state for name, state, _ in observer_inventory(text) if name == 'IO streams']
        return rows
    assert io_state(streams) == []
    assert io_state(streams + io + '[  1.2]: ' + io) == ['INFO']
    assert io_state(streams + empty) == ['INFO']
    assert io_state(streams + io.replace('1,4,12,0,1f', '1,4,0,1,0')) == ['INFO']
    for text in (io, streams + io + empty, streams + streams.replace('valid=4', 'valid=3') + io,
                 streams.replace('bank=70', 'bank=69') + io, streams + empty.replace('usb=0,0', 'usb=0,1')):
        assert io_state(text) == ['PARTIAL']
    for old, new in [('banks=71', 'banks=70'), ('banks=71', 'banks=129'), ('usb=1', 'usb=2'),
                     ('1,4,12', '1,106,12'), ('1,4,12', '1,128,12'), ('1,4,12', '1,4,70'),
                     ('1,4,12', '1,4,71'), ('1f', '8000'), ('1f', '20'), ('1f', 'zz'),
                     ('5,0,2', '5,1,2'), ('5,0,2', '4,0,2'), ('5,0,2', '5,0,3'), ('extra=0', 'extra=1')]:
        assert io_state(streams + io.replace(old, new)) == ['PARTIAL'], (old, new)
    assert list(observer_inventory(vrm))[0][1] == 'INFO'
    assert list(observer_inventory(vrm.rstrip() + ' wait=0\n'))[0][1] == 'INFO'
    assert list(observer_inventory(vrm.rstrip() + ' wait=1\n'))[0][1] == 'PARTIAL'
    assert list(observer_inventory(vrm.replace('c80', '0')))[0][1] == 'PARTIAL'
    stamp = '[   36.253332]: '
    inventory = list(observer_inventory(stamp + radio + radio + stamp + bt + stamp + wcn + rails))
    assert [name for name, state, _ in inventory if state == 'INFO'] == ['Wi-Fi GCC', 'BT GCC', 'WCN keys', 'ADSP requests']
    assert not list(observer_inventory('unrelated ' + radio))
    for bad in (radio.replace('off=3f', 'off=80'), bt + bt.replace('status=0', 'status=2'),
                wcn.replace('2848', '8193'), wcn.replace('writes=0', 'writes=1'),
                rails.replace('after=0', 'after=1'), rails.replace('rc=0', 'rc=5')):
        assert list(observer_inventory(bad))[0][1] == 'PARTIAL'

    # A baseline decides nothing by itself, so its three states are separate rows:
    # relaxed is progress, pressed may mean a held key, and a field
    # that disagrees with its own bytes cannot be evidence at all.
    relaxed = "NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0"
    phantom = "NX769J KEYS baseline pon 80 gpio 01 -> power 1 volume-down 0 volume-up 0"
    lying = "NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 1"
    rows = {name: state for name, state, _why in verdicts(relaxed)}
    assert rows["side keys"] == "PARTIAL", rows
    rows = {name: state for name, state, _why in verdicts(phantom)}
    assert rows["side keys"] == "PARTIAL", rows
    rows = {name: state for name, state, _why in verdicts(lying)}
    assert rows["side keys"] == "FAIL", rows
    pressed = relaxed + chr(10) + "NX769J KEYS volume up down"
    rows = {name: state for name, state, _why in verdicts(pressed)}
    assert rows["side keys"] == "PARTIAL", rows
    def key_press(name, usage, timestamp):
        return ''.join(f'NX769J KEYS HID queue accepted event {n} page 0xc usage 0x{usage:x} {edge} ts {stamp}\n'
                       f'NX769J KEYS {name} {edge} ts {stamp} callback yes\n'
                       for n, (edge, stamp) in enumerate((('down', timestamp), ('up', timestamp + 1)), 1))
    power = key_press('power', 0x30, 100)
    all_keys = power + key_press('volume up', 0xe9, 200) + key_press('volume down', 0xea, 300)
    assert side_key_pairs(power * 2) == {'power'}  # Kernel and echo repeat lines.
    assert side_key_pairs(power.replace('accepted event 2', 'dropped event 2')) == set()
    assert side_key_pairs(power.replace('KEYS power up', 'KEYS recovery power up')) == set()
    assert side_key_pairs(power.replace('usage 0x30', 'usage 0xe9')) == set()
    assert side_key_pairs(power.replace('page 0xc', 'page 0x1')) == set()
    assert side_key_pairs(power.replace('power up ts 101', 'power up ts 102')) == set()
    assert side_key_pairs(power.replace('callback yes', 'callback no')) == set()
    assert side_key_pairs('\n'.join(power.splitlines()[::2])) == set()  # Synthetic HID only.
    assert side_key_pairs(power + 'NX769J KEYS power down ts 103 callback yes\n') == set()
    for capture, expected in ((power, 'PARTIAL'), (all_keys, 'PASS')):
        rows = {name: state for name, state, _why in verdicts(relaxed + '\n' + capture)}
        assert rows['side keys'] == expected, rows
    rows = {name: state for name, state, _why in verdicts("NX769J panic: cdc=0x906" + chr(10) + "memorystatus_update")}
    assert rows["first light"] == "FAIL", rows
    why = [w for name, state, w in verdicts("NX769J panic: cdc=0x906") if name == "first light"][0]
    assert "cdc=0x906" in why, why
    rows = {name: state for name, state, _why in verdicts("memorystatus_update: x")}
    assert rows["first light"] == "PASS", rows
    rows = {name: state for name, state, _why in verdicts("Darwin Kernel Version 22.4.0")}
    assert rows["first light"] == "PARTIAL", rows
    rows = {name: state for name, state, _why in verdicts("nothing")}
    assert rows["first light"] == "FAIL", rows
    named = "NX769J panic: cdc=0x906" + chr(10) + chr(10) + '"AMFI: No PMGR?\n" @ConfigurationSettings.cpp:152'
    why = [w for name, state, w in verdicts(named) if name == "first light"][0]
    assert "PMGR latch" in why, why
    native = 'panic(cpu 7 caller 0xffff): "AMFI: No PMGR?"'
    for header in (native, ''.join(c * 2 for c in native)):
        _, state, why = verdicts('memorystatus_update\n' + header)[0]
        assert state == 'FAIL' and 'No PMGR?' in why, (state, why)
    rows = {name: state for name, state, _why in verdicts(FULL)}
    assert rows["gpu Vulkan"] == "PARTIAL", rows
    assert rows["gpu Metal blit"] == "PARTIAL", rows
    assert rows["gpu Metal AIR"] == "PARTIAL", rows
    assert rows["gpu Metal xproc"] == "PARTIAL", rows
    assert rows["gpu Metal streams"] == "PARTIAL", rows
    assert rows["gpu QuartzCore"] == "PARTIAL", rows
    blit = report_module().blit_sample()
    assert dict((n, s) for n, s, _ in verdicts(FULL + blit))['gpu Metal blit'] == 'PASS'
    assert dict((n, s) for n, s, _ in verdicts(blit.replace('spawn 0', 'spawn 2')))['gpu Metal blit'] == 'FAIL'
    vk_pass = report_module().vulkan_sample()
    assert dict((n, state) for n, state, _ in verdicts(FULL + vk_pass))["gpu Vulkan"] == "PASS"
    failed = FULL + vk_pass.replace('guard_changed 0', 'guard_changed 12')
    assert dict((n, state) for n, state, _ in verdicts(failed))["gpu Vulkan"] == "FAIL"
    assert rows["cdc frames"] == "PARTIAL", rows
    assert rows["side keys"] == "PARTIAL", rows
    assert rows["power gauge"] == "PARTIAL", rows
    assert rows["gpu stream"] == "PASS", rows
    stalled = FULL.replace('00000120/00000140 shadow 00000000', '00000000/00000140 shadow 00000000')
    rows = {name: (state, why) for name, state, why in verdicts(stalled)}
    assert rows["gpu stream"][0] == "PARTIAL", rows
    assert "read none of the 320" in rows["gpu stream"][1], rows
    quiet_ring = stalled.replace("cp-int 00005", "cp-int 00000")
    rows = {name: state for name, state, _why in verdicts(quiet_ring)}
    assert rows["gpu stream"] == "FAIL", rows
    plain = "\n".join(line for line in FULL.splitlines() if "BATT scan:" not in line)
    rows = {name: state for name, state, _why in verdicts(plain)}
    assert rows["gauge scan"] == "FAIL", rows
    scanned = FULL + "NX769J BATT scan: 1 candidate(s) from 4 window(s)\n"
    rows = {name: state for name, state, _why in verdicts(scanned)}
    assert rows["gauge scan"] == "PASS", rows
    empty = FULL + "NX769J BATT scan: 0 candidate(s) from 4 window(s)\n"
    rows = {name: state for name, state, _why in verdicts(empty)}
    assert rows["gauge scan"] == "PARTIAL", rows
    assert rows["gauge auto"] == "FAIL", rows
    arming = FULL + "NX769J BATT auto: ppid 0060 r a0 every 2000 ms\n"
    rows = {name: state for name, state, _why in verdicts(arming)}
    assert rows["gauge auto"] == "PARTIAL", rows
    wrong = FULL + "NX769J BATT auto: ppid 0034 r a0 every 2000 ms\n"
    rows = {name: state for name, state, _why in verdicts(wrong)}
    assert rows["gauge auto"] == "FAIL", rows
    why = [w for n, _s, w in verdicts(wrong) if n == "gauge auto"][0]
    assert "0034" in why and "0060/a0" in why, why
    sample = 'NX769J BATT auto: 78% 4008 mV, {} report(s), 0 reject(s)\n'
    assert gauge_auto_verdict(arming + sample.format(1) * 2)[0] == 'PARTIAL'
    assert gauge_auto_verdict(sample.format(15))[0] == 'PARTIAL'
    assert gauge_auto_verdict(arming.replace('r a0', 'r 0a') + sample.format(15))[0] == 'FAIL'
    assert gauge_auto_verdict(arming + 'NX769J BATT auto: off after 0 report(s), 15 reject(s)\n')[0] != 'PASS'
    assert gauge_auto_verdict(arming + sample.format(1) + 'NX769J BATT auto: now ppid 0060 r a0\n' +
                              sample.format(15))[0] == 'PARTIAL'
    rows = {name: state for name, state, _why in verdicts(arming + sample.format(1) + sample.format(15) * 2)}
    assert rows['gauge auto'] == rows['power gauge'] == 'PASS', rows
    boot_scan = FULL + 'NX769J BATT scanned 180 mapped peripherals, 0 consistent voltage pairs\n'
    rows = {name: state for name, state, _why in verdicts(boot_scan)}
    assert rows['gauge scan'] == rows['power gauge'] == 'PARTIAL', rows
    parked = FULL + "NX769J KEYS parked after 5 faults\n"
    rows = {name: state for name, state, _why in verdicts(parked)}
    assert rows["side keys"] == "FAIL", rows
    refused = FULL + "NX769J GPU cp init: refused e00002bc\n"
    rows = {name: state for name, state, _why in verdicts(refused)}
    assert rows["gpu stream"] == "FAIL", rows
    quiet = FULL.replace("NX769J SHOT1 00000010\n", "")
    rows = {name: state for name, state, _why in verdicts(quiet)}
    assert rows["cdc frames"] == "FAIL", rows
    denied = 'IOUC AGXDeviceUserClient failed MACF in process pid 55, backboardd\n'
    owners = ('NX769J GPU jobs backboardd submit 0 last 0/0 retire 0 last 0/0 drop 0 last 0/0\n'
              'NX769J GPU jobs SpringBoard submit 0 last 0/0 retire 0 last 0/0 drop 0 last 0/0\n'
              'NX769J GPU jobs mtltest submit 5 last 90/31 retire 5 last 90/31 drop 0 last 0/0\n')
    state, reason = compositor_verdict(denied + owners)
    assert state == 'FAIL' and 'mtltest 5/5/0' in reason, (state, reason)
    discovery = ('NX769J GPU discovery backboardd name 1 class 1 plugin 1 created 1 status 00000000 other 44 type 00000001\n'
                 'NX769J GPU discovery SpringBoard name 1 class 1 plugin 0 created 0 status 00000000 other 0 type 00000000\n')
    state, reason = compositor_verdict(denied + discovery + owners)
    assert state == 'FAIL' and 'driver objects 1' in reason and 'SpringBoard name/class 1/1, plugin requests 0' in reason
    assert reason.count('last driver status') == 1
    fragments = blit.splitlines(keepends=True)
    for stamp, expected in [('PASS', 'PASS'), ('FAIL', 'PARTIAL')]:
        rows = {n: s for n, s, _ in verdicts(''.join(fragments[:-1]), frame=(stamp, '', fragments[-1]))}
        assert rows['gpu Metal blit'] == expected, rows
    assert compositor_verdict(owners)[0] == 'PARTIAL'
    system = 'NX769J GPU jobs backboardd submit 2 last 55/33 retire 1 last 55/32 drop 1 last 55/33\n'
    state, reason = compositor_verdict(denied + owners + system)
    assert state == 'PARTIAL' and 'backboardd 2/1/1' in reason and 'presented' in reason, (state, reason)
    lost = FULL.replace(" ".join(["00000000"] * 4 + ["70670000"] + ["00000000"] * 3),
                        " ".join(["00000000"] * 4 + ["70660001", "12345678", "deadbeef", "00000000"]))
    rows = {name: (state, why) for name, state, why in verdicts(lost)}
    assert rows["gpu stream"][0] == "FAIL" and "[6]" in rows["gpu stream"][1], rows
    short = FULL.replace("pwrup list: 17 registers", "pwrup list: 16 registers")
    rows = {name: state for name, state, _why in verdicts(short)}
    assert rows["gpu power-up list"] == "FAIL", rows
    unringed = FULL.replace("cp ring: base 03050000", "cp ring: base 00000000")
    rows = {name: state for name, state, _why in verdicts(unringed)}
    assert rows["gpu ring base"] == "FAIL", rows
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("capture", nargs="?", type=Path)
    cli.add_argument('--sidecar', type=Path, help='verify the saved screenshot reply against CAPTURE')
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if args.sidecar and not args.capture:
        cli.error('--sidecar requires the original capture file')
    # Universal newline conversion would lose CPU1 frame boundaries.
    raw = args.capture.read_bytes() if args.capture else sys.stdin.buffer.read()
    if args.sidecar and EARLY_MARKER in raw:
        cli.error('D94AP uses embedded previews, not a 20F66 sidecar')
    frame = frame_verdict(args.capture, args.sidecar) if args.sidecar else None
    print(render(verdicts(raw, frame=frame)))
    return 1 if frame is not None and frame[0] == 'FAIL' else 0


if __name__ == "__main__":
    sys.exit(main())
