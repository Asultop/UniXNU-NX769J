#!/usr/bin/env python3
"""Correlate a closed NX769J 24A446 CDC capture with optional R291b evidence.

The sibling record.json must postdate the raw file and agree on the byte
count. Observer echoes do not increment timestamped process counters.
All times are boot microseconds. No live device or mounted database access.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

if __package__:
    from .nx769j_biomed_footprint import class_record
    from .nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport
else:
    from nx769j_biomed_footprint import class_record
    from nx769j_startup_timing import BOOT_LEASE, CLOCK, console, transport


SLOTS = ('root_file', 'MobileCal', 'Weather', 'Preferences', 'CalendarWidgetExtension',
         'WeatherWidget', 'root_volume', 'substituted_volume_root')
NAMES = (b'chronod', b'CalendarWidgetExtension', b'WeatherWidget', b'MobileCal', b'Weather', b'backboardd',
         b'CalendarIntentsExtension', b'WidgetRenderer_Home', b'WidgetRenderer_Default',
         b'lsd', b'containermanagerd', b'containermanagerd_system', b'installd', b'SpringBoard')
PROC = rb'(' + b'|'.join(NAMES) + rb')'
FSID = re.compile(rb'NX769J LSFS mode=([12]) slot=([0-7]) real=([01]) '
                  rb'raw=([a-fA-F0-9]{1,8}) out=([a-fA-F0-9]{1,8}) full=([012])$')
MOVE = re.compile(rb'NX769J WIDGET LS ready=([01]) apps=(-?\d{1,10}) moved=(\d{1,10}) status=(-?\d{1,10})$')
ROLLBACK = re.compile(rb'NX769J WIDGET LS rollback error=(-?\d{1,10}) cause=(-?\d{1,10})$')
ROOT = re.compile(rb'NX769J HFSX request dev=/dev/nxvar id=(\d{1,10}) root=(\d{1,10}) ro=1$')
APPS = re.compile(rb'NX769J APPNS native=(\d{1,5}) verified=(\d{1,5}) status=(-?\d{1,10})$')
DATA = re.compile(rb'NX769J HFSX Data path=/private/var stage=(\d{1,3}) status=(-?\d{1,10})$')
SHADOW = re.compile(rb'NX769J HFSX shadow dirty=(\d+) written=(\d+) allocated=(\d+) '
                    rb'physical_writes=disabled remaining=(\d+) budget_blocks=(\d+)$')
PERSONAL = b'NX769J PREG id=1000 type=5 uid=501'
ACTIVATION = re.compile(rb'NX769J SpringBoard activation pid=(\d{1,10})$')
OPEN = re.compile(rb'NX769J IOKIT SpringBoard open svc=(IOCoreSurfaceRoot|AGXAccelerator) '
                  rb'cls=\1 type=\d{1,10} res=0x([a-fA-F0-9]{1,8})$')
PRESENT = re.compile(rb'NX769J PRESENT offers=(\d+) completions=(\d+) copies=(\d+) panel_hz=(\d+)$')
PHASE = re.compile(rb'NX769J GOP phase=(logo|other) copy=(\d+) us=(\d+)(?: last_logo_us=\d+)?$')
FRAMEBUFFER = re.compile(rb'SWEET FB: backboardd sel (\d{1,6}) [^\r\n]{1,100} -> 0x([a-fA-F0-9]{1,8})$')
MCM = re.compile(rb'NX769J MCM rx=([012]) n=\d{1,10} cmd=(-?\d{1,10}) cls=(-?\d{1,10}) '
                 rb'set=([01]) err=([01]) status=(-?\d{1,10}) type=(-?\d{1,10}) code=(-?\d{1,10}) '
                 rb'session=-?\d{1,10} explicit=-?\d{1,10} primary=[01]$')
VAR = re.compile(rb'NX769J VAR proc=(lsd|mcm|system) pid=(\d{1,10}) sc=(\d{1,10}) '
                 rb'op=([a-fA-F0-9]{1,8}) errno=(\d{1,10})$')
EXIT = re.compile(rb'NX769J exit pid=(\d{1,10}) name=' + PROC +
                  rb' status=0x([a-fA-F0-9]{1,8}) reason=(\d{1,10})/0x([a-fA-F0-9]{1,16})$')
CORPSE = re.compile(rb'(?<![\w.])' + PROC + rb'\[(\d{1,10})\] Corpse allowed \d+ of \d+')
SURFACE = re.compile(rb'SWEET SURF: ' + PROC + rb' (create|sel|trap|lookup|map|lock|unlock)\b')
EXEC = re.compile(rb'NX769J (?:storage )?exec pid=(\d{1,10}) name=' + PROC + rb'(?= |$)')
GPU = re.compile(rb'NX769J GPU jobs (CalendarWidget|WeatherWidget|WidgetRenderer_Default|WidgetRenderer_Home|Weather) '
                 rb'submit (\d{1,10}) last \d+/\d+ retire (\d{1,10}) last \d+/\d+ '
                 rb'drop (\d{1,10}) last \d+/\d+$')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def closed_raw(path, summary=None):
    """Check the final receipt before opening cdc.raw."""
    receipt = path.with_name('record.json')
    require(path.name == 'cdc.raw' and receipt.is_file() and not receipt.is_symlink() and
            receipt.stat().st_size <= 1 << 20, 'Missing final CDC receipt')
    evidence = receipt.read_bytes()
    report = json.loads(evidence)
    require(isinstance(report, dict) and isinstance(report.get('reason'), str) and
            report['reason'].strip().lower() not in ('', 'running', 'pending', 'recording', 'open') and
            isinstance(report.get('returned'), str) and report['returned'] and
            path.is_file() and not path.is_symlink(),
            'Expected a closed handset capture')
    before = path.stat()
    count = report.get('bytes')
    require(type(count) is int and 0 < count == before.st_size <= 512 << 20 and
            (report.get('rx') or {}).get('bytes_read', count) == count and
            before.st_mtime_ns <= receipt.stat().st_mtime_ns, 'Stale or inconsistent CDC receipt')
    raw = path.read_bytes()
    after = path.stat()
    require(after.st_mtime_ns == before.st_mtime_ns and after.st_size == count == len(raw)
            and receipt.read_bytes() == evidence, 'Capture changed during read')
    if summary is not None:
        known = ('complete', 'boot fault', 'telemetry timeout', 'thermal stop')
        summary.update(stop=report['reason'] if report['reason'] in known else 'other',
                       final_receipt=True, byte_count_matched=True)
    return raw


def put_once(group, key, value, stamp):
    """Use the prefixed timestamp when a raw and timestamped marker agree."""
    old = group.get(key)
    if old is not None:
        require(old['data'] == value, 'Conflicting one-shot widget evidence')
        if old['us'] is not None or stamp is None:
            return
    group[key] = dict(us=stamp, data=value)


def device(value):
    return f'0x{value:08x}'


def analyze(raw):
    diag = transport(raw)
    require(diag['leases'] == 1, 'Expected one CDC boot lease')
    once, ids, seen, jobs, classes = {}, {}, {}, {}, {}
    syscalls, requests, windows, stages, var_windows, fb_errors = {}, {}, {}, {}, {}, {}
    slots, malformed = Counter(), Counter()
    errors, exits, corpses, renames = [], {}, {}, []
    last_time = None

    def observe(name, kind, us):
        row = seen.setdefault(name.decode(), dict(first_us=us, last_us=us, events=Counter()))
        row['last_us'] = us
        row['events'][kind] += 1

    def sample(group, key, us):
        record = group.setdefault(key, dict(first_us=us, last_us=us, count=0))
        record['last_us'] = us
        record['count'] += 1

    for line in console(raw[raw.index(BOOT_LEASE) + len(BOOT_LEASE):], diag):
        clock = CLOCK.match(line)
        us = int(clock[1]) * 1000000 + int(clock[2]) if clock else None
        if us is not None:
            last_time = us
        body = line[clock.end():] if clock else line
        if b'panic(cpu' in body:
            diag['panic'] = True
        if match := FSID.fullmatch(body):
            mode, slot, real = map(int, match.groups()[:3])
            full = int(match[6])
            row = dict(mode=mode, slot=slot, name=SLOTS[slot], realdev=bool(real),
                       raw=device(int(match[4], 16)), returned=device(int(match[5], 16)),
                       path=('not_requested', 'matches', 'mismatch')[full])
            put_once(ids, (slot, real, bool(full)), row, us)
        elif match := MOVE.fullmatch(body):
            ready, apps, moved, status = map(int, match.groups())
            put_once(once, 'widget_ls', dict(ready=ready, apps=apps, moved=moved, status=status,
                     pair_isolated=(ready, apps, moved, status) == (1, 0, 2, 0)), us)
        elif match := ROLLBACK.fullmatch(body):
            put_once(once, 'rollback', dict(error=int(match[1]), cause=int(match[2])), us)
        elif match := ROOT.fullmatch(body):
            put_once(once, 'mount', dict(data=device(int(match[1])), root=device(int(match[2]))), us)
        elif match := APPS.fullmatch(body):
            put_once(once, 'namespace', dict(native=int(match[1]), staged=int(match[2]), status=int(match[3])), us)
        elif match := DATA.fullmatch(body):
            put_once(once, 'data_mount', dict(stage=int(match[1]), status=int(match[2])), us)
        elif body.startswith(b'NX769J HFSX shadow base=read-only volatile=1 '):
            put_once(once, 'shadow', True, us)
        elif body.startswith((b'NX769J WIDGET LS ', b'NX769J LSFS ')):
            malformed['widget_marker'] += 1
        elif match := GPU.fullmatch(body):
            # A GPU owner counter is cumulative and can be present at zero.
            name = match[1].decode()
            counts = dict(submit=int(match[2]), retire=int(match[3]), drop=int(match[4]))
            if us is not None or name not in jobs or jobs[name]['counts'] != counts:
                jobs[name] = dict(us=us, counts=counts)
        elif match := EXIT.fullmatch(body):
            row = dict(pid=int(match[1]), name=match[2].decode(), status=hex(int(match[3], 16)),
                       namespace=int(match[4]), reason=hex(int(match[5], 16)))
            put_once(exits, (row['name'], row['pid']), row, us)
        elif match := CORPSE.search(body):
            row = dict(pid=int(match[2]), name=match[1].decode())
            put_once(corpses, (row['name'], row['pid']), row, us)
        elif us is not None:
            if match := VAR.fullmatch(body):
                name, pid, sc, op, err = match.groups()
                observe({b'mcm': b'containermanagerd', b'system': b'containermanagerd_system',
                         b'lsd': b'lsd'}[name], 'var', us)
                kind = ('update' if not int(err) else
                        'enoent_or_eexist' if int(err) in (2, 17) else 'other_error')
                sample(var_windows.setdefault(name.decode(), {}), kind, us)
                if int(err):
                    sample(syscalls, (name.decode(), int(pid), int(sc), int(op, 16), int(err)), us)
                elif name == b'lsd' and sc in (b'128', b'488'):
                    renames.append(dict(us=us, pid=int(pid), syscall=int(sc), flags=hex(int(op, 16))))
            elif match := MCM.fullmatch(body):
                rx, cmd, cls, reply, err, status, reason, code = map(int, match.groups())
                channel = ('lsd_reply', 'mcm_request', 'system_request')[rx]
                slots[channel] += 1
                sample(windows, channel, us)
                if rx and cls == 4:
                    sample(requests, f'rx{rx}_class4_cmd{cmd}', us)
                if rx == 0 and (err or any(v not in (-1, 0) for v in (status, reason, code))):
                    errors.append(dict(us=us, has_error_key=bool(err), container_set=bool(reply),
                                       status=status, type=reason, code=code))
            elif body.startswith(b'NX769J LSDCLASS '):
                row = class_record(body)
                if row:
                    put_once(classes, row['n'], row, us)
                else:
                    malformed['lsd_class'] += 1
            elif match := SURFACE.match(body):
                observe(match[1], 'surface_' + match[2].decode(), us)
            elif match := EXEC.match(body):
                observe(match[2], 'exec', us)
            elif match := ACTIVATION.fullmatch(body):
                stages.setdefault('springboard_activation', dict(us=us, pid=int(match[1])))
            elif body == PERSONAL:
                stages.setdefault('personal_1000', dict(us=us))
            elif match := FRAMEBUFFER.fullmatch(body):
                code = int(match[2], 16)
                observe(b'backboardd', 'fb_error' if code else 'fb_ok', us)
                if code:
                    sample(fb_errors, f'sel{int(match[1])}_{hex(code)}', us)
            elif match := OPEN.fullmatch(body):
                key = 'springboard_open_' + match[1].decode()
                stages.setdefault(key, dict(us=us, result=hex(int(match[2], 16))))
            elif match := PRESENT.fullmatch(body):
                stages['last_present'] = dict(us=us, offers=int(match[1]), completions=int(match[2]),
                                              copies=int(match[3]), panel_hz=int(match[4]))
            elif match := PHASE.fullmatch(body):
                stages.setdefault('first_gop_' + match[1].decode(),
                                  dict(us=us, copy=int(match[2]), sample_us=int(match[3])))
            elif match := SHADOW.fullmatch(body):
                stages['last_shadow'] = dict(us=us, dirty=int(match[1]), written=int(match[2]),
                                             allocated=int(match[3]), physical_writes='disabled',
                                             remaining=int(match[4]), budget_blocks=int(match[5]))
            elif b'NX769J MCM rx=' in body or b'NX769J VAR proc=lsd ' in body:
                malformed['incomplete_or_interleaved_service_row'] += 1

    require(len({entry['data']['mode'] for entry in ids.values()}) <= 1, 'Mixed LSFS modes')
    normal, unexpected, checked_paths = {}, [], {}
    for entry in ids.values():
        row = entry['data']
        slot = row['slot']
        if not row['realdev']:
            normal.setdefault(slot, set()).add(row['returned'])
            if row['path'] != 'not_requested':
                checked_paths[row['name']] = row['path'] == 'matches'
        if (row['realdev'] or row['mode'] == 2 or 1 <= slot <= 5) and row['raw'] != row['returned']:
            unexpected.append(row['name'])
    comparable = {SLOTS[slot]: normal[0] == normal[slot] for slot in (1, 2, 3, 4, 5)
                  if slot in normal and 0 in normal and len(normal[slot]) == len(normal[0]) == 1}
    var = [dict(source=p, pid=pid, syscall=sc, op=hex(op), errno=err, **times)
           for (p, pid, sc, op, err), times in sorted(syscalls.items())]
    original = once.get('mount', {}).get('data', {}).get('root')
    projected = None
    if original and (int(original, 16) & 0xffffff) == 1 and len(normal.get(0, ())) == 1:
        expected = device(int(original, 16) - 1)
        projected = normal[0] == {expected} and all(
            event['data']['raw'] == original for event in ids.values() if event['data']['slot'] == 0)
    for window in windows.values():
        window['quota_reached'] = window['count'] >= 40
    for source in var_windows.values():
        for window in source.values():
            window['quota_reached'] = window['count'] >= 72
    return dict(capture_sha256=sha256(raw).hexdigest(), capture_bytes=len(raw), transport=diag,
                last_timestamp_us=last_time, stages=stages,
                checkpoints=once, lsfs=list(ids.values()), root_file_matches=comparable,
                root_projection_observed=projected, fullpath_matches=checked_paths,
                unexpected_changes=unexpected, backboard_fb_errors=fb_errors,
                inconsistent_slots=[SLOTS[k] for k, values in normal.items() if len(values) > 1],
                malformed=malformed, processes=seen,
                gpu_last=jobs, mcm=dict(sampled=slots, windows=windows, class4=requests, reply_errors=errors),
                syscall_errors=var, syscall_windows=var_windows, lsd_class=list(classes.values()),
                lsd_class_quota_reached=len(classes) >= 8, lsd_successful_renames=renames,
                exits=[dict(us=x['us'], **x['data']) for x in exits.values()],
                corpses=[dict(us=x['us'], **x['data']) for x in corpses.values()],
                live_parent_verified=False, timeline_reload_verified=False)


def historical(folder):
    from nx769j_display_calendar_parent import audit
    data = audit(folder)
    stores = []
    for row in data['stores'][:2]:
        apps = [rec for rec in row['records'] if rec.get('type') == 2]
        widgets = [rec for rec in row['records'] if rec['identifier'] in (
            'com.apple.mobilecal.CalendarWidgetExtension', 'com.apple.weather.widget')]
        require(len(apps) == len(widgets) == 2, 'Incomplete saved widgets')
        stores.append(dict(file_id=row['file_id'], sha256=row['sha256'],
                           saved_app_devices=sorted({device(int(rec['device'], 16)) for rec in apps}),
                           saved_parents={rec['identifier']: rec['parent'] for rec in widgets}))
    return dict(source=data['source'], journal_replayed=False, live=False, stores=stores)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='Closed handset-cdc/cdc.raw with final record.json')
    parser.add_argument('--rollback', type=Path, help='Optional R295 backup of R291b for historical comparison')
    args = parser.parse_args()
    try:
        receipt = {}
        result = analyze(closed_raw(args.capture, receipt))
        result['receipt'] = receipt
        if args.rollback:
            result['historical'] = historical(args.rollback)
        print(json.dumps(result, indent=2))
    except (OSError, TypeError, KeyError, ValueError, AttributeError) as error:
        parser.error(str(error))
