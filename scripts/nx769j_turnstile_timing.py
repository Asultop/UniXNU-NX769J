#!/usr/bin/env python3
"""Stage and check the optional 24A446 interrupt timeout diagnostics.

Set NX769J_PI_TIMING=1 for the resident object builder. Leave it unset or
set it to 0 for the stock priority-inheritance chain. After a panic, pass
the preserved cdc.raw to this script. Timing is only available at an
ordinary outermost synchronous IPC boost exit after the fatal decision.
The peak site identifies a timed operation and cannot identify a lock
owner. All phase counters are 19.2 MHz ticks.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile


PATCH = Path(__file__).resolve().parents[1] / 'package/cpu/Nx769jTurnstileTiming.patch'
PATCH_SHA = 'f8aa32646fba6875b1bdc6ef26165b6036d592329552c8dca2d720a94ccb3f15'
SOURCES = {
    'turnstile': 'cb844a54e23ad310c38aad52d6794f58c268640440d681070db9274dad72021e',
    'timeout': '459c2984e5299740915b50afe9861a40a4cbeab6ab1e78f899e7787b54cfe0e8',
}
OUTPUTS = {
    'turnstile': '77ed90b7a84f4eabfa88f24b8e08eb0ee10d8cd54118a673dbc40b6a9ca6093e',
    'timeout': 'c71c186c309e0336b975046024d516d07bf2df3e8298e5a4c6699e2934490a61',
}
FLAG = '-DNX769J_PI_TIMING=1'
SYMBOL = '_nx769j_pi_panic'


def enabled(env):
    value = env.get('NX769J_PI_TIMING', '0')
    if value == '0':
        return False
    if (value != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446'
            or env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0'
            or env.get('XNU_RESIDENT_IO') != '1'):
        raise ValueError('NX769J_PI_TIMING requires the 24A446 arm64e Resident IO build')
    return True


def transform(xnu):
    patch = PATCH.read_bytes()
    if sha256(patch).hexdigest() != PATCH_SHA:
        raise ValueError('Changed turnstile timing patch')
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder) / 'osfmk/kern'
        dest.mkdir(parents=True)
        for unit, digest in SOURCES.items():
            src = xnu / 'osfmk/kern' / (unit + '.c')
            data = src.read_bytes()
            if sha256(data).hexdigest() != digest:
                raise ValueError('Changed turnstile timing input ' + unit)
            (dest / src.name).write_bytes(data)
        subprocess.run(['patch', '-p1', '--batch', '--forward', '--fuzz=0', '--quiet'],
                       cwd=folder, input=patch, check=True)
        pair = {u: (dest / (u + '.c')).read_bytes() for u in SOURCES}
        if {u: sha256(data).hexdigest() for u, data in pair.items()} != OUTPUTS:
            raise ValueError('Incomplete turnstile timing overlay')
        return pair


def stage(xnu, out):
    pair = transform(xnu)
    for unit in pair:
        src = out / (unit + '.c')
        if src.exists() or src.is_symlink():
            raise FileExistsError(src)
    for unit, data in pair.items():
        src = out / (unit + '.c')
        with src.open('xb') as stream:
            stream.write(data)
        src.chmod(0o444)


def audit(unit, obj):
    """Require the actual Mach-O caller and provider, including the original fallbacks."""
    if obj.is_symlink() or obj.name != unit + '.o' or unit not in SOURCES:
        raise ValueError('Unexpected turnstile timing object')
    undefined = subprocess.check_output(['llvm-nm', '-ju', obj], text=True).splitlines()
    defined = subprocess.check_output(['llvm-nm', '-jU', obj], text=True).splitlines()
    caller = unit == 'timeout'
    raw = obj.read_bytes()
    if (undefined.count(SYMBOL) != int(caller) or defined.count(SYMBOL) != int(not caller)
            or raw.count(b'nx_pi_ticks=') != int(caller)):
        raise ValueError('Unpaired turnstile timing symbol in ' + unit)
    if caller:
        asm = subprocess.check_output(['llvm-objdump', '--macho', '-d', obj], text=True)
        if (len(re.findall(r'\bbl\s+' + SYMBOL + r'\s*$', asm, re.M)) != 1
                or any(s not in raw for s in (b'nx_irq[', b'nx_wq_ticks=', b'nx_clutch_ticks=', b'nx_preempt='))):
            raise ValueError('Missing fatal turnstile timing call or existing diagnostics')
    elif '_nx_pi_slots' not in defined or '_ml_get_timebase' not in undefined:
        raise ValueError('Missing per-CPU turnstile timing')


SITES = ('other', 'initial_waitq', 'inheritor_thread', 'inheritor_waitq', 'reserve',
         'ticket_wait', 'thread_relock', 'seed_priority', 'to_thread', 'to_turnstile', 'from_thread')
ROW = re.compile(rb'Interrupts held disabled timed out: (\d{1,15}) us >= 625 us '
                 rb'nx_pi_ticks=((?:\d{1,20},){7}\d{1,20}) nx_irq\[([0-8])\]='
                 rb'((?:[0-9a-f]{1,16},){7}[0-9a-f]{1,16}) '
                 rb'\(start: (\d{1,20}), end: (\d{1,20})\)')


def decode(raw):
    # The resident observer can insert its fixed marker inside the panic line.
    data = raw.replace(b'\r\nNX769J EARLY panic\r\n', b'')
    rows = list(ROW.finditer(data))
    if len(rows) != 1 or data.count(b'nx_pi_ticks=') != 1:
        raise ValueError('Expected one complete timed turnstile panic')
    row = rows[0]
    loops, threads, locks, priority, other, site, hop, peak = map(int, row[2].split(b','))
    start, end = int(row[5]), int(row[6])
    ticks = end - start
    if (not 0 < start < end < 1 << 64 or ticks < 12000 or ticks*5//96 != int(row[1])
            or locks + priority + other != ticks or not 0 < loops < 1 << 32 or threads > loops
            or site >= len(SITES) or hop > loops or (site and hop == loops)
            or not 0 < peak <= (other if site == 0 else locks if site <= 6 else priority)):
        raise ValueError('Inconsistent turnstile timing or IRQ clocks')
    return dict(sha256=sha256(raw).hexdigest(), start=start, end=end, ticks=ticks,
                loops=loops, thread_visits=threads, lock_ticks=locks, priority_ticks=priority,
                other_ticks=other, peak_site=SITES[site], peak_hop=hop, peak_ticks=peak,
                callers=row[4].decode().split(',')[:int(row[3])])


PREEMPT = re.compile(
    rb'preemption disable timeout exceeded: gross (\d{1,15}) us, net (\d{1,15}) us >= 6250 us '
    rb'nx_preempt=(\d{1,20}),(\d{1,20}) enter\[([0-3])\]=((?:[0-9a-f]{1,16},){2}[0-9a-f]{1,16}) '
    rb'exit\[([0-8])\]=((?:[0-9a-f]{1,16},){7}[0-9a-f]{1,16}) '
    rb'\(start: (\d{1,20}), end: (\d{1,20})\)')
LEGACY = re.compile(
    rb'preemption disable timeout exceeded: gross (\d{1,12})\.(\d{1,3}) ms, net (\d{1,12})\.(\d{1,3}) ms '
    rb'>= 6\.250 ms \(start: (\d{1,20}), end: (\d{1,20})\)')


def decode_preemption(raw):
    data = raw.replace(b'\r\nNX769J EARLY panic\r\n', b'')
    if data.count(b'preemption disable timeout exceeded:') != 1:
        raise ValueError('Expected one preemption timeout')
    saved = PREEMPT.search(data)
    old = LEGACY.search(data)
    if (not saved and not old) or data.count(b'nx_preempt=') != int(bool(saved)):
        raise ValueError('Incomplete preemption evidence')
    if old:
        # XNU printed the remainder with %llu, without padding it to three digits.
        gross = int(old[1])*1000 + int(old[2])
        net = int(old[3])*1000 + int(old[4])
        start, end = int(old[5]), int(old[6])
        result = dict(legacy=True)
    else:
        gross, net, tid, net_ticks = map(int, saved.groups()[:4])
        start, end = int(saved[9]), int(saved[10])
        if not 0 < tid < 1 << 64 or not 120000 <= net_ticks <= end-start or net_ticks*5//96 != net:
            raise ValueError('Inconsistent preemption thread or net duration')
        result = dict(legacy=False, tid=tid, net_ticks=net_ticks)
        for key, index in (('enter', 5), ('exit', 7)):
            count = int(saved[index])
            stack = saved[index+1].decode().split(',')
            if any(int(pc, 16) for pc in stack[count:]) or any(not int(pc, 16) for pc in stack[:count]):
                raise ValueError('Inconsistent preemption stack length')
            result[key] = stack[:count]
    if not 0 < start < end < 1 << 64 or (end-start)*5//96 != gross or not 6250 <= net <= gross:
        raise ValueError('Inconsistent preemption clocks')
    return dict(result, sha256=sha256(raw).hexdigest(), start=start, end=end,
                gross_ticks=end-start, gross_us=gross, net_us=net)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--preemption', action='store_true',
                        help='Decode an outer preemption timeout and any saved entry and exit PCs')
    args = parser.parse_args()
    try:
        reader = decode_preemption if args.preemption else decode
        print(json.dumps(reader(args.capture.read_bytes()), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
