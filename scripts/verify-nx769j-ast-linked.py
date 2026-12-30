#!/usr/bin/env python3
"""Check the 24A446 arm64e local debug AST and its original propagation fallback.

Replay linked instructions on synthetic thread and CPU records. Model
preemption telemetry, the fallback interrupt API and urgent AST service.
This is a host check. It cannot reproduce a hardware stall or measure IRQ time.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import (Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_MEM_WRITE,
                     UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC)
from unicorn import arm64_const as arm


MACHO = runpy.run_path(str(Path(__file__).with_name('verify-nx769j-bo-prefix-linked.py')))
SLIDE = MACHO['SLIDE']
DEBUG, BSD, URGENT, QUANTUM = 0x800000, 0x80, 0x05, 0x02
DAIF, ENABLED = 0x3c0, 0x200
THREAD, OTHER, CPU, SECOND, STACK, RETURN = (0x110000, 0x112000, 0x114000, 0x116000, 0x11a000, 0x11b000)
INC, ACT, LOCAL = '_lck_rw_lock_count_inc', '_act_set_debug_assert', '_nx769j_debug_ast_local'
PIN, UNPIN = '__disable_preemption', '__enable_preemption'
SET, PROP, PENDING = '_ml_set_interrupts_enabled', '_ast_propagate', '_ast_pending'
MEASURE, URGENT_HANDLER = '__prepare_preemption_disable_measurement', '_ast_taken_kernel'
EXEC = (INC, ACT, LOCAL, PIN, UNPIN, PROP, PENDING, '_ast_peek', '_current_thread', '_kernel_preempt_check')
VM = '_vm_entry_lock_shared'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def load(root, expected):
    def record(name):
        return json.loads((root / (name + '.json')).read_bytes())

    meta, objects, unit = (record(k) for k in ('kernel', 'resident-objects', 'thread_act'))
    require(objects.get('ast_local') is True and 'ios-27.0.1-24A446' in objects['tree']
            and meta['hfs_mode'] == objects['hfs_mode'], 'wrong profile or local AST disabled')
    obj = digest((root / 'thread_act.o').read_bytes())
    require(obj == objects['objects']['thread_act'] == unit['sha256']
            and unit['cmd'].count('-DNX769J_AST_LOCAL=1') == 1
            and digest((root / 'release-src/osfmk/kern/thread_act.c').read_bytes()) == unit['source_sha256'],
            'thread_act object, source or flag mismatch')
    raw = (root / 'kernel.macho').read_bytes()
    sha = digest(raw)
    require(sha == meta['candidate_sha256'] and len(raw) == meta['candidate_bytes']
            and (expected is None or sha == expected), 'unexpected candidate')
    native = root / 'kernel.unstripped'
    require(native.read_bytes() == raw, 'different symbol image')
    listing = subprocess.check_output(['llvm-nm', '-n', '--defined-only', native], text=True)
    require(digest(native.read_bytes()) == sha, 'kernel changed during symbol lookup')
    base, text = MACHO['executable'](raw)
    names = set((*EXEC, VM, SET, MEASURE, URGENT_HANDLER))
    symbols, starts = {}, set()
    for line in listing.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) != 3 or len(parts[0]) != 16:
            continue
        pc = int(parts[0], 16) - SLIDE
        if base <= pc < base + len(text):
            starts.add(pc)
        if parts[2] in names:
            require(pc in starts and parts[2] not in symbols and not pc % 4,
                    'invalid or duplicate symbol ' + parts[2])
            symbols[parts[2]] = pc
    require(set(symbols) == names and len(set(symbols.values())) == len(names),
            'missing or aliased AST symbol ' + str(sorted(names - symbols.keys())))
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    dis.detail = True
    functions = {}
    for name in (*EXEC, VM):
        pc = symbols[name]
        stop = min(addr for addr in starts if addr > pc)
        require(pc < stop <= pc + 4096, 'unexpected extent of ' + name)
        code = list(dis.disasm(text[pc-base:stop-base], pc))
        require(len(code) * 4 == stop - pc, 'incomplete decode of ' + name)
        functions[name] = code
    return sha, obj, base, text, symbols, functions


def inspect(symbols, functions):
    def call(name, target):
        hits = [i.address for i in functions[name] if i.mnemonic == 'bl'
                and i.operands[0].imm == symbols[target]]
        require(len(hits) == 1, f'expected one linked call {name} -> {target}')
        return hits[0]

    def field(name, prefix):
        offsets = [i.operands[1].mem.disp for i in functions[name] if i.mnemonic == 'ldr'
                   and i.op_str.startswith(prefix) and '[x0, #' in i.op_str]
        require(len(offsets) == 1 and 0 < offsets[0] < 4096, 'unexpected field in ' + name)
        return offsets[0]

    def lse(name):
        # LDSET W (including its STSET alias), relaxed. Ignore only register fields.
        matches = [i.address for i in functions[name]
                   if int.from_bytes(i.bytes, 'little') & 0xffe0fc00 == 0xb8203000]
        require(len(matches) == 1, 'expected a single 32-bit LSE OR in ' + name)
        return matches[0]

    local = lse(LOCAL)
    require(call(LOCAL, PIN) < call(LOCAL, PENDING) < local < call(LOCAL, UNPIN),
            'CPU address or LSE outside the preemption pin')
    require(not any(i.mnemonic == 'msr' for i in functions[LOCAL]), 'local helper changes DAIF')
    require(lse(ACT) < call(ACT, LOCAL) < call(ACT, PROP), 'lost thread AST or fallback')
    ptrs = [i.operands[2].imm for i in functions[PENDING]
            if i.mnemonic == 'add' and i.op_str.startswith('x0, ') and '#' in i.op_str]
    require(len(ptrs) == 1 and 0 < ptrs[0] < 4096 and not ptrs[0] % 4, 'CPU AST word')
    offsets = dict(rwlock=field(INC, 'w'), ast=field(PROP, 'w'), cpu=field(PENDING, 'x'),
                   pending=ptrs[0], preempt=field(PIN, 'w'))
    return offsets, local, dict(vm_to_rw=call(VM, INC), rw_to_assert=call(INC, ACT),
                                local=call(ACT, LOCAL), lse=local, stock=call(ACT, PROP))


class Replay:
    def __init__(self, base, text, symbols, functions, offsets, lse):
        self.s, self.d, self.lse = symbols, offsets, lse
        self.allowed = {i.address for name in EXEC for i in functions[name]}
        self.u = u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        u.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
        u.mem_map(base, len(text), UC_PROT_READ | UC_PROT_EXEC)
        u.mem_write(base, text)
        u.mem_map(THREAD, RETURN - THREAD, UC_PROT_READ | UC_PROT_WRITE)
        u.mem_map(RETURN, 4096, UC_PROT_READ | UC_PROT_EXEC)
        u.hook_add(UC_HOOK_MEM_WRITE, self.write)
        self.blank = u.context_save()

    def word(self, ptr, value=None):
        if value is None:
            return int.from_bytes(self.u.mem_read(ptr, 4), 'little')
        self.u.mem_write(ptr, struct.pack('<I', value))

    def write(self, u, access, ptr, size, value, _):
        if STACK - 4096 <= ptr < ptr + size <= STACK:
            return
        d = self.d
        require(size == 4 and ptr in (THREAD+d['rwlock'], THREAD+d['ast'], THREAD+d['preempt'],
                                     self.cpu+d['pending']), 'unexpected kernel store')
        if ptr == self.cpu+d['pending']:
            self.stores.append(u.reg_read(arm.UC_ARM64_REG_PC))

    def case(self, label, entry=LOCAL, *, mask=ENABLED, count=1, flags=DEBUG, pending=QUANTUM,
             depth=0, foreign=False, migrate=False, irq='', mixed=False):
        d, s, u = self.d, self.s, self.u
        u.context_restore(self.blank)
        u.mem_write(THREAD, bytes(RETURN - THREAD))
        u.reg_write(arm.UC_ARM64_REG_PSTATE, 5 | mask)
        u.reg_write(arm.UC_ARM64_REG_TPIDR_EL1, THREAD)
        u.reg_write(arm.UC_ARM64_REG_SP, STACK)
        u.reg_write(arm.UC_ARM64_REG_LR, RETURN)
        x0 = arm.UC_ARM64_REG_X0
        u.reg_write(x0, OTHER if foreign else THREAD)
        for thread in (THREAD, OTHER):
            self.word(thread+d['rwlock'], count)
            self.word(thread+d['ast'], flags)
        self.word(THREAD+d['preempt'], depth)
        self.cpu, self.stores = CPU, []
        u.mem_write(THREAD+d['cpu'], struct.pack('<Q', CPU))
        self.word(CPU+d['pending'], pending)
        self.word(SECOND+d['pending'], BSD)
        pins, unpins, handled, fallback, urgent, invoked = 0, 0, 0, 0, 0, 0
        toggles = []
        pc = s[entry]
        for _ in range(320):
            if pc == RETURN:
                break
            state = u.reg_read(arm.UC_ARM64_REG_PSTATE)
            if pc == s[MEASURE]:
                # Model telemetry inactive. The linked outer pin already incremented.
                require(self.word(THREAD+d['preempt']) == 1, 'bad measurement entry')
                pc = u.reg_read(arm.UC_ARM64_REG_LR)
                continue
            if pc == s[SET]:
                on = u.reg_read(x0)
                require(on in (0, 1) and pins == unpins, 'bad fallback mask transition')
                toggles.append(on)
                u.reg_write(x0, int((state & DAIF) == ENABLED))
                u.reg_write(arm.UC_ARM64_REG_PSTATE, (state & ~DAIF) | (ENABLED if on else DAIF))
                pc = u.reg_read(arm.UC_ARM64_REG_LR)
                continue
            if pc == s[URGENT_HANDLER]:
                ptr = self.cpu+d['pending']
                require((state & DAIF) == DAIF and self.word(THREAD+d['preempt']) == 0
                        and self.word(ptr) & URGENT == URGENT, 'bad urgent dispatch')
                self.word(ptr, self.word(ptr) & ~URGENT)
                urgent += 1
                pc = u.reg_read(arm.UC_ARM64_REG_LR)
                continue
            require(pc in self.allowed, f'{label}: unexpected PC {hex(pc+SLIDE)}')
            if pc == s[LOCAL]:
                invoked += 1
            if pc == s[PIN]:
                pins += 1
                if migrate:
                    self.cpu = SECOND
                    u.mem_write(THREAD+d['cpu'], struct.pack('<Q', SECOND))
                if mixed:
                    self.word(THREAD+d['ast'], self.word(THREAD+d['ast']) | BSD)
            if pc == s[UNPIN]:
                unpins += 1
            if pc == s[PROP]:
                require((state & DAIF) == DAIF and u.reg_read(x0) == THREAD, 'bad original propagation')
                fallback += 1
            pointer = self.cpu+d['pending']
            if pc == self.lse:
                require((state & DAIF) == ENABLED and self.word(THREAD+d['preempt']) == depth + 1
                        and pins == unpins+1, 'LSE outside pinned IRQ-enabled window')
                if irq == 'before':
                    self.word(pointer, self.word(pointer) | URGENT)
                handled += 1
            u.emu_start(pc, 0, count=1)
            if pc == self.lse and irq == 'after':
                self.word(pointer, self.word(pointer) | URGENT)
            pc = u.reg_read(arm.UC_ARM64_REG_PC)
        else:
            raise ValueError('bounded execution failed ' + label)

        active = entry != INC or count == 0
        flags |= DEBUG if active and entry != LOCAL else 0
        invoked_expected = active and (entry == LOCAL or not pending & DEBUG)
        pin_expected = invoked_expected and mask == ENABLED
        if mixed and pin_expected:
            flags |= BSD
        count += int(entry == INC)
        fast = pin_expected and not foreign and count == 1 and flags == DEBUG
        stock = entry != LOCAL and invoked_expected and not fast
        require(invoked == int(invoked_expected) and pins == unpins == int(pin_expected)
                and handled == int(fast) and fallback == int(stock), 'wrong path ' + label)
        require(toggles == ([0, int(mask == ENABLED)] if stock else []), 'unbalanced spl ' + label)
        require(self.word(THREAD+d['preempt']) == depth and self.word(THREAD+d['ast']) == flags
                and self.word(THREAD+d['rwlock']) == count, 'thread state ' + label)
        require(u.reg_read(arm.UC_ARM64_REG_PSTATE) & DAIF == mask and
                u.reg_read(arm.UC_ARM64_REG_SP) == STACK, 'DAIF or stack imbalance ' + label)
        require(entry != LOCAL or u.reg_read(x0) == int(fast), 'bad helper result ' + label)
        require(urgent == int(bool(irq) and not depth), 'urgent AST service ' + label)
        after = (BSD if migrate else pending) | (DEBUG if fast else flags if stock else 0)
        if irq and depth:
            after |= URGENT
        require(self.word(self.cpu+d['pending']) == after and
                self.word((CPU if migrate else SECOND)+d['pending']) == (pending if migrate else BSD),
                'lost or misplaced pending bits ' + label)
        require(len(self.stores) == int(fast or stock) and (not fast or self.stores == [self.lse]),
                'non-atomic or duplicate CPU write ' + label)
        return 'local' if fast else 'stock' if stock else 'unchanged'


def verify(root, expected=None):
    sha, obj, base, text, symbols, functions = load(root, expected)
    offsets, lse, sites = inspect(symbols, functions)
    model = Replay(base, text, symbols, functions, offsets, lse)
    results = {}
    for n in range(16):
        label = f'daif_{n:x}'
        results[label] = model.case(label, mask=n << 6)
    for name, entry, args in (
            ('foreign', LOCAL, dict(foreign=True)), ('none', LOCAL, dict(flags=0)),
            ('mixed', LOCAL, dict(flags=DEBUG | BSD)), ('count0', LOCAL, dict(count=0)),
            ('count2', LOCAL, dict(count=2)), ('first', INC, dict(count=0, flags=0)),
            ('nested_lock', INC, dict(count=1, flags=0)), ('already', ACT, dict(pending=DEBUG | BSD)),
            ('mixed_fallback', ACT, dict(flags=BSD)), ('irq_off_fallback', ACT, dict(mask=DAIF)),
            ('count_fallback', ACT, dict(count=0)), ('late_bit', ACT, dict(mixed=True)),
            ('migrate_before_pin', ACT, dict(migrate=True, flags=0)),
            ('irq_before', ACT, dict(irq='before')), ('irq_after', ACT, dict(irq='after')),
            ('nested_urgent', ACT, dict(depth=2, irq='before'))):
        results[name] = model.case(name, entry, **args)
    return dict(kernel_sha256=sha, thread_act_sha256=obj, sites={k: hex(v+SLIDE) for k, v in sites.items()},
                offsets=offsets, cases=results, count=len(results), device_access=False,
                scope='linked arm64e, synthetic CPU state, modeled telemetry, fallback mask API and urgent service')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run', type=Path)
    cli.add_argument('--sha256', help='required candidate digest when supplied')
    args = cli.parse_args()
    try:
        print(json.dumps(verify(args.run, args.sha256), indent=2))
    except (OSError, KeyError, ValueError, UcError, struct.error, subprocess.CalledProcessError) as exc:
        cli.error(str(exc))
