#!/usr/bin/env python3
"""Inspect the first swaps after scripted HID delivery in a closed 24A446 run.

COST timestamps mark accepted conversion reports. Producer CP deltas measure
device commands between snapshots. Neither establishes which pixels moved.
"""
import argparse
from bisect import bisect_left
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
import struct

from nx769j_cdc_boot import BOOT_LEASE
from nx769j_display_clock_abi import Cache, branch, ref, require
import nx769j_display_depth as depth
from nx769j_display_pacing import BEGIN
from nx769j_display_widget_trace import closed_raw
from nx769j_frame_cost import COST_RE
from nx769j_gpu_window import _clocks
import nx769j_ui_fps as fps


NOTIFY = re.compile(rb'SWEET FB: backboardd notifications type (\d{1,10}) (on|off)(?=[\r\n])')
REJECTED = re.compile(rb'^\[ *\d{1,12}\.\d{6}\]: NX769J NOTIFY72 backboardd rejected=([89]|[12]\d|3[01])\r?$', re.M)
BAD_ARGUMENT = b'SWEET FB: backboardd sel 72 in 4/0 out 0/0 -> 0xe00002c2'
TIMED = re.compile(rb'^\[ *(\d{1,12})\.(\d{6})\]: NX769J (GPU resident vote n=|TOUCH polls |'
                   rb'QUEUE swaps=)([^\r\n]{1,200})(?=[\r\n])', re.M)
ACK = re.compile(rb'\d+ level=11 mhz=\d+ bw=\d+ rc=0 error=0 peak_dC=\d+ mv=\d+ ack=11 fallback=0')
TOUCH = re.compile(rb'\d+ frames \d+ contacts (\d+) downs (\d+) bad \d+/\d+ resets \d+ .*')
QUEUE = re.compile(rb'(\d+) retired=(\d+) full=(\d+) timeouts=(\d+) wakes=\d+ missed=(\d+)')


def notification_abi(directory):
    """Verify the caller and both timer paths against this build's local cache."""
    cache = Cache(directory, widget_parent=True)

    def check(pc, *words):
        require(cache.read(pc, 4*len(words)) == struct.pack(f'<{len(words)}I', *words),
                f'Unexpected 24A446 instruction at {pc:#x}')

    def call(pc, index, target, name):
        require(branch(cache.read, pc) == cache.method(index, target, '_' + name + '_stub'),
                f'Unexpected 24A446 call at {pc:#x}')

    # The wrappers place their type in w1. The common implementation passes
    # that value as scalar input 2 with four arguments to selector 72.
    types = {}
    for key, name, index, pc, kind in (
            ('hotplug', 'HotPlugDetect', 11907202, 0x22ac3ad44, 0),
            ('vsync', 'VSync', 11907178, 0x22ac3a90c, 5),
            ('req_dcp_reset', 'ReqDCPReset', 11907206, 0x22ac3add4, 9)):
        cache.method(index, pc, '_IOMobileFramebufferEnable' + name + 'Notifications')
        check(pc + 20, 0x52800001 | kind << 5, 0xd61f089f)
        types[key] = kind
    cache.method(11907320, 0x22ac3d5e4, '_kern_EnableNotifications')
    check(0x22ac3d604, 0x2a0103e8)
    check(0x22ac3d618, 0xa901ffe8)
    check(0x22ac3d634, 0x52800901, 0x52800083)
    call(0x22ac3d644, 12128584, 0x2300dba90, 'IOConnectCallScalarMethod')
    # A run loop source can be returned even if the kernel rejected the port.
    call(0x22ac3df58, 12128880, 0x2300dcd40, 'IOConnectSetNotificationPort')
    check(0x22ac3df5c, 0xf94006c0)
    call(0x18462f650, 485292, 0x188150190, 'IOMobileFramebufferEnableHotPlugDetectNotifications')
    check(0x18462f570, 0x52800121)
    call(0x18462f574, 485307, 0x188150280, 'IOMobileFramebufferGetRunLoopSource')
    callback = cache.method(180248, 0x184782490,
        '__ZN2CA12WindowServer11IOMFBServer22req_dcp_reset_callbackEP21__IOMobileFramebufferPv')
    require(ref(cache.read, 0x18462f5b4, 16) == callback, 'Unexpected reset callback')
    # Bit 1 at +0x61f selects the framebuffer source in both methods.
    check(0x18447c370, 0x39400008 | 0x61f << 10, 0x37080788)
    check(0x184562890, 0x39400008 | 19 << 5 | 0x61f << 10, 0xf9403260, 0x370802c8)
    for pc, index, target, name in ((0x18447c434, 170688, 0x1844d8d8c, '_CADisplayTimerCreate'),
                                    (0x1845628e8, 170689, 0x1844d8fcc, '_CADisplayTimerAddToRunLoop')):
        require(branch(cache.read, pc) == cache.method(index, target, name), 'Changed CA timer path')
    call(0x184562908, 485293, 0x1881501a0, 'IOMobileFramebufferEnableVSyncNotifications')
    call(0x1844b99e4, 480064, 0x18813b0a0, 'mach_timebase_info')
    require(struct.unpack('<d', cache.read(0x184805180, 8))[0] == 1e-9, 'Changed time unit')
    # Verify the generic pan comparison, not a specific SpringBoard delegate.
    cache.method(188082, 0x184959488, '+[UIPanGestureRecognizer _defaultHysteresis]')
    check(0x184959488, 0x1e649000, 0xd65f03c0)  # fmov d0, #10.0; ret
    cache.selector(0x18495903c, '_defaultHysteresis')
    cache.selector(0x184e543dc, '_hysteresis')
    check(0x184e543e0, 0x1e602100, 0x540000ea)  # fcmp d8,d0 followed by b.ge
    return dict(types=types, selector=72, separate_ca_timer=True, timebase='mach_timebase_info',
                default_pan_hysteresis_pt=10)


def _costs(data):
    rows = {}
    damaged = data.count(b'NX769J COST ')
    for match in COST_RE.finditer(data):
        damaged -= 1
        seq, us, *counters = map(int, match.groups())
        if not (0 < us <= fps.U64 and 0 < seq <= fps.U64 and max(counters) <= fps.U32):
            raise ValueError('Invalid COST value')
        if rows.setdefault(seq, (us, counters)) != (us, counters):
            raise ValueError('Conflicting COST reports')
    samples = sorted((v[0], k) for k, v in rows.items())
    return samples, damaged


def _history(costs, down):
    # Keep up to 12 reports before contact. A missing sequence ends the history.
    i = bisect_left(costs, (down,)) - 1
    if i < 0:
        return None
    gaps = []
    for j in range(i, max(0, i-11), -1):
        t, seq = costs[j]
        prev, prior = costs[j-1]
        if prior + 1 != seq or prev >= t:
            break
        gaps.append(t-prev)
    return dict(last_to_down_us=down-costs[i][0], intervals_us=gaps[::-1],
                median_interval_us=median(gaps) if gaps else None)


def _one_job(before, after):
    if before is None:
        return None
    _, swap, begin, end, _, observed, jobs, ticks = after
    # Adjacent snapshots can straddle a new contact. The previous row must
    # still be the preceding compositor swap, with one retirement in between.
    if ((swap-before[1]) & fps.U32 == 1 and 0 < before[5] <= before[3] <= before[4]
            and before[5] < observed and 0 < begin <= observed <= end
            and jobs == before[6]+1 and before[6] and 0 < ticks-before[7] <= 192_000_000):
        return round((ticks-before[7])*5/96, 3)
    return None


def _bracket(rows, start, stop):
    before = max((r for r in rows if r[0] < start), default=None)
    after = min((r for r in rows if r[0] > stop), default=None)
    return dict(before=before, after=after)


def _horizontal(points):
    """Reproduce Replay and DigitizerReport quantization on the native 3x canvas.

    The reference crossing uses the default pan distance. It cannot measure
    UIKit delivery, coalescing, delegate policy or recognizer state.
    """
    ordered = sorted(points)
    if len(ordered) < 3 or len({y for _, _, y in ordered}) != 1:
        return None
    if any(max(x, y) > 1000 for _, x, y in ordered):
        raise ValueError('Unexpected normalized contact point')
    # The lift duplicates the last position. Leave it out of step statistics.
    motion = ordered[:-1]
    start, x0, _ = motion[0]
    end, x1, _ = motion[-1]
    if x0 == x1 or ordered[-1][1] != x1:
        return None
    step = [b[0]-a[0] for a, b in zip(motion, motion[1:])]

    def hid_x(x):
        extent = 1116*16-1
        return ((x*extent+500)//1000)*32767//extent

    x = hid_x(x0)
    crossing = next((us-start for us, value, _ in motion
                     if abs(hid_x(value)-x)*1116 >= 10*3*32767), None)
    return dict(points=len(ordered), direction='left' if x1 < x0 else 'right',
                normalized=[x0, x1, motion[0][2]], duration_us=end-start,
                min_step_us=min(step), median_step_us=median(step), max_step_us=max(step),
                reference_canvas_px=1116, reference_scale=3, reference_10pt_us=crossing,
                mean_horizontal_px_s=round(abs(hid_x(x1)-x)*1116e6/32767/(end-start), 3))


def _after_reference(path, samples, latches, start, stop):
    """First observed Begin strictly after the reference move, on the same clock.

    Keep an unconfirmed first post visible. A later confirmation cannot
    stand in for it. Equal timestamps cannot order the HID and Begin edges.
    """
    if not path or path['reference_10pt_us'] is None:
        return None
    crossing = start + path['reference_10pt_us']
    previous = None
    for q, (swap, begin, end, cp) in samples.items():
        if not start <= q < stop:
            continue
        if not begin or (previous is not None and (swap-previous) & fps.U32 != 1):
            return None
        previous = swap
        if begin <= crossing:
            continue
        latch = latches.get(q)
        if latch is not None and latch < q:
            raise ValueError('DIRECT confirmation preceded enqueue')
        return dict(swap=swap, down_to_begin_us=begin-start, reference_to_begin_us=begin-crossing,
                    begin_to_end_us=end-begin, one_job_cp_us=cp, end_to_enqueue_us=q-end,
                    enqueue_to_latch_us=latch-q if latch is not None else None,
                    down_to_latch_us=latch-start if latch is not None else None,
                    reference_to_latch_us=latch-crossing if latch is not None else None)
    return None


def measure(data, ids):
    gestures = depth.measure(data, ids)['gestures']
    clocks = _clocks(data, 120)
    costs, damaged = _costs(data)
    points = {ident: set() for ident in ids}
    for match in fps.POINT.finditer(data):
        ident, _, x, y, us = map(int, match.groups())
        if ident in points:
            points[ident].add((us, x, y))
    latches = {int(row[7]): int(row[3]) for row in fps.LATCH.finditer(data)}
    samples = {}
    previous = None
    for match in BEGIN.finditer(data):
        row = tuple(map(int, match.groups()))
        _, swap, begin, end, q, *_ = row
        if q in samples:  # depth.measure already verified identical echoes.
            continue
        cp = _one_job(previous, row) if clocks['cp_qualified'] else None
        samples[q] = (swap, begin, end, cp)
        previous = row

    acks, touch, queue = [], [], []
    for sec, frac, label, payload in TIMED.findall(data):
        us = int(sec)*1_000_000 + int(frac)
        if label == b'GPU resident vote n=' and ACK.fullmatch(payload):
            acks.append(us)
        elif label == b'TOUCH polls ' and (row := TOUCH.fullmatch(payload)):
            touch.append((us, *map(int, row.groups())))
        elif label == b'QUEUE swaps=' and (row := QUEUE.fullmatch(payload)):
            queue.append((us, *map(int, row.groups())))

    for gesture in gestures:
        start, stop = gesture['down_us'], gesture['up_us']
        gesture['horizontal_path'] = _horizontal(points[gesture['id']])
        gesture['first_after_reference'] = _after_reference(
            gesture['horizontal_path'], samples, latches, start, stop)
        gesture['pre_down'] = _history(costs, start)
        # The vote log is sampled. Silence is not evidence of a failed vote.
        gesture['first_high_ack_log_us'] = min((u-start for u in acks if start <= u < stop), default=None)
        initial = []
        for q, (swap, begin, end, cp) in samples.items():
            if start <= q < stop:
                initial.append(dict(swap=swap, down_to_begin_us=begin-start if begin else None,
                                    begin_to_end_us=end-begin if begin else None, one_job_cp_us=cp,
                                    down_to_latch_us=latches[q]-start if q in latches else None))
                if len(initial) == 4:
                    break
        gesture['initial_swaps'] = initial
    span = gestures[0]['down_us'], gestures[-1]['up_us']
    return dict(gestures=gestures, malformed_cost_records=damaged, cp_qualified=clocks['cp_qualified'],
                enabled_notifications=sorted({int(i) for i, mode in NOTIFY.findall(data) if mode == b'on'}),
                selector_72_bad_argument=BAD_ARGUMENT in data,
                rejected_notification_types=sorted(set(map(int, REJECTED.findall(data)))),
                physical_touch=dict(fields=['us', 'contacts', 'downs'], **_bracket(touch, *span)),
                queue=dict(fields=['us', 'swaps', 'retired', 'full', 'timeouts', 'missed'],
                           **_bracket(queue, *span)))


def from_run(run):
    raw = closed_raw(run / 'handset-cdc' / 'cdc.raw')
    saved = json.loads((run / 'logs/gpu-window.json').read_bytes())
    saved = saved.get('candidate', saved)
    digest = sha256(raw).hexdigest()
    if saved['sha256'] != digest or saved['hz'] != 120 or raw.count(BOOT_LEASE) != 1:
        raise ValueError('Expected matching 24A446 GPU capture')
    data = fps.timeline_console(raw)
    if not _clocks(data, 120)['panel_verified']:
        raise ValueError('Missing paired 120 Hz panel evidence')
    return dict(sha256=digest, panel_hz=120, **measure(data, saved['ids']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--cache', type=Path, help='Optional local 24A446 owner-symbols/cache directory')
    args = parser.parse_args()
    try:
        report = from_run(args.run)
        if args.cache:
            report['notification_abi'] = notification_abi(args.cache)
        print(json.dumps(report, indent=2))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, struct.error) as exc:
        parser.error(str(exc))
