#!/usr/bin/env python3
"""Replay user-space Metal evidence independently of boot-cycle success."""
import argparse
import json
from pathlib import Path
import re

from nx769j_cdc_boot import BOOT_LEASE, ObserverText

SCENARIOS = (
    'pass_fusion_plain_1k', 'fetch_blend_heavy', 'blur_chain_offscreen',
    'pass_fusion_matrix', 'optc_boundary_sentinel', 'optc_rt_sentinel',
    'fetch_blend_order',
)

GPU_JOB_OWNERS = (
    'backboardd', 'SpringBoard', 'Preferences', 'WidgetRenderer_Default',
    'WidgetRenderer_Home', 'Weather', 'WeatherWidget', 'CalendarWidget',
    'Poster', 'unknown', 'vktest', 'mtltest',
)


def analyze(text):
    def maximum(pattern):
        values = re.findall(pattern, text)
        return max(map(int, values)) if values else None

    result = {
        'pac_pids': sorted(set(map(int, re.findall(
            r'pac_exception_triage: process vktest\[(\d+)\]', text)))),
        'fatal_pids': sorted(set(map(int, re.findall(
            r'\[vktest:(\d+)\] FATAL exception', text)))),
        'signals': re.findall(r'NXNM signal [^\r\n]+', text),
        'jetsam_pids': sorted(set(map(int, re.findall(
            r'memorystatus: vktest \[(\d+)\] exceeded mem limit', text)))),
        'clients_opened': maximum(r'NX769J GPU clients opened (\d+)'),
        'submits': maximum(r'NX769J GPU jobs vktest submit (\d+)'),
        'retires': maximum(r'NX769J GPU jobs vktest submit \d+ last \S+ retire (\d+)'),
        'drops': maximum(r'NX769J GPU jobs vktest submit \d+ last \S+ retire \d+ last \S+ drop (\d+)'),
        'ibs': maximum(r'NX769J GPU submits calls \d+ IBs (\d+)'),
        'system_discovery': 'NXNM stage=system-discovery result=PASS' in text,
        'clear_pass': bool(re.search(r'NXNM result=PASS pixels=256 wrong=0(?:\r?\n|$)', text)),
        'clear_fail': 'NXNM result=FAIL' in text,
        'compute_pass': bool(re.search(
            r'NXNM compute=PASS words=4096 wrong=0 guards=0(?:\r?\n|$)', text)),
        'compute_fail': 'NXNM compute=FAIL' in text,
        'benchmark_pass': bool(re.search(r'overall:\s*PASS(?:\r?\n|$)', text)),
        'benchmark_fail': bool(re.search(r'overall:\s*FAIL(?:\r?\n|$)', text)),
        # The CDC console can append the heading to an unrelated kernel line.
        'benchmark_report': bool(re.search(r'nm-gpubench\r?\n\s*device\s+:', text)),
        'plugin_map_denied': 'file system sandbox blocked mmap()' in text,
        'probe_errors': re.findall(r'nm-gpubench: [^\r\n]+', text),
    }
    result['scenarios_passed'] = [name for name in SCENARIOS
                                  if re.search(name + r'[ \t]+PASS[ \t]+', text)]
    result['scenarios_failed'] = [name for name in SCENARIOS
                                  if re.search(name + r'[ \t]+(?:FAIL|ERROR)[ \t]+', text)]
    result['overall_passes'] = len(re.findall(r'overall:\s*PASS(?:\r?\n|$)', text))
    result['device_verified'] = bool(re.search(
        r'device\s+: Qualcomm Adreno 750 \(NativeMetal V2\)', text))
    result['fence_timeouts'] = maximum(r'NX769J GPU fence waits calls \d+ timeouts (\d+)')
    result['client_created'] = maximum(
        r'NX769J GPU discovery vktest name \d+ class \d+ plugin \d+ created (\d+)')
    result['probe_starts'] = text.count('NXNM stage=entry')
    result['benchmark_failures'] = len(re.findall(r'overall:\s*FAIL(?:\r?\n|$)', text))
    result['user_metal_verified'] = bool(
        result['system_discovery'] and result['client_created'] and result['clear_pass'] and not result['clear_fail']
        and not result['pac_pids'] and not result['fatal_pids'] and not result['signals']
        and all((result[key] or 0) > 0 for key in ('clients_opened', 'submits', 'retires', 'ibs'))
        and result['drops'] == 0 and result['retires'] == result['submits'])
    result['benchmark_verified'] = bool(result['user_metal_verified'] and result['benchmark_pass']
                                        and result['benchmark_report'] and not result['benchmark_fail']
                                        and not result['jetsam_pids'] and result['device_verified']
                                        and len(result['scenarios_passed']) == len(SCENARIOS)
                                        and not result['scenarios_failed'] and not result['probe_errors']
                                        and not result['plugin_map_denied'])
    result['api_verified'] = bool(result['benchmark_verified'] and result['compute_pass']
                                   and not result['compute_fail'] and result['fence_timeouts'] == 0)
    # The older core counter also counts zero-deadline polls. New captures
    # identify final API results without changing a deadline or hiding a failure.
    waits = re.findall(r'NX769J GPU wait results calls (\d+) completed (\d+) pending (\d+) expired (\d+) failed (\d+)', text)
    result['wait_results'] = dict(zip(('calls', 'completed', 'pending', 'expired', 'failed'),
                                      map(int, waits[-1]))) if waits else None
    if result['wait_results']:
        wait = result['wait_results']
        result['api_verified'] = bool(result['benchmark_verified'] and result['compute_pass']
            and not result['compute_fail'] and wait['completed'] > 0
            and wait['calls'] == sum(wait[key] for key in ('completed', 'pending', 'expired', 'failed'))
            and not wait['expired'] and not wait['failed'])
    result['system_jobs'] = {}
    for owner in ('backboardd', 'SpringBoard'):
        pattern = r'NX769J GPU jobs ' + owner + r' submit (\d+) last \S+ retire (\d+) last \S+ drop (\d+)'
        rows = [tuple(map(int, row)) for row in re.findall(pattern, text)]
        result['system_jobs'][owner] = dict(zip(
            ('submitted', 'retired', 'dropped'),
            (max(row[i] for row in rows) for i in range(3)))) if rows else None
    result['gpu_jobs'] = {}
    for owner in GPU_JOB_OWNERS:
        pattern = r'NX769J GPU jobs ' + re.escape(owner) + r' submit (\d+) last \S+ retire (\d+) last \S+ drop (\d+)'
        rows = [tuple(map(int, row)) for row in re.findall(pattern, text)]
        result['gpu_jobs'][owner] = dict(zip(('submitted', 'retired', 'dropped'),
            (max(row[i] for row in rows) for i in range(3)))) if rows else None
    result['driver_errors'] = re.findall(r'NXNM driver pid=\d+ error=\d+ [^\r\n]+', text)
    result['system_process_errors'] = re.findall(
        r'(?:\[(?:backboardd|SpringBoard):\d+\] FATAL exception[^\r\n]*|'
        r'pac_exception_triage: process (?:backboardd|SpringBoard)\[\d+\][^\r\n]*|'
        r'memorystatus: (?:backboardd|SpringBoard) \[\d+\] exceeded mem limit[^\r\n]*)', text)
    result['compositor_jobs_verified'] = any(row and row['submitted'] > 0
        and row['submitted'] == row['retired'] and row['dropped'] == 0
        for row in result['system_jobs'].values())
    result['compositor_progress'] = {}
    for owner in result['system_jobs']:
        rows = re.findall(r'\[\s*(\d+\.\d+)\]: NX769J GPU jobs ' + owner
            + r' submit (\d+) last \S+ retire (\d+) last \S+ drop (\d+)', text)
        advances = []
        previous = 0
        for stamp, submitted, retired, dropped in rows:
            submitted = int(submitted)
            if submitted > previous and int(retired) > 0 and not int(dropped):
                advances.append(float(stamp))
                previous = submitted
        result['compositor_progress'][owner] = {
            'advancing_samples': len(advances),
            'seconds': round(advances[-1] - advances[0], 6) if len(advances) > 1 else 0,
        }
    # This records observed progress across a bounded interval. It is separate
    # from frame rate, presentation correctness and long-duration stability.
    result['sustained_compositor_jobs'] = any(row['advancing_samples'] >= 3 and row['seconds'] >= 30
                                             for row in result['compositor_progress'].values())
    gop_rows = re.findall(r'\[\s*(\d+\.\d+)\]: NX769J GOP totals swaps=(\d+) refused=\d+ copies=(\d+) '
                          r'retired=(\d+) blanks=\d+ errors=(\d+)', text)
    parsed = [(float(stamp), int(swaps), int(copies), int(retired), int(errors))
              for stamp, swaps, copies, retired, errors in gop_rows]
    advances = []
    previous = None
    for row in parsed:
        stamp, swaps, copies, retired, errors = row
        if previous is None or swaps > previous[1] or copies > previous[2] or retired > previous[3]:
            advances.append(stamp)
        previous = row
    first_seen = parsed[0][0] if parsed else 0
    last_seen = parsed[-1][0] if parsed else 0
    last_advance = advances[-1] if advances else first_seen
    stable = ([b - a for a, b in zip(advances, advances[1:])] + [last_seen - last_advance]) if parsed else [0]
    final = parsed[-1] if parsed else (0, 0, 0, 0, 0)
    result['gop_progress'] = {
        'samples': len(parsed), 'advancing_samples': len(advances),
        'first_seen_seconds': first_seen, 'last_seen_seconds': last_seen,
        'last_advance_seconds': last_advance,
        'longest_unchanged_seconds': round(max(stable), 6),
        'final_swaps': final[1], 'final_copies': final[2], 'final_retired': final[3],
        'final_errors': final[4],
    }
    result['compositor_stall_suspected'] = bool(parsed and final[3] and last_seen - last_advance >= 30)
    result['system_gpu_verified'] = bool(result['api_verified'] and result['wait_results']
        and result['compositor_jobs_verified'] and result['sustained_compositor_jobs'] and not result['driver_errors']
        and not result['system_process_errors']
        and all(not row or row['submitted'] == row['retired'] and row['dropped'] == 0
                for row in result['system_jobs'].values()))
    return result


def replay(raw):
    decoder = ObserverText()
    result = analyze((decoder.console(raw) + decoder.pending).decode('utf-8', 'replace'))
    result['boot_count'] = raw.count(BOOT_LEASE)
    if result['boot_count'] != 1:
        result['user_metal_verified'] = result['benchmark_verified'] = result['api_verified'] = False
        result['system_gpu_verified'] = False
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--json', type=Path, help='Also save the report')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--require-benchmark', action='store_true')
    selection.add_argument('--require-api', action='store_true',
                           help='require rendering, shader compilation and guarded compute readback')
    selection.add_argument('--require-system', action='store_true',
                           help='also require compositor GPU jobs and final wait/error accounting; UI correctness is separate')
    args = parser.parse_args()
    result = replay(args.capture.read_bytes())
    data = json.dumps(result, indent=2) + '\n'
    if args.json:
        args.json.write_text(data, encoding='utf-8')
    print(data, end='')
    field = ('system_gpu_verified' if args.require_system else 'api_verified' if args.require_api
             else 'benchmark_verified' if args.require_benchmark else 'user_metal_verified')
    return 0 if result[field] else 1


if __name__ == '__main__':
    raise SystemExit(main())
