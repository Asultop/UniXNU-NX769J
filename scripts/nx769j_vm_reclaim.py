#!/usr/bin/env python3
"""Stage the pinned 24A446 flush fix and audit its arm64e call sites."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


# XNU ac9718fb. Drop this board selection when updating to a fixed source.
ORIGINAL = '59410239be2d28e5b59c1eb4683d5ea7296ecc4a62955ac8662201d4dfd26d34'
FIXED = '3e62f84f492ccb967f9a134f8c05f7df53d0b8204ab5707566130df35e783702'
FLUSH = '_vm_deferred_reclamation_buffer_flush_internal'
ACQUIRE = '_vmdr_acquire_task_metadata'
RELEASE = '_vmdr_metadata_release'
DRAIN = '_vm_deferred_reclamation_task_drain'
WATERMARK = '_task_footprint_exceeded'
HANDOFF = '_lck_mtx_gate_handoff'
UNLOCK = '_lck_mtx_unlock'
RETAIN = '_os_ref_retain_internal'


def enabled(env):
    option = env.get('NX769J_VM_RECLAIM_RELEASE', '0')
    if option == '0':
        return False
    if (option != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0' or
            env.get('XNU_RESIDENT_IO') != '1'):
        raise ValueError('NX769J_VM_RECLAIM_RELEASE requires arm64e 24A446 Resident IO')
    return True


def stage(source, out):
    """Release the acquired reference only after the last ownership handoff."""
    data = source.read_bytes()
    end = b'\tvmdr_metadata_disown(metadata);\n\n\t*bytes_reclaimed_out = bytes_reclaimed;'
    if hashlib.sha256(data).hexdigest() != ORIGINAL or data.count(end) != 1:
        raise ValueError('Unexpected 24A446 vm_reclaim.c input')
    data = data.replace(end, end.replace(b'\n\n', b'\n\tvmdr_metadata_release(metadata);\n\n'))
    if hashlib.sha256(data).hexdigest() != FIXED:
        raise ValueError('Unexpected staged vm_reclaim.c')
    dest = out / 'vm_reclaim.c'
    with dest.open('xb') as stream:
        stream.write(data)
    dest.chmod(0o444)
    return dest


def call_sites(path, *, linked):
    symbols = [FLUSH, ACQUIRE, RELEASE, DRAIN]
    if linked:
        symbols.append(WATERMARK)
    text = subprocess.check_output(['llvm-objdump', '-dr', '--no-show-raw-insn',
                                    '--disassemble-symbols=' + ','.join(symbols), path], text=True)
    pattern = (r'^\s*([0-9a-f]+):\s+bl\s+0x[0-9a-f]+ <(\w+)>' if linked else
               r'^\s*([0-9a-f]+):\s+ARM64_RELOC_BRANCH26\s+(\w+)$')
    result = {}
    current = None
    for line in text.splitlines():
        header = re.match(r'^[0-9a-f]+ <(\w+)>:', line)
        if header:
            current = header[1]
            if current in result:
                raise ValueError('Duplicate symbol ' + current)
            result[current] = []
        call = re.match(pattern, line)
        if call and current:
            result[current].append((call[2], '0x' + call[1]))
    if set(result) != set(symbols):
        raise ValueError('Unexpected deferred reclaim symbols')
    return result


def audit(path, *, linked=False, stock=False):
    """Check direct call targets in an object or a linked unstripped kernel."""
    calls = call_sites(path, linked=linked)

    def names(symbol):
        return [target for target, _ in calls[symbol]]

    if (names(ACQUIRE).count(RETAIN) != 1 or
            names(RELEASE)[:2] != ['_os_ref_release_barrier_internal', '_vm_map_deallocate']):
        raise ValueError('Unexpected reclaim metadata lifetime')
    # A retry drops the gate but retains the metadata. Only the final
    # gate handoff and unlock can be followed by a reference release.
    flush = names(FLUSH)
    gates = [i for i, target in enumerate(flush) if target == HANDOFF]
    final = [UNLOCK] if stock else [UNLOCK, RELEASE]
    if (len(gates) != 2 or flush.count(ACQUIRE) != 1 or flush.index(ACQUIRE) > gates[0] or
            flush.count(RELEASE) != int(not stock) or
            flush[gates[0] + 1:gates[0] + 3] != [UNLOCK, '_lck_mtx_lock'] or
            flush[gates[1] + 1:gates[1] + 1 + len(final)] != final):
        raise ValueError('Unexpected flush ownership or release')
    drain = names(DRAIN)
    if (drain.count(RETAIN) != 1 or drain.count(RELEASE) != 1 or
            drain[drain.index(RELEASE) - 2:drain.index(RELEASE)] != [HANDOFF, UNLOCK]):
        raise ValueError('Unexpected deferred reclaim drain')
    if linked:
        hwm = names(WATERMARK)
        order = ['_vm_deferred_reclamation_task_has_ring', DRAIN, '_ledger_get_balance',
                 '_nx769j_biomed_footprint', '_memorystatus_log_exception',
                 '_memorystatus_on_ledger_footprint_exceeded']
        if FLUSH in hwm or [name for name in hwm if name in order] != order:
            raise ValueError('Unexpected footprint callback')
    return dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), stock=stock,
                flush_calls=calls[FLUSH], drain_calls=calls[DRAIN], watermark_calls=calls.get(WATERMARK))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kernel', type=Path, help='24A446 kernel.unstripped')
    parser.add_argument('--stock', action='store_true', help='require the original unbalanced flush')
    args = parser.parse_args()
    print(json.dumps(audit(args.kernel, linked=True, stock=args.stock), indent=2))
