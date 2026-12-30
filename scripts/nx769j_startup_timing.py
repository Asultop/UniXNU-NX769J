#!/usr/bin/env python3
"""Replay one 24A446 boot per raw capture. Emit only numeric evidence and fixed labels.

All event clocks are device microseconds. An untimed marker has adjacent
console timestamps as bounds, never an interpolated time. ROOTIO and CS4K
are cumulative snapshots. CSPAR rows describe individual preparations.
CSPIPE reports the directly measured intersection of read and hash work.
SHA2 counts accelerated digests, including both uses of 4 KiB pages.
No startup counter establishes panel delivery.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

if __package__:
    from .nx769j_cdc_boot import BOOT_LEASE, ObserverText
else:
    from nx769j_cdc_boot import BOOT_LEASE, ObserverText


CLOCK = re.compile(rb'^\[ *(\d{1,10})\.(\d{6})\]: *')
MAPPED = re.compile(rb'dyld\[1\]: dyld cache mapped system-wide(?:: [^\r\n]*)?')
CHECK = re.compile(rb'shared_region: [^ \r\n]+ \[1\(launchd\)\] check_np\(')
DROP = re.compile(rb'\r\nNX769J EARLY dropped=0x([0-9a-f]{16})\r\n')
CORPSE = re.compile(rb'([A-Za-z0-9_.-]{1,80})\[(\d{1,10})\] Corpse allowed \d+ of \d+')
SERVICES = {b'linkd', b'lsd', b'searchd', b'spotlightknowledged.updater', b'SpringBoard',
            b'backboardd', b'securityd', b'ClockPosterExtension', b'usermanagerd', b'launchd',
            b'analyticsd', b'biomed', b'powerd', b'MauiAUSP', b'MacinTalkAUSP',
            b'KonaSynthesizer', b'SiriAUSP'}
FIELDS = {
    'ROOTIO': 'n blocks read_ms verify_ms total_ms failed',
    'ROOTVOL': 'n blocks0 blocks1 failed0 failed1',
    'CS4K': 'n bytes read_ms hash_ms full_blocks page_checks ready_blobs',
    'CSPAR': 'bytes submitted canceled completed error',
    'CSPIPE': 'chunks ahead canceled read hash overlap wall error',
    'APPDIR': 'bundles info pages status',
    'PREG': 'id type uid',
}
PATTERNS = {name.encode(): re.compile(b' '.join(f.encode() + rb'=(-?\d{1,20})'
            for f in fields.split())) for name, fields in FIELDS.items()}
SHA2 = re.compile(rb'pages=(\d{1,20}) slots=(\d{1,20}) fallback=(\d{1,20}) '
                  rb'pass=([0-9a-fA-F]{1,4}) failed=([0-9a-fA-F]{1,4})')


def transport(raw):
    losses = [int(m[1], 16) for m in DROP.finditer(raw)]
    partial = 0
    for match in re.finditer(rb'NX769J EARLY[^\r\n]{0,256}', raw):
        suffix = match[0][len(b'NX769J EARLY'):]
        if (b' dropped='.startswith(suffix) or suffix.startswith(b' dro') or
                re.match(rb' dr?[a-f0-9]{4}', suffix)) and not (
                match.start() >= 2 and DROP.match(raw, match.start()-2)):
            partial += 1
    return dict(leases=raw.count(BOOT_LEASE), drop_reports=len(losses),
                overwritten_bytes_lower_bound=sum(losses), partial_drop_markers=partial,
                wd_reset=b'NX769J WD RESET' in raw, panic=b'NX769J EARLY panic' in raw,
                truncated_tail=not raw.endswith(b'\n'))


def console(raw, diag):
    observer = ObserverText()
    tail = b''
    for start in range(0, len(raw), 256*1024):
        lines = (tail + observer.console(raw[start:start+256*1024])).split(b'\n')
        tail = lines.pop()
        for line in lines:
            if not line.startswith((b'NX769J FB ', b'NX769J MINI ')):
                yield line.rstrip(b'\r')
    diag['early_failure'] = bool(observer.failure)
    # ObserverText may hold a complete CRLF awaiting the next CPU1 prefix.
    end = tail + observer.pending
    if end.endswith(b'\r\n'):
        yield end[:-2]
        end = b''
    diag['end_fragment_bytes'] = len(end)
    diag['truncated_tail'] = bool(end)
    if b'panic(cpu' in end:
        diag['panic'] = True


def bound(lines, index):
    stamp = lines[index][0]
    if stamp is not None:
        return dict(lower_us=stamp, upper_us=stamp, timed=True)
    lo = next((t for t, _ in reversed(lines[:index]) if t is not None), None)
    hi = next((t for t, _ in lines[index+1:] if t is not None), None)
    return dict(lower_us=lo, upper_us=hi, timed=False)


def pending_chunk(cs, scans, settled):
    # ROOTIO prints inside the read of the next chunk. Its predecessor can
    # still be awaiting the caller's join even if a worker has finished.
    # Never infer a pipeline from a byte difference alone.
    if cs['bytes'] - cs['full_blocks'] * 16384 != 1 << 20 or not settled:
        return False
    if (settled['bytes'] < cs['bytes'] or
            settled['bytes'] != settled['full_blocks'] * 16384):
        return False
    for scan in scans:
        if (not scan['error'] and scan['ahead'] and scan['chunks'] == scan['ahead'] + 1
                and scan['time_us'] < settled['time_us']
                and 0 <= (scan['time_us'] - cs['time_us']) * 96 <= scan['wall'] * 5):
            return True
    return False


def paired(samples, scans=(), settled=None):
    # The three independent printf records are joined only within one phase.
    groups = {}
    conflicting = set()
    for label, row in samples:
        group = groups.setdefault(row['n'], {})
        if label in group and group[label] != row:
            conflicting.add(row['n'])
        group[label] = row
    pairs = []
    for n, group in groups.items():
        if n in conflicting or not {'ROOTIO', 'CS4K'} <= group.keys():
            continue
        io, cs, vol = group['ROOTIO'], group['CS4K'], group.get('ROOTVOL')
        totals = None if not vol else (io['blocks'] == vol['blocks0'] + vol['blocks1'] and
                                       io['failed'] == vol['failed0'] + vol['failed1'])
        pairs.append(dict(n=n, rootio=io, cs4k=cs, rootvol=vol, volume_totals_match=totals,
                          cs_one_chunk_pending=pending_chunk(cs, scans, settled),
                          cs_bytes_match=cs['bytes'] == cs['full_blocks'] * 16384))
    pending = sum(p['cs_one_chunk_pending'] for p in pairs)
    return dict(pairs=len(pairs), unmatched_or_conflicting=len(groups)-len(pairs),
                conflicts=len(conflicting), latest=pairs[-1] if pairs else None,
                pending_samples=pending, settled_after_map=settled if pending else None,
                failed_samples=sum(bool(p['rootio']['failed']) or
                                   not (p['cs_bytes_match'] or p['cs_one_chunk_pending'])
                                   or p['volume_totals_match'] is False
                                   for p in pairs))


def preparations(rows):
    if not rows:
        return None
    # Round each request separately. A task count alone cannot prove overlap.
    keys = ('bytes', 'submitted', 'completed', 'canceled')
    totals = {k: sum(r[k] for r in rows) for k in keys}
    expected = [(r['bytes'] + (1 << 20) - 1) >> 20 for r in rows]
    return dict(totals, records=len(rows), expected_chunks=sum(expected),
                first_report_us=rows[0]['time_us'], last_report_us=rows[-1]['time_us'],
                chunk_mismatches=sum(r['submitted'] != n for r, n in zip(rows, expected)),
                unbalanced=sum(r['submitted'] != r['completed'] + r['canceled'] for r in rows),
                errors=sum(r['error'] != 0 for r in rows))


def pipeline_stats(rows):
    if not rows:
        return None
    # Mach ticks on this board use the 19.2 MHz counter. The two durations
    # include the intersection. Count each complete scan exactly once.
    ticks = {k: sum(r[k] for r in rows) for k in ('read', 'hash', 'overlap', 'wall')}
    counts = {k: sum(r[k] for r in rows) for k in ('chunks', 'ahead', 'canceled')}
    return dict(counts, records=len(rows), ticks=ticks,
                us={k: round(v * 5 / 96, 3) for k, v in ticks.items()},
                errors=sum(r['error'] != 0 for r in rows),
                inconsistent=sum(not (
                    r['wall'] and r['chunks'] == r['ahead'] + 1 and
                    r['canceled'] <= r['ahead'] and
                    r['overlap'] <= min(r['read'], r['hash']) and
                    r['read'] + r['hash'] - r['overlap'] <= r['wall'])
                    for r in rows if not r['error']))


def analyze(raw):
    diag = transport(raw)
    if diag['leases'] != 1:
        return dict(status='invalid_lease', transport=diag)
    # Keep the stages in wire order, even if a later line has an older clock.
    lines = []
    for line in console(raw[raw.index(BOOT_LEASE)+len(BOOT_LEASE):], diag):
        m = CLOCK.match(line)
        t = int(m[1])*1_000_000 + int(m[2]) if m else None
        body = line[m.end():] if m else line
        if b'panic(cpu' in body:
            diag['panic'] = True
        if t is not None or body.startswith((b'dyld[1]:', b'NX769J SpringBoard activation ')):
            lines.append((t, body))
    stages, evidence, issues = {}, {}, set()
    samples, parallel, corpses, notifications = [], [], Counter(), Counter()
    pipelines = []
    settled = None
    mapped = False
    previous = None
    for index, (t, body) in enumerate(lines):
        if MAPPED.fullmatch(body):
            if mapped:
                issues.add('multiple_pid1_maps')
            else:
                stages['dyld_pid1'] = bound(lines, index)
            mapped = True
        if m := re.fullmatch(rb'NX769J SpringBoard activation pid=(\d{1,10})', body):
            pid = int(m[1])
            if pid <= 1 or evidence.setdefault('springboard_pid', pid) != pid:
                issues.add('springboard_pid_conflict')
            if 'springboard' not in stages:
                stages['springboard'] = bound(lines, index)
        if t is None:
            continue
        stages.setdefault('first_console_us', t)
        stages['last_console_us'] = t
        if body == b'load_init_program: attempting to load /sbin/launchd':
            stages.setdefault('launchd_exec_us', t)
        elif CHECK.match(body):
            stages.setdefault('pid1_check_us', t)
        elif body.startswith(b'launchd[1] triggered unnest of range '):
            stages.setdefault('pid1_unnest_us', t)
        elif m := CORPSE.fullmatch(body):
            name = m[1].decode() if m[1] in SERVICES else 'other'
            corpses[(name, int(m[2]))] += 1
        elif m := re.fullmatch(rb'Failed to send exception EXC_CORPSE_NOTIFY\. error code: (\d+) for pid (\d+)', body):
            notifications[int(m[2])] += 1
        if not body.startswith(b'NX769J '):
            continue
        msg = body[7:]
        label, _, values = msg.partition(b' ')
        if label == b'SHA2':
            m = SHA2.fullmatch(values)
            if not m or any(int(x) >= 1 << 64 for x in m.groups()[:3]):
                issues.add('malformed_SHA2')
                continue
            row = dict(time_us=t, pages=int(m[1]), slots=int(m[2]), fallback=int(m[3]),
                       pass_mask=int(m[4], 16), failed_mask=int(m[5], 16))
            if row['failed_mask']:
                issues.add('sha2_provider_mismatch')
            previous_sha = evidence.get('sha2')
            if previous_sha and (any(row[k] < previous_sha[k] for k in ('pages', 'slots', 'fallback'))
                                 or previous_sha['pass_mask'] & ~row['pass_mask']):
                issues.add('sha2_counter_regression')
            evidence['sha2'] = row
            if not mapped:
                evidence['sha2_before_map'] = row
        elif label in PATTERNS:
            name = label.decode()
            m = PATTERNS[label].fullmatch(values)
            if not m:
                issues.add('malformed_' + name)
                continue
            row = dict(zip(FIELDS[name].split(), map(int, m.groups())))
            if any(v < 0 or v >= 1 << 64 for k, v in row.items() if k not in ('error', 'status')):
                issues.add('invalid_' + name)
                continue
            row['time_us'] = t
            if label == b'APPDIR':
                evidence['appdir'] = row
                if row['status'] or row['bundles'] != 52 or row['info'] != 1 or not row['pages']:
                    issues.add('appdir_failed')
            elif label == b'PREG':
                stages.setdefault('first_preg_us', t)
                if (row['id'], row['type'], row['uid']) == (1000, 5, 501):
                    stages.setdefault('personal_preg_us', t)
            elif label == b'CSPAR':
                if not mapped and previous != row:
                    parallel.append(row)
                previous = row
            elif label == b'CSPIPE':
                if not mapped and (not pipelines or pipelines[-1] != row):
                    pipelines.append(row)
            elif not mapped:
                samples.append((name, row))
            elif label == b'CS4K' and settled is None:
                settled = row
        elif m := re.fullmatch(rb'COLDAPP vget=(-?\d+) lookup=(-?\d+) same=(\d+)'
                               rb'(?: attr=(-?\d+) expected=0x([a-f0-9]{16}) actual=0x([a-f0-9]{16}))?', msg):
            valid = m.groups()[:3] == (b'0', b'0', b'1')
            complete = m[4] is not None
            exact = complete and valid and m[4] == b'0' and m[5] == m[6] == b'0fffffff000874fd'
            evidence['coldapp'] = dict(time_us=t, vget=int(m[1]), lookup=int(m[2]), same=int(m[3]),
                                       attr=int(m[4]) if complete else None, full_id_verified=exact)
            if not valid or (complete and not exact):
                issues.add('coldapp_failed')
        elif m := re.fullmatch(rb'LS (shadow|archive) ready=(\d+) apps=(\d+) status=(-?\d+)', msg):
            evidence['ls'] = dict(mode=m[1].decode(), time_us=t, ready=int(m[2]),
                                  apps=int(m[3]), status=int(m[4]))
            if m.groups()[1:] != (b'1', b'0', b'0'):
                issues.add('ls_failed')
        elif label == b'COLDAPP' or msg.startswith((b'LS shadow ', b'LS archive ')):
            issues.add('malformed_probe')
        elif msg == b'HFSX Data path=/private/var stage=4 status=0':
            stages.setdefault('data_us', t)
        elif msg == b'persona ready native=1 fallback=0':
            stages.setdefault('persona_ready_us', t)
        elif msg == b'HFSX preboot reuse status=0':
            stages.setdefault('preboot_reuse_us', t)
        elif m := re.match(rb'GOP (phase=logo|phase=other|sample=\d+) copy=(\d+) us=(\d+)(?: |$)', msg):
            if int(m[2]) == 1 and 0 < int(m[3]) <= t:
                stages.setdefault('first_gop_copy_us', int(m[3]))
        elif m := re.match(rb'PRESENT offers=(\d+) completions=(\d+)(?: |$)', msg):
            if 0 < int(m[2]) <= int(m[1]):
                stages.setdefault('positive_present_report_us', t)

    missing = [name for name in ('data_us', 'launchd_exec_us', 'pid1_check_us', 'dyld_pid1',
               'pid1_unnest_us', 'personal_preg_us', 'springboard', 'first_gop_copy_us',
               'positive_present_report_us') if name not in stages]
    for name in ('dyld_pid1', 'springboard'):
        if name in stages:
            lo, hi = stages[name]['lower_us'], stages[name]['upper_us']
            if lo is None or hi is None:
                missing.append(name + '_bounds')
            elif hi < lo:
                issues.add(name + '_clock_regression')
    delays = {}
    unique_map = mapped and 'multiple_pid1_maps' not in issues
    if unique_map and 'dyld_pid1_bounds' not in missing:
        window = stages['dyld_pid1']
        for point in ('data_us', 'pid1_check_us'):
            if point in stages and stages[point] > window['lower_us']:
                issues.add('pid1_stage_order')
            elif point in stages and window['lower_us'] <= window['upper_us']:
                delays[point[:-3] + '_to_dyld_us'] = [window[k]-stages[point] for k in ('lower_us', 'upper_us')]
    for start, stop in (('data', 'personal_preg'), ('data', 'first_gop_copy'), ('launchd_exec', 'pid1_unnest')):
        a, b = stages.get(start+'_us'), stages.get(stop+'_us')
        if a is not None and b is not None:
            if b >= a:
                delays[start+'_to_'+stop+'_us'] = b-a
            else:
                issues.add('clock_regression')
    io = paired(samples, pipelines, settled) if unique_map else None
    par = preparations(parallel) if unique_map else None
    pipe = pipeline_stats(pipelines) if unique_map else None
    if pipe and (pipe['errors'] or pipe['inconsistent'] or not par or
                 pipe['records'] > par['records'] or pipe['chunks'] > par['expected_chunks']):
        issues.add('cspipe_inconsistent')
    if not io or not io['pairs']:
        missing.append('paired_io')
    elif io['unmatched_or_conflicting'] or io['failed_samples']:
        issues.add('io_inconsistent')
    if par and any(par[k] for k in ('errors', 'unbalanced', 'chunk_mismatches', 'canceled')):
        issues.add('cspar_inconsistent')
    optional = [k for k in ('appdir', 'coldapp', 'ls') if k not in evidence]
    if not par:
        optional.append('cspar')
    if io and io['latest'] and not io['latest']['rootvol']:
        optional.append('rootvol')
    if diag['panic'] or diag['early_failure'] or diag['wd_reset']:
        issues.add('boot_fault')
    if diag['drop_reports'] or diag['partial_drop_markers']:
        issues.add('capture_gap')
    diag['clean_capture'] = not (diag['truncated_tail'] or 'capture_gap' in issues or 'boot_fault' in issues)
    status = 'fault' if 'boot_fault' in issues else 'incomplete' if missing or issues else 'observed'
    corpse_rows = [dict(service=name, pid=pid, allowed=n, notify_failures=notifications[pid])
                   for (name, pid), n in sorted(corpses.items())]
    return dict(status=status, transport=diag, stages=stages, durations=delays, probes=evidence,
                io_before_map=io, cspar_before_map=par, cspipe_before_map=pipe,
                missing=missing, optional_missing=optional,
                issues=sorted(issues), corpses=corpse_rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, nargs='+')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    reports = [analyze(path.read_bytes()) for path in args.capture]
    result = json.dumps(reports[0] if len(reports) == 1 else reports, indent=2)
    if args.output:
        if args.output.resolve() in {p.resolve() for p in args.capture}:
            parser.error('Output must differ from input')
        args.output.write_text(result + '\n', encoding='utf-8')
    else:
        print(result)


if __name__ == '__main__':
    main()
