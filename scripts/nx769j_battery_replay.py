#!/usr/bin/env python3
"""Replay saved Resident battery publications and cross-check the PMK clock."""
import argparse
from bisect import bisect_right
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

if __package__:
    from . import nx769j_battery_residuals as residuals
    from . import nx769j_clock as clock
    from . import nx769j_qbg_audit as qbg
else:
    import nx769j_battery_residuals as residuals
    import nx769j_clock as clock
    import nx769j_qbg_audit as qbg


ROOT = Path(__file__).resolve().parents[1]
EXTRA = re.compile(rb'(?m)^\[ *(\d+)\.(\d{6})\]: NX769J SCPQ (input|usbin) n=(\d+) ([ -~]{1,160})\r?$')
BOOT = re.compile(rb'(?m)^\[ *\d+\.\d{6}\]: NX769J CLOCK apid=(\d+) status=0 raw=(\d+) '
                  rb'efi=\d+ zone=-?\d+ source=pmic-offset utc=(\d+)\r?$')
require = qbg.require
SOURCES = ('package/battery/Nx769jBatteryPolicy.h', 'package/drivers/Nx769jLocalPower.h',
           'package/drivers/Nx769jVoltageHold.h', 'package/drivers/Nx769jResidentBattery.cpp',
           'package/keys/Nx769jKeys.cpp', 'package/keys/Nx769jClock.inc',
           'package/keys/Nx769jRtc.h', 'firmware/xnup/Nx769jClock.h')


def binding(manifest, record, install, length):
    """The restart capture may live outside the original installation directory."""
    inputs = manifest['inputs']
    require(inputs['target'] == 'ios-27.0.1-24A446' and inputs['local_power_estimate'] is True,
            'expected Resident 24A446 with the local voltage estimate')
    require(record['reason'] == 'complete' and record['continuous'] is True and record['bytes'] == length
            and record['binding'] == install['binding'] and re.fullmatch('[0-9a-f]{64}', record['binding'])
            and install['verified'] is True, 'wrong installation or incomplete capture')
    images = {'boot_a': manifest['output_sha256'], 'vendor_boot_a': manifest['vendor_boot_a']['output_sha256']}
    for name, digest in images.items():
        require(re.fullmatch('[0-9a-f]{64}', digest) and install['readback'][name] == digest
                and install['candidate'][name] == digest, f'mismatched {name} image')
    return inputs['clock_reference']


def check_sources(path):
    entries = [row.split(maxsplit=1) for row in path.read_text().splitlines()]
    for name in SOURCES:
        require([digest for digest, source in entries if source == name] ==
                [hashlib.sha256((ROOT/name).read_bytes()).hexdigest()], f'changed or missing {name}')


def observations(data):
    """Accept only complete numbered polls from one boot, including the USB checks."""
    audited = qbg.audit_cdc(data)
    groups = defaultdict(dict)
    for pattern in (qbg.TIMED, EXTRA):
        for hit in pattern.finditer(data):
            sec, us, tag, index, body = hit.groups()
            fields = dict(token.split('=', 1) for token in body.decode().split())
            if tag == b'LOCALVBAT' and fields['sid'] == '1':
                continue
            group = groups[int(index)]
            name = tag.decode()
            require(name not in group and len(fields) == len(body.split()), 'duplicate sample or field')
            group[name] = (int(sec)*1000000+int(us), fields)
    require(len(groups) == audited['samples'], 'orphaned SCPQ detail')
    rows = []
    previous = 0
    for n, group in groups.items():
        require({'input', 'usbin'} <= group.keys(), f'missing SCPQ detail at {n}')
        sampled, v = group['LOCALVBAT']
        observed, p = group['SCPQ']
        checked, i = group['input']
        delivered, u = group['usbin']
        require(previous < sampled <= observed <= checked <= delivered <= group['QBG'][0]
                and delivered-sampled < 1000000, f'split or reversed poll at {n}')
        previous = group['QBG'][0]
        usb, dc, path, state = (int(s, 16) for s in p['raw'].split(','))
        rt, batif = int(u['rt']), int(i['batif_rt'])
        require(0 <= rt <= 255 and 0 <= batif <= 255 and p['cmd_en'] in ('0', '1')
                and p['plug'] in ('0', '1') and int(i['missing']) == (batif >> 1 & 1)
                and int(p['us']) == (path >> 3 & 1) and
                all(int(u[k]) == (rt >> bit & 1) for bit, k in enumerate(('plug', 'collapse', 'uv', 'ov'))),
                f'inconsistent power status at {n}')
        rows.append((sampled, delivered, int(v['mv']), state, path, dc, usb,
                     int(p['plug']) << 5, int(p['cmd_en']), batif, rt))
    return audited, groups, rows


def clock_check(data, groups, rtc, anchor):
    """Bind each host-side observation to the exact RTC and WALL lines on the handset."""
    result = clock.continuity(rtc, anchor)
    boot = BOOT.findall(data)
    require(len(boot) == 1, 'expected one calibrated PMK boot')
    apid, raw, utc = map(int, boot[0])
    require(apid == 51 and anchor['raw'] <= raw <= rtc[0]['raw'] and
            utc == anchor['utc'] + raw - anchor['raw'], 'boot clock differs from anchor')
    require([n for n, group in groups.items() if 'RTC' in group] == [r['index'] for r in rtc],
            'RTC sample numbers differ')
    errors, elapsed = [], []
    for r in rtc:
        n = r['index']
        group = groups[n]
        stamp, hw = group['RTC']
        wall_stamp, wall = group['WALL']
        require(int(hw['apid']) == apid and all(int(hw[key]) == r[key] for key in ('apid','raw','ticks','hz')),
                f'RTC sample differs from capture at {n}')
        require(stamp <= wall_stamp <= group['LOCALVBAT'][0] and
                abs(stamp*r['hz']-r['ticks']*1000000) < 10000*r['hz'], f'RTC outside poll at {n}')
        wall_ns = int(wall['seconds'])*10**9 + int(wall['usec'])*1000
        errors.append(r['utc_ns'] - wall_ns)
        elapsed.append(wall_ns)
    drift = (elapsed[-1]-elapsed[0]) - (rtc[-1]['ticks']-rtc[0]['ticks'])*10**9/rtc[0]['hz']
    result.update(boot_utc=utc, host_minus_xnu_ms=[round(x/10**6, 3) for x in errors],
                  xnu_elapsed_minus_timer_us=round(drift/1000, 3),
                  host_utc_step_ms=round(((rtc[-1]['utc_ns']-rtc[0]['utc_ns']) -
                                          (rtc[-1]['monotonic_ns']-rtc[0]['monotonic_ns']))/10**6, 3))
    return result


MODEL = r'''
#include <iostream>
#include "package/drivers/Nx769jLocalPower.h"
int main() {
    nx_local_power::Window samples{};
    unsigned ticks=0, n=0, mv, state, path, dc, usb, maxVotes=0;
    uint64_t sampled, delivered;
    nx769j_scpq::Snapshot p{};
    while (std::cin >> sampled >> delivered >> mv >> state >> path >> dc >> usb
                    >> p.plug >> p.command >> p.batifRt >> p.usbinRt) {
        p.state=state; p.path=path; p.dc=dc; p.usb=usb;
        const auto result=samples.receive(mv,&p,sampled*1000,delivered*1000);
        ++n;
        if (samples.hold.votes>maxVotes) maxVotes=samples.hold.votes;
        if (result == nx_local_power::Hold && (++ticks < 12 || samples.count < 3)) continue;
        ticks=0;
        if (!samples.live) return 2;
        const auto &v=samples.last;
        std::cout << n << ' ' << v.cellMv << ' ' << v.percent << ' ' << v.external << ' '
                  << v.capable << ' ' << v.phase << ' ' << v.charging << ' '
                  << nx_local_power::estimate(v.cellMv) << ' ' << samples.hold.votes << '\n';
    }
    std::cout << maxVotes << '\n';
    return std::cin.eof() ? 0 : 1;
}
'''


def model(rows):
    """Run the checked-out Window and VoltageHold. Use log times as timestamp proxies."""
    compiler = os.environ.get('CXX') or shutil.which('c++')
    require(compiler, 'native C++17 compiler required')
    publish = (ROOT/'package/drivers/Nx769jResidentBattery.cpp').read_text()
    require('if (result == nx_local_power::Hold && (++ticks < 12 || samples.count < 3)) return;'
            in publish, 'review changed Resident refresh policy')
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'replay'
        subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', ROOT,
                        '-x', 'c++', '-', '-o', exe], input=MODEL, text=True, check=True, timeout=30)
        result = subprocess.run([exe], input=''.join(' '.join(map(str, row))+'\n' for row in rows),
                                text=True, capture_output=True, timeout=20)
    require(not result.returncode, 'invalid input or source withdrawal during replay')
    *entries, peak = result.stdout.splitlines()
    return [tuple(map(int, line.split())) for line in entries], int(peak)


def compare(data, rows, predicted):
    actual = [tuple(map(int, m.groups())) for m in residuals.PUBLICATION.finditer(data)]
    require(actual and len(re.findall(rb'(?m)^\[ *\d+\.\d{6}\]: NX769J LOCALPS cell_mv=', data)) == len(actual),
            'missing or malformed timed publication')
    times = [row[0] for row in rows]
    pending = {row[0]: row for row in predicted}
    publications = []
    for observed in actual:
        stamp = observed[0]*1000000 + observed[1]
        n = bisect_right(times, stamp)
        require(n in pending and rows[n-1][1] <= stamp and
                (not publications or n > publications[-1]['index']), f'unexpected publication in poll {n}')
        expected = pending.pop(n)
        n, mv, pct, usb, capable, phase, charging, curve, votes = expected
        require(observed[2:] == expected[1:7], f'publication mismatch at poll {n}')
        publications.append(dict(index=n, median_mv=mv, published_estimate_pct=pct, curve_pct=curve,
                                 hold_votes=votes, usb=usb, capable=capable, phase=qbg.PHASES[phase],
                                 charging=charging))
    return publications, sorted(pending)


def replay(data, rtc, anchor):
    audited, groups, rows = observations(data)
    timing = clock_check(data, groups, rtc, anchor)
    predicted, peak = model(rows)
    publications, gaps = compare(data, rows, predicted)
    return dict(capture_sha256=audited['sha256'], polls=len(rows), sid7_mv=audited['sid7_mv'],
                phases=audited['charger_phase'], recheck=[n for n,r in enumerate(rows,1) if r[3]&0x1000],
                ibat_raw=audited['ibat_raw'], ibat2_raw=audited['ibat2_raw'], pon_mv=audited['pon_mv'],
                mode=audited['mode'], publications=publications, max_hold_votes=peak, clock=timing,
                missing_timed_publications=gaps,
                excluded_timestamp_fragments=data.count(b']: NX769J LOCALPS cell_mv=')-len(publications),
                live_soc_pct=None, soc_error_pp=None, net_current_ua=None, hardware_counter_uah=None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='one complete handset-cdc directory')
    parser.add_argument('--manifest', type=Path, required=True, help='candidate manifest for that boot')
    args = parser.parse_args()
    try:
        raw = (args.capture/'cdc.raw').read_bytes()
        series = (args.capture/'rtc.jsonl').read_bytes()
        rows = [json.loads(line) for line in series.splitlines()]
        manifest = args.manifest.read_bytes()
        run = args.manifest.parent.parent
        metadata = json.loads(manifest)
        record = json.loads((args.capture/'record.json').read_bytes())
        install = json.loads((run/'handset/install-record.json').read_bytes())
        anchor = binding(metadata, record, install, len(raw))
        check_sources(run/'logs/source.sha')
        report = replay(raw, rows, anchor)
        report.update(binding=record['binding'], kernel_sha256=metadata['inputs']['kernel']['sha256'])
        report.update(rtc_sha256=hashlib.sha256(series).hexdigest(),
                      manifest_sha256=hashlib.sha256(manifest).hexdigest())
        print(json.dumps(report, indent=2))
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
