#!/usr/bin/env python3
"""Compare the linked 24A446 checkdirs_callback before and after the union root fix.

Pass two saved run directories, each containing kernel.unstripped. Unicorn
executes the ARM64e callback. The process, vnodes, locks and ref/rele calls
are simulated. The global reference transfer in checkdirs is outside the test.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct

from unicorn import (Uc, UcError, UC_ARCH_ARM64, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                     UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE)
from unicorn.arm64_const import (UC_CPU_ARM64_MAX, UC_ARM64_REG_LR, UC_ARM64_REG_PC,
                                UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1)


# Slide every linked address equally to retain the original ADRP and BL offsets.
SLIDE = 0xfffffff000000000
CALLBACK = '_checkdirs_callback'
GLOBALS = ('_kernproc', '_rootvnode')
CALLS = ('_proc_fdlock', '_proc_fdunlock', '_proc_dirs_lock_exclusive',
         '_proc_dirs_unlock_exclusive', '_vnode_ref', '_vnode_rele')
KERNEL, USER, ARGS, RETURN, STACK = 0x100000, 0x101000, 0x102000, 0x103000, 0x105000
# 24A446 arm64e proc.p_fd.fd_cdir and fd_rdir. These are adjacent vnode pointers.
CDIR, RDIR = 0x130, 0x138
OLD, NEW, OTHER = 0x200000, 0x201000, 0x202000
NAMES = {OLD: 'old', NEW: 'new', OTHER: 'other', 0: 'null'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def linked_callback(raw):
    """Resolve defined section symbols in this exact kernel, ignoring debug entries."""
    magic, cpu, subtype, kind, count, size = struct.unpack_from('<6I', raw)
    require((magic, cpu, kind) == (0xfeedfacf, 0x100000c, 2) and
            subtype & 0xffffff == 2, 'expected an ARM64e Mach-O executable')
    at, end = 32, 32 + size
    require(end <= len(raw) and count <= size // 8, 'invalid load command bounds')
    text = table = None
    for _ in range(count):
        cmd, n = struct.unpack_from('<II', raw, at)
        require(8 <= n <= end - at and n % 8 == 0, 'invalid load command')
        if cmd == 0x19 and raw[at+8:at+24].rstrip(b'\0') == b'__TEXT_EXEC':
            require(n >= 72 and text is None, 'invalid executable segment')
            va, span, off, length = struct.unpack_from('<4Q', raw, at+24)
            require(0 < length <= span and off + length <= len(raw), 'invalid text extent')
            text = (va - SLIDE, raw[off:off+length])
        if cmd == 2:
            require(n == 24 and table is None, 'invalid symbol table command')
            table = struct.unpack_from('<4I', raw, at+8)
        at += n
    require(at == end and text and table, 'missing text or symbol table')
    base, code = text
    off, count, strings, length = table
    require(off + count*16 <= len(raw) and strings + length <= len(raw),
            'symbol table outside image')
    wanted = {name.encode(): name for name in (CALLBACK, *GLOBALS, *CALLS)}
    symbols, addresses = {}, []
    for idx, flags, sect, _, addr in struct.iter_unpack('<IBBHQ', raw[off:off+count*16]):
        if flags & 0xe0 or flags & 0xe != 0xe or not sect:
            continue
        addr -= SLIDE
        if base <= addr < base + len(code):
            addresses.append(addr)
        stop = raw.find(b'\0', strings + idx, strings + length)
        require(stop >= 0, 'invalid symbol name')
        name = wanted.get(raw[strings+idx:stop])
        if name:
            require(name not in symbols, 'ambiguous symbol ' + name)
            symbols[name] = addr
    missing = set(wanted.values()) - symbols.keys()
    require(not missing, 'missing symbols ' + ', '.join(sorted(missing)))
    require(len(set(symbols.values())) == len(symbols), 'aliased callback symbols')
    start = symbols[CALLBACK]
    stop = min((a for a in addresses if a > start), default=0)
    require(all(base <= symbols[s] < base + len(code) for s in (CALLBACK, *CALLS))
            and 0 < stop - start <= 4096, 'invalid callback extent')
    return symbols, code[start-base:stop-base]


@dataclass(frozen=True)
class Case:
    name: str
    proc: int
    cwd: int
    rdir: int = 0
    root: int = OLD
    fail: int = 0
    # Change cwd or root between the initial check and the locked recheck.
    change: str = ''


CASES = (
    Case('kernel-root', KERNEL, OLD),
    Case('kernel-unrelated-root', KERNEL, OLD, root=OTHER),
    Case('kernel-unrelated-cwd', KERNEL, OTHER),
    Case('kernel-cwd-changed', KERNEL, OLD, change='cwd'),
    Case('kernel-root-changed', KERNEL, OLD, change='root'),
    Case('kernel-second-ref-unavailable', KERNEL, OLD, fail=2),
    Case('user-cwd', USER, OLD, OTHER),
    Case('user-rdir', USER, OTHER, OLD),
    Case('user-both', USER, OLD, OLD),
    Case('user-neither', USER, OTHER),
    Case('user-unrelated-root', USER, OLD, root=OTHER),
    Case('user-first-ref-failed', USER, OLD, OLD, fail=1),
    Case('user-second-ref-failed', USER, OLD, OLD, fail=2),
    Case('user-cwd-changed', USER, OLD, change='cwd'),
    Case('user-rdir-still-matches', USER, OLD, OLD, change='cwd'),
)


def expected(case, fixed):
    # The kernel cwd borrows rootvnode's usecount. An ordinary cwd and rdir
    # each own a usecount even if they point at the same directory.
    cwd, rdir = case.cwd, case.rdir
    if OLD not in (cwd, rdir):
        return cwd, rdir, [], False
    borrowed = fixed and case.proc == KERNEL
    if not borrowed and case.fail:
        events = ['ref-failed'] if case.fail == 1 else ['+new', 'ref-failed', '-new']
        return cwd, rdir, events, False
    if case.change == 'cwd':
        cwd = OTHER
    if borrowed:
        root = OTHER if case.change == 'root' else case.root
        return NEW if cwd == root == OLD else cwd, rdir, [], True
    moved = (cwd, rdir).count(OLD)
    events = ['+new', '+new'] + ['-old'] * moved + ['-new'] * (2 - moved)
    return NEW if cwd == OLD else cwd, NEW if rdir == OLD else rdir, events, True


class Model:
    def __init__(self, run):
        raw = (run/'kernel.unstripped').read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        receipt = run/'kernel.json'
        if receipt.exists():
            require(json.loads(receipt.read_bytes())['native_sha256'] == digest,
                    'kernel.unstripped differs from kernel.json')
        self.symbols, code = linked_callback(raw)
        self.start = self.symbols[CALLBACK]
        self.end = self.start + len(code)
        self.info = dict(run=run.name, kernel_sha256=digest,
                         callback=hex(self.start + SLIDE), callback_bytes=len(code),
                         callback_sha256=hashlib.sha256(code).hexdigest())
        self.calls = {self.symbols[name]: name for name in CALLS}
        cpu = self.cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        cpu.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        for page in {a & ~4095 for a in (*self.calls, self.start, self.end - 1)}:
            cpu.mem_map(page, 4096, UC_PROT_READ | UC_PROT_EXEC)
        cpu.mem_write(self.start, code)
        for page in {self.symbols[name] & ~4095 for name in GLOBALS}:
            cpu.mem_map(page, 4096, UC_PROT_READ)
        cpu.mem_map(KERNEL, 8192, UC_PROT_READ | UC_PROT_WRITE)
        cpu.mem_map(ARGS, 4096, UC_PROT_READ)
        cpu.mem_map(RETURN, 4096, UC_PROT_EXEC)
        cpu.mem_map(STACK - 4096, 4096, UC_PROT_READ | UC_PROT_WRITE)
        cpu.mem_write(ARGS, struct.pack('<QQ', OLD, NEW))
        cpu.mem_write(self.symbols['_kernproc'], struct.pack('<Q', KERNEL))
        cpu.hook_add(UC_HOOK_CODE, self.boundary)
        cpu.hook_add(UC_HOOK_MEM_WRITE, self.check_store, begin=KERNEL, end=ARGS-1)

    def check_store(self, cpu, access, address, size, value, data):
        require(self.locks == ['dirs', 'fd'] and size == 8 and value == NEW
                and address - self.case.proc in (CDIR, RDIR), 'unexpected process write')

    def boundary(self, cpu, pc, size, data):
        if self.start <= pc < self.end:
            return
        name = self.calls.get(pc)
        arg = cpu.reg_read(UC_ARM64_REG_X0)
        result = 0
        if name == '_vnode_ref':
            require(not self.locks and arg == NEW, 'invalid vnode_ref')
            self.attempts += 1
            if self.case.fail == self.attempts:
                result = 2  # ENOENT
            self.events.append('ref-failed' if result else '+new')
        elif name == '_vnode_rele':
            require(not self.locks and arg in (OLD, NEW), 'invalid vnode_rele')
            self.events.append('-' + NAMES[arg])
        else:
            require(name and arg == self.case.proc, f'unexpected call at {pc:#x}')
            if name == '_proc_dirs_lock_exclusive':
                require(not self.locks, 'directory lock order')
                if self.case.change == 'cwd':
                    cpu.mem_write(arg + CDIR, struct.pack('<Q', OTHER))
                if self.case.change == 'root':
                    cpu.mem_write(self.symbols['_rootvnode'], struct.pack('<Q', OTHER))
                self.locks.append('dirs')
            elif name == '_proc_fdlock':
                require('fd' not in self.locks, 'nested fd lock')
                self.locks.append('fd')
            else:
                lock = 'fd' if name == '_proc_fdunlock' else 'dirs'
                require(self.locks and self.locks.pop() == lock, 'unlock order')
            self.lock_calls.append(name)
        cpu.reg_write(UC_ARM64_REG_X0, result)
        cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_LR))

    def run(self, case, fixed):
        self.case, self.attempts = case, 0
        self.events, self.locks, self.lock_calls = [], [], []
        cpu = self.cpu
        cpu.mem_write(self.symbols['_rootvnode'], struct.pack('<Q', case.root))
        cpu.mem_write(case.proc + CDIR, struct.pack('<QQ', case.cwd, case.rdir))
        cpu.reg_write(UC_ARM64_REG_X0, case.proc)
        cpu.reg_write(UC_ARM64_REG_X1, ARGS)
        cpu.reg_write(UC_ARM64_REG_SP, STACK)
        cpu.reg_write(UC_ARM64_REG_LR, RETURN)
        cpu.emu_start(self.start, RETURN, count=300)
        require(cpu.reg_read(UC_ARM64_REG_PC) == RETURN and
                cpu.reg_read(UC_ARM64_REG_SP) == STACK and
                cpu.reg_read(UC_ARM64_REG_X0) == 0, 'callback did not return PROC_RETURNED')
        cwd, rdir = struct.unpack('<QQ', cpu.mem_read(case.proc + CDIR, 16))
        want_cwd, want_rdir, events, recheck = expected(case, fixed)
        locks = ['_proc_fdlock', '_proc_fdunlock']
        if recheck:
            locks += ['_proc_dirs_lock_exclusive', '_proc_fdlock', '_proc_fdunlock',
                      '_proc_dirs_unlock_exclusive']
        require(not self.locks and self.lock_calls == locks, 'unexpected lock trace')
        require((cwd, rdir, self.events) == (want_cwd, want_rdir, events),
                f'unexpected cwd={cwd:#x} rdir={rdir:#x} refs={self.events}')
        return dict(cwd=NAMES[cwd], rdir=NAMES[rdir], refs=self.events,
                    old_delta=-self.events.count('-old'),
                    new_delta=self.events.count('+new') - self.events.count('-new'))


def verify(baseline, candidate):
    old, new = Model(baseline), Model(candidate)
    require(old.info['callback_sha256'] != new.info['callback_sha256'],
            'identical checkdirs_callback instructions')
    cases = {}
    for case in CASES:
        pair = {}
        for label, model in (('baseline', old), ('candidate', new)):
            try:
                pair[label] = model.run(case, label == 'candidate')
            except (ValueError, UcError) as error:
                raise ValueError(f'{model.info["run"]} {case.name} {error}') from error
        if case.proc == USER:
            require(pair['baseline'] == pair['candidate'], 'ordinary process changed')
        cases[case.name] = pair
    return dict(profile='ios-27.0.1-24A446', scope='linked checkdirs_callback only',
                simulated=['process fields', 'rootvnode', 'locks', 'vnode_ref', 'vnode_rele'],
                device_access=False, baseline=old.info, candidate=new.info,
                passed=len(cases), cases=cases)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('baseline', type=Path, help='run with the original root reference bug')
    cli.add_argument('candidate', type=Path, help='run with the corrected kernel cwd')
    args = cli.parse_args()
    try:
        print(json.dumps(verify(args.baseline, args.candidate), indent=2))
    except (KeyError, OSError, ValueError, struct.error, UcError) as error:
        cli.error(str(error))
