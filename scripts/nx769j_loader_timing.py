#!/usr/bin/env python3
"""Decode one resident 24A446 loader handoff from a saved raw CDC stream."""
import argparse
import hashlib
import json
from pathlib import Path
import re

START = 'NX769J DARWINBOOT 24A446 ExitBootServices OK cpu=1 WD armed boot=45 feed=15'
END = 'vm_cache_geometry_colors:'
OWNER = b'NX769J WD owner=XNU'
LOADER = b'NX769J resident loader 24A446'
EARLY = b'NX769J EARLY start_first_cpu'
PERF = b'NX769J EFI PERF'
WORK = b'NX769J EFI WORK'
PRE = b'NX769J EFI PRE'
ENTRY = b'NX769J EFI ENTRY'
COUNTERS = ('start_us', 'pre_cpu1_us', 'total_us', 'gop_us', 'draws', 'rows')
EARLIER = ('dxe_ticks', 'fv_ticks', 'hz', 'dxe_us', 'dxe_to_fv_us')
ENTRY_FIELDS = ('entry_ticks', 'validated_ticks', 'handoff_ticks', 'shift', 'packed')
STAGES = ('crc_us', 'snapshot_us', 'parse_us', 'members_us', 'alloc_us',
          'identity_us', 'stage_us', 'map_us', 'service_us')
STAMP = re.compile(rb'^\[[ \t]*(\d{1,14})\.(\d{6})\]:[ \t]+', re.M)
MAX = (1 << 64) - 1


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _line(raw, offset):
    stop = raw.find(b'\n', offset)
    _require(stop != -1, 'truncated CDC line')
    return raw[offset:stop].removesuffix(b'\r'), stop + 1


def _once(raw, token):
    at = raw.find(token)
    _require(at >= 0, f'missing {token.decode()}')
    _require(raw.find(token, at+1) == -1, f'multiple generations or duplicate {token.decode()}')
    return at


def _marker(raw, name, timed):
    _require(type(name) is str and re.fullmatch(r'[!-~][ -~]{0,255}', name), 'invalid literal marker')
    token = name.encode('ascii')
    at, match = 0, None
    while (pos := raw.find(token, at)) != -1:
        at = pos + len(token)
        base = raw.rfind(b'\n', 0, pos) + 1
        stamp = STAMP.match(raw, base)
        if (stamp and timed and stamp.end() == pos) or (not timed and base == pos):
            _require(match is None, f'ambiguous marker {name}')
            match = base
    _require(match is not None, f'missing {"timestamped " if timed else ""}marker {name}')
    return match


def _stamp(m):
    value = int(m[1])*1_000_000 + int(m[2])
    _require(value <= MAX, 'kernel timestamp overflow')
    return value


def _fields(line, tag, names):
    fields = line.removeprefix(tag+b' ').split(b' ')
    _require(line.startswith(tag+b' ') and len(fields) == len(names), 'incomplete loader timing row')
    result = {}
    for name, field in zip(names, fields):
        key, _, value = field.partition(b'=')
        _require(key == name.encode() and re.fullmatch(rb'0|[1-9]\d{0,19}', value)
                 and int(value) <= MAX, f'invalid loader field {name}')
        result[name] = int(value)
    return result


def decode(raw, start=START, end=END, *, allow_legacy=False, require_pre=False, require_entry=False):
    """Use literal line prefixes. Only timestamped kernel lines can close the interval."""
    _require(type(raw) is bytes and raw, 'expected nonempty raw CDC bytes')
    # Scan the complete stream before selecting boundaries. CPU1 replays
    # its welcome block on every attachment, even within a single boot.
    welcome = _once(raw, b'NX769J DARWINBOOT')
    owner = _once(raw, OWNER)
    loader = _once(raw, b'NX769J resident loader')
    early = _once(raw, EARLY)
    begin = _marker(raw, start, False)
    finish = _marker(raw, end, True)
    _require(welcome <= begin < early < finish and owner < loader < early,
             'reversed or incomplete CDC boundaries')
    _require(welcome == 0 or raw[welcome-1] == 10, 'invalid observer boundary')
    _require(not STAMP.search(raw,0,welcome), 'kernel timestamps precede observer generation')
    _require(_line(raw,welcome) == (START.encode(),owner) and
             _line(raw,owner) == (OWNER,loader), 'unexpected 24A446 observer header')
    title, pos = _line(raw,loader)
    _require(title == LOADER and (begin in (welcome,owner,loader) or
             (begin == pos and raw.startswith(PERF,begin))), 'unexpected loader boundary')
    _require(_line(raw,early)[0] == EARLY and raw[early-1] == 10, 'invalid early XNU boundary')
    first = STAMP.search(raw, pos, finish+len(_line(raw,finish)[0]))
    _require(first and early < first.start() <= finish, 'missing first timestamped kernel line')
    _require(b'NX769J EARLY dropped=' not in raw[welcome:first.start()], 'early console data loss')
    kernel, final = _stamp(first), _stamp(STAMP.match(raw,finish))
    _require(final >= kernel, 'reversed kernel timestamps')
    report = dict(capture_sha256=hashlib.sha256(raw).hexdigest(), capture_bytes=len(raw),
                  markers=dict(start=start, end=end, start_offset=begin, end_offset=finish,
                               first_xnu_offset=first.start()),
                  first_xnu_us=kernel, end_us=final, first_xnu_to_end_us=final-kernel,
                  pre=None, pre_status='unavailable', counter_to_dxe_us=None, dxe_to_fv_us=None,
                  entry=None, entry_status='unavailable', counter_to_entry_us=None,
                  entry_validation_us=None, post_validation_us=None, handoff_to_dxe_us=None,
                  relocated_bytes=None,
                  counter_to_loader_us=None, loader_total_us=None, pre_cpu1_to_first_xnu_us=None,
                  perf=None, work=None, unclassified_loader_us=None)
    if PERF not in raw and WORK not in raw:
        _require(PRE not in raw and ENTRY not in raw and b'NX769J EFI' not in raw[pos:early],
                 'truncated loader timing')
        _require(allow_legacy and not require_pre and not require_entry,
                 'no loader timing in this capture, use --allow-legacy for XNU timestamps only')
        report['timing'] = 'unavailable'
        return report
    _require(_once(raw,PERF) == pos, 'PERF must follow the resident loader line')
    perf_line, pos = _line(raw,pos)
    _require(_once(raw,WORK) == pos, 'WORK must follow PERF')
    work_line, pos = _line(raw,pos)
    perf = _fields(perf_line, PERF, COUNTERS)
    work = _fields(work_line, WORK, STAGES)
    start_us, stop_us, total = (perf[key] for key in COUNTERS[:3])
    if PRE in raw:
        _require(_once(raw,PRE) == pos, 'PRE must immediately follow WORK')
        pre_line, pos = _line(raw,pos)
        pre = _fields(pre_line,PRE,EARLIER)
        dxe, fv, hz, dxe_us, elapsed = (pre[key] for key in EARLIER)
        _require(0 < hz <= 0xffffffff and dxe <= fv and
                 dxe * 1_000_000 // hz == dxe_us and fv * 1_000_000 // hz == start_us and
                 (fv-dxe) * 1_000_000 // hz == elapsed, 'inconsistent DXE or FV counter')
        report.update(pre=pre, pre_status='measured', counter_to_dxe_us=dxe_us, dxe_to_fv_us=elapsed)
    else:
        _require(not require_pre and not require_entry, 'PRE is absent from this loader timing record')
        report['pre_status'] = 'not_recorded'
    if ENTRY in raw:
        _require(report['pre'] and _once(raw,ENTRY) == pos, 'ENTRY must immediately follow PRE')
        entry_line, pos = _line(raw,pos)
        entry = _fields(entry_line,ENTRY,ENTRY_FIELDS)
        begin_tick, checked, handoff, shift, packed = (entry[k] for k in ENTRY_FIELDS)
        _require(begin_tick <= checked <= handoff <= dxe and shift in (0,0x80000) and
                 packed == 0x6b21000, 'inconsistent handoff or bundle geometry')
        report.update(entry=entry, entry_status='measured', counter_to_entry_us=begin_tick*1_000_000//hz,
                      entry_validation_us=(checked-begin_tick)*1_000_000//hz,
                      post_validation_us=(handoff-checked)*1_000_000//hz,
                      handoff_to_dxe_us=(dxe-handoff)*1_000_000//hz,
                      relocated_bytes=packed if shift else 0)
    else:
        _require(not require_entry, 'ENTRY is absent from this loader timing record')
        report['entry_status'] = 'not_recorded'
    _require(pos <= early and pos-loader < 3072 and b'NX769J EFI' not in raw[pos:early],
             'invalid observer handoff length or order')
    # The two absolute timestamps and elapsed time are truncated separately.
    _require(stop_us-start_us in (total,total+1), 'inconsistent loader timestamps')
    _require(stop_us <= kernel, 'incompatible loader and XNU counter epochs')
    _require(perf['draws'] <= 0xffffffff and perf['rows'] <= 0xffffffff and
             0 < perf['draws'] and 2480+76*(perf['draws']-1) <= perf['rows'] <= 2480*perf['draws'],
             'invalid portrait display counters')
    remainder = total-perf['gop_us']-sum(work.values())
    _require(remainder >= 0, 'work and display intervals exceed loader time')
    report.update(timing='measured', counter_to_loader_us=start_us, loader_total_us=total,
                  pre_cpu1_to_first_xnu_us=kernel-stop_us, perf=perf, work=work,
                  unclassified_loader_us=remainder,
                  scope=['start_us is the architectural counter at fv_begin, not wall time since reset.',
                         'ENTRY covers the board shim. Post-validation includes the relocation only when shift is nonzero.',
                         'Handoff to DXE includes BootShim, SEC, FV dispatch and earlier drivers.',
                         'PRE times this DXE driver entry through the FV boot request, including intervening firmware and user choices.',
                         'Work excludes GOP painting. The remainder includes uninstrumented work and rounding.',
                         'The cross-core gap assumes a shared counter epoch and ends at the first stamped XNU message.',
                         'The observer banner supplies no ExitBootServices or kernel-entry timestamp.'])
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('cdc', type=Path, help='raw cdc.raw file')
    cli.add_argument('--start', '--start-marker', default=START, help='literal observer line prefix')
    cli.add_argument('--end', '--end-marker', default=END, help='literal timestamped XNU line prefix')
    policy = cli.add_mutually_exclusive_group()
    policy.add_argument('--allow-legacy', action='store_true', help='permit a complete header without either timing row')
    policy.add_argument('--require-pre', action='store_true', help='require DXE timing in addition to PERF and WORK')
    policy.add_argument('--require-entry', action='store_true', help='require the board entry and DXE timing')
    args = cli.parse_args()
    try:
        result = decode(args.cdc.read_bytes(), args.start, args.end, allow_legacy=args.allow_legacy,
                        require_pre=args.require_pre, require_entry=args.require_entry)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
