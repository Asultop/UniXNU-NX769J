#!/usr/bin/env python3
"""Replay the 24A446 ticket deadline path from a linked arm64e kernel.

Pass a run directory containing kernel.macho, kernel.unstripped and kernel.json.
Unicorn executes the poll, policy selection, expiry callback and terminal
handoff. A modeled clock supplies the deadline and a synthetic release. Stop
at the original panic entry. No device access or claim about real scheduling.
"""
import argparse
from collections import Counter
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import struct

from unicorn import (Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                     UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC)
from unicorn.arm64_const import (UC_CPU_ARM64_MAX, UC_ARM64_REG_LR, UC_ARM64_REG_PC,
                                UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                                UC_ARM64_REG_X2, UC_ARM64_REG_X3)


SLIDE = 0xfffffff000000000
STACK, RETURN, STATE, OTHER = 0x100000, 0x102000, 0x103000, 0x104000
SP = STACK + 0x2000
POLL, HANDOFF, EXPIRE = '_hw_lck_ticket_contended', '_nx_pset_handoff', '_nx_pset_expired'
PANIC, COUNT, PSET = '_lck_ticket_timeout_panic', '_nx_pset_deadline_handoffs', '_pset_array_actual'
NORMAL, RAW, TERMINAL = '_lck_ticket_spin_policy', '_hw_lck_ticket_spin_policy', '_nx_pset_handoff_policy'
TIME, PPL, WAIT = '_hw_spin_compute_timeout', '_hw_spin_in_ppl', '_hw_spin_should_keep_spinning'
BASE, INFO = '_current_percpu_base', '_percpu_slot_lck_spinlock_to_info'
MISS, HELD = '___lck_grp_ticket_update_miss', '___lck_grp_ticket_update_held'
CALLS = (TIME, PPL, WAIT, BASE, MISS, HELD, PANIC)
NAMES = (POLL, HANDOFF, EXPIRE, COUNT, PSET, NORMAL, RAW, TERMINAL, INFO, '_TLockTimeOut', *CALLS)
TICKS = 12000
REGS = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def image(raw):
    """Collect the executable, globals and defined section symbols from this exact Mach-O."""
    magic, cpu, subtype, kind, count, size = struct.unpack_from('<6I', raw)
    require((magic, cpu, subtype & 0xffffff, kind) == (0xfeedfacf, 0x100000c, 2, 2),
            'expected arm64e kernel')
    pos, end = 32, 32 + size
    require(end <= len(raw) and count <= size//8, 'load command bounds')
    segments, table = {}, None
    for _ in range(count):
        cmd, n = struct.unpack_from('<II', raw, pos)
        require(8 <= n <= end-pos and n % 8 == 0, 'load command size')
        if cmd == 0x19:
            name = raw[pos+8:pos+24].rstrip(b'\0').decode('ascii')
            if name in ('__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST'):
                address, span, off, length = struct.unpack_from('<4Q', raw, pos+24)
                address -= SLIDE
                require(n >= 72 and name not in segments and 0 < length <= span and off+length <= len(raw)
                        and 0x7000000 <= address < address+span <= 0x9000000 and not (address | span) & 4095,
                        'unexpected segment '+name)
                segments[name] = (address, span, raw[off:off+length])
        if cmd == 2:
            require(not table and n == 24, 'symbol command')
            table = struct.unpack_from('<4I', raw, pos+8)
        pos += n
    require(pos == end and len(segments) == 4 and table, 'missing linked segments or symbols')
    off, count, strings, size = table
    require(off+16*count <= len(raw) and strings+size <= len(raw), 'symbol table bounds')
    names = {s.encode(): s for s in NAMES}
    symbols, addresses = {}, []
    base, _, text = segments['__TEXT_EXEC']
    for k, flags, section, _, addr in struct.iter_unpack('<IBBHQ', raw[off:off+16*count]):
        if flags & 0xe0 or flags & 0xe != 0xe or not section:
            continue
        addr -= SLIDE
        if base <= addr < base+len(text):
            addresses.append(addr)
        end = raw.find(b'\0', strings+k, strings+size)
        require(end >= 0, 'bad symbol name')
        name = names.get(raw[strings+k:end])
        if name:
            require(name not in symbols, 'duplicate '+name)
            symbols[name] = addr
    missing = set(NAMES)-symbols.keys()
    require(not missing, 'missing '+', '.join(sorted(missing)))
    require(len(set(symbols.values())) == len(symbols), 'aliased replay symbols')
    require(all(base <= symbols[n] < base+len(text) for n in (*CALLS, POLL, HANDOFF, EXPIRE)),
            'non-executable code symbol')
    ranges = {}
    for name in (POLL, HANDOFF, EXPIRE):
        start = symbols[name]
        stop = min((a for a in addresses if a > start), default=0)
        require(0 < stop-start <= 4096, 'invalid function extent '+name)
        ranges[name] = (start, stop)
    return segments, symbols, ranges


@dataclass(frozen=True)
class Ticket:
    current: int = 0x76
    next: int = 0x79
    reserved: int = 0x76
    owner: int = 0
    kind: int = 0x44
    flags: int = 0x144
    start: int = 2155015812
    now: int = 2155028605

    def word(self):
        return self.flags | (self.current << 16) | (self.next << 24)

    def state(self):
        return struct.pack('<5Q', self.start, self.now, self.start+TICKS, 0, 0)


# The diagnostics record the presence of an owner. Use a synthetic nonzero
# CTID for R336. The release just before the last observation is modeled.
R345 = Ticket()
R336 = Ticket(0x4d, 0x50, 0x4e, 1, start=2194522176, now=2194534179)


class Model:
    def __init__(self, raw):
        segments, self.s, self.bounds = image(raw)
        self.cpu = u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        u.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        for name, (address, span, data) in segments.items():
            perm = UC_PROT_READ
            if name == '__DATA':
                perm |= UC_PROT_WRITE
            if name == '__TEXT_EXEC':
                perm |= UC_PROT_EXEC
            u.mem_map(address, span, perm)
            u.mem_write(address, data)
        u.mem_map(STACK, 0x6000)
        self.ticket = self.s[PSET]+0x80
        self.extra = self.s[INFO]+0x1c
        self.calls = {self.s[k]: k for k in CALLS}
        self.sha = hashlib.sha256(raw).hexdigest()
        self.function_hashes = {n: hashlib.sha256(u.mem_read(a, b-a)).hexdigest()
                                for n, (a, b) in self.bounds.items()}
        # Check the original timeout and the arm64e chained rebase targets.
        # We execute the callback at its symbol, leaving kernel data untouched.
        base = segments['__TEXT'][0]
        for policy, handler in ((NORMAL, PANIC), (TERMINAL, EXPIRE)):
            timeout, shift, offset, op = struct.unpack('<QHH4xQ', u.mem_read(self.s[policy]+8, 24))
            require(not shift and offset == 8 and
                    timeout & 0xffffffff in (self.s['_TLockTimeOut'], self.s['_TLockTimeOut']-base),
                    'ticket timeout or lock offset changed')
            require(op >> 62 == 2 and (op & 0xffffffff)+base == self.s[handler], 'wrong timeout callback')
        self.acquire = self.opcode(HANDOFF, 0xb8bfc000, 0xfffffc00)  # LDAPR Wt,[Xn]
        self.barrier = self.opcode(POLL, 0xd50339bf)  # DMB ISHLD
        self.wait = self.opcode(POLL, 0xd503205f)  # WFE
        u.hook_add(UC_HOOK_CODE, self.instruction)
        u.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def opcode(self, name, pattern, mask=0xffffffff):
        lo, hi = self.bounds[name]
        matches = [pc for pc in range(lo, hi, 4)
                   if int.from_bytes(self.cpu.mem_read(pc, 4), 'little') & mask == pattern]
        require(len(matches) == 1, f'unexpected {name} instruction {pattern:#x}')
        return matches[0]

    def write(self, cpu, access, addr, size, value, _):
        if STACK <= addr < addr+size <= SP:
            return
        require((addr, size) in ((self.s[COUNT], 8), (self.extra, 4)), 'unexpected write outside stack')
        self.writes.append((addr, value))

    def publish(self, word, owner):
        self.cpu.mem_write(self.lock, struct.pack('<II', word, owner))

    def instruction(self, u, pc, size, _):
        case, seen = self.case, self.seen
        if pc == self.wait:
            # Resume after one modeled event. The ticket poll and its loop
            # counter are the real linked instructions.
            seen['waits'] += 1
            u.reg_write(UC_ARM64_REG_PC, pc+4)
            return
        if pc == self.acquire:
            seen['acquire'] += 1
        if pc == self.barrier:
            seen['barrier'] += 1
        if pc == self.s[HANDOFF]:
            seen['handoff'] += 1
            x0, x1, x2, x3 = (u.reg_read(r) for r in REGS)
            require((x0, x1, x2) == (self.lock, case.reserved, self.timeout)
                    and u.mem_read(x3, 40) == case.state(), 'changed terminal observation arguments')
        if pc == self.s[EXPIRE]:
            seen['expired'] += 1
        if any(a <= pc < b for a, b in self.bounds.values()):
            return
        name = self.calls.get(pc)
        require(name is not None, f'unexpected branch at {pc:#x}')
        seen[name] += 1
        x0, x1, x2, x3 = (u.reg_read(r) for r in REGS)
        if name == PANIC:
            require((x0, x1) == (self.ticket, self.timeout) and u.mem_read(x2, 40) == case.state(),
                    'panic did not receive the original lock, timeout and 40-byte state')
            self.outcome = 'panic'
            u.emu_stop()
            return
        result = 0
        if name == TIME:
            require(x0 == self.policy, 'timeout computed from a substituted policy')
            result = self.timeout
        elif name == PPL:
            require(x0 == self.timeout, 'wrong PPL timeout')
            result = int(self.ppl)
        elif name == WAIT:
            require(x0 == self.lock and x2 == self.timeout and seen[name] <= 2, 'unexpected deadline check')
            if self.exclude:
                require(x1 == self.policy, 'ineligible caller changed policy')
                self.outcome = 'original_policy'
                u.emu_stop()
                return
            require(x1 == self.s[TERMINAL] and STACK <= x3 <= SP-40, 'wrong handoff policy or state')
            initial = struct.pack('<5Q', case.start, 0, case.start+TICKS, 0, 0)
            if seen[name] == 1:
                require(u.mem_read(x3, 40) == bytes(40), 'stale initial state')
                u.mem_write(x3, initial)
                if self.early:
                    self.publish(case.word(), case.owner)
                result = 1
            else:
                require(u.mem_read(x3, 40) == initial, 'deadline was reset during polling')
                u.mem_write(x3, case.state())
                self.publish(case.word(), case.owner)
                # Dispatch the checked callback instead of emulating the
                # kernel clock and interrupt accounting inside hw_spin_*.
                for reg, value in zip(REGS, (self.ticket, x2, x3)):
                    u.reg_write(reg, value)
                u.reg_write(UC_ARM64_REG_PC, self.s[EXPIRE])
                return
        else:
            require(name in (BASE, MISS, HELD), 'unexpected boundary')
        u.reg_write(UC_ARM64_REG_X0, result)
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    def run(self, case, expected, *, direct=False, other=False, validate=False, raw=False,
            ppl=False, early=False, immediate=False, initial_count=17):
        u = self.cpu
        self.case, self.early, self.ppl = case, early, ppl
        self.timeout = TICKS << 1  # 24A446 tracks the interruptible bit
        self.exclude = not direct and (other or validate or raw or ppl)
        self.policy = self.s[RAW if raw else NORMAL]
        self.lock = OTHER if other else self.ticket+8
        self.writes, self.seen, self.outcome = [], Counter(), None
        u.mem_write(STATE, case.state())
        u.mem_write(self.s[COUNT], struct.pack('<Q', initial_count))
        u.mem_write(self.extra, b'\xff'*4)
        u.mem_write(self.ticket, bytes(16))
        u.mem_write(self.ticket+3, bytes([case.kind]))
        if immediate or direct:
            self.publish(case.word(), case.owner)
        else:
            prior = replace(case, current=(case.reserved-1) & 255, owner=1)
            self.publish(prior.word(), prior.owner)
        args = (self.lock, case.reserved, self.timeout, STATE) if direct else (
            self.lock, case.reserved | (int(validate) << 8), self.policy, 0)
        for reg, value in zip(REGS, args):
            u.reg_write(reg, value)
        u.reg_write(UC_ARM64_REG_LR, RETURN)
        u.reg_write(UC_ARM64_REG_SP, SP)
        u.emu_start(self.s[HANDOFF if direct else POLL], RETURN, count=5000)
        if not self.outcome:
            require(u.reg_read(UC_ARM64_REG_PC) == RETURN and u.reg_read(UC_ARM64_REG_SP) == SP,
                    'incomplete or unbalanced return')
            require(u.reg_read(UC_ARM64_REG_X0) == (case.word() if direct else 1), 'wrong acquisition result')
            self.outcome = 'handoff' if self.seen['handoff'] else 'normal'
        require(self.outcome == expected, f'{case}: expected {expected}, got {self.outcome}')
        s = self.seen
        step = int(expected == 'handoff')
        taken = int(expected in ('panic', 'handoff'))
        require(s['handoff'] == s['acquire'] == taken and s[PANIC] == (expected == 'panic'),
                'terminal check or panic count')
        require(s['expired'] == (taken and not direct), 'unexpected expiry count')
        require(s[TIME] == int(not direct), 'timeout recomputed')
        require(s['barrier'] == s[MISS] == s[HELD] == (not direct and expected in ('normal', 'handoff')),
                'incorrect acquisition accounting or missing acquire barrier')
        polls = 0 if direct or immediate else 1 if early or self.exclude else 2
        require(s[WAIT] == polls and s['waits'] == 100*polls, 'poll batch or deadline count mismatch')
        if not self.exclude:
            require(u.mem_read(self.lock, 8) == struct.pack('<II', case.word(), case.owner), 'lock modified')
        after = (initial_count+step) & ((1 << 64)-1)
        require(int.from_bytes(u.mem_read(self.s[COUNT], 8), 'little') == after, 'wrong handoff counter')
        expected_writes = [(self.extra, case.reserved)] if polls and not ppl else []
        if step:
            expected_writes.append((self.s[COUNT], after))
        require(self.writes == expected_writes, f'unexpected bookkeeping writes {self.writes}')
        return dict(result=expected, waits=s['waits'], terminal_reads=s['acquire'], counter_delta=step)


def observation(ticket):
    return dict(cticket=hex(ticket.current), nticket=hex(ticket.next), waiting_for=hex(ticket.reserved),
                owner_present=bool(ticket.owner), elapsed_ticks=ticket.now-ticket.start, timeout_ticks=TICKS)


def verify(raw):
    m = Model(raw)
    cases = {}
    for name, case, result, options in (
            ('R345-at-deadline', R345, 'handoff', {}),
            ('R336-other-ticket', R336, 'panic', {}),
            ('R336-owner-cleared', replace(R336, owner=0), 'panic', {}),
            ('same-ticket-live-owner', replace(R345, owner=0xffffffff), 'panic', {}),
            ('other-lock', R345, 'original_policy', dict(other=True)),
            ('other-lock-direct', R345, 'panic', dict(direct=True, other=True)),
            ('hardware-policy', R345, 'original_policy', dict(raw=True)),
            ('validate', R345, 'original_policy', dict(validate=True)),
            ('PPL', R345, 'original_policy', dict(ppl=True)),
            ('before-expiry', R345, 'normal', dict(early=True)),
            ('already-serving', R345, 'normal', dict(immediate=True)),
            ('bad-ticket-class', replace(R345, kind=0), 'panic', {}),
            ('bad-hardware-class', replace(R345, flags=0x145), 'panic', {}),
            ('not-valid', replace(R345, flags=0x44), 'panic', {}),
            ('paravirtual', replace(R345, flags=0x344), 'panic', {}),
            ('zero-depth', replace(R345, next=0x76), 'panic', {}),
            ('depth-one', replace(R345, next=0x77), 'handoff', {}),
            ('depth-eight', replace(R345, next=0x7e), 'handoff', {}),
            ('depth-nine', replace(R345, next=0x7f), 'panic', {}),
            ('wrap-at-255', Ticket(255, 0, 255), 'handoff', {}),
            ('wrap-to-depth-eight', Ticket(252, 4, 252), 'handoff', {}),
            ('wrap-to-depth-nine', Ticket(252, 5, 252), 'panic', {}),
            ('counter-wrap', R345, 'handoff', dict(initial_count=(1 << 64)-1))):
        cases[name] = m.run(case, result, **options)
    sweep = Counter()
    # Every possible current/next byte pair, including the wrap at 255.
    for current in range(256):
        for depth in range(256):
            result = 'handoff' if 1 <= depth <= 8 else 'panic'
            m.run(Ticket(current, (current+depth) & 255, current), result, direct=True)
            sweep[result] += 1
    for reserved in range(256):
        result = 'handoff' if reserved == R345.current else 'panic'
        m.run(replace(R345, reserved=reserved), result, direct=True)
        sweep[result] += 1
    return dict(profile='ios-27.0.1-24A446', kernel_sha256=m.sha, functions=m.function_hashes,
                observations=dict(R345=observation(R345), R336=observation(R336)),
                device_access=False, scope='linked poll, expiry callback and terminal ticket check',
                simulated=['clock and policy dispatch', 'release between polls', 'PPL', 'WFE event',
                           'per-CPU base', 'group counters', 'panic boundary'],
                cases=cases, direct_sweep=dict(sweep), passed=len(cases)+sum(sweep.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    run = parser.parse_args().run
    raw = (run/'kernel.macho').read_bytes()
    receipt = json.loads((run/'kernel.json').read_bytes())
    digest = hashlib.sha256(raw).hexdigest()
    require(receipt['native_sha256'] == receipt['candidate_sha256'] == digest and
            receipt['candidate_bytes'] == len(raw) and (run/'kernel.unstripped').read_bytes() == raw,
            'kernel image, symbols and receipt disagree')
    staged = run/'candidate/kernel.macho'
    if staged.exists():
        require(staged.read_bytes() == raw, 'packaged kernel differs from run')
    print(json.dumps(verify(raw), indent=2))


if __name__ == '__main__':
    main()
