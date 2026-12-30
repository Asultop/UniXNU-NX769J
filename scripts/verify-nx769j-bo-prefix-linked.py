#!/usr/bin/env python3
"""Check the linked 24A446 arm64e BO prefix path without touching a device.

Uses the R350 compiler layout. Replay the original instructions on synthetic
state. Model external calls and stop at the first page zero-fill call. This
does not run the allocator, IOKit virtual methods, GPU or pressure handling.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn import arm64_const as arm


SLIDE = 0xfffffff000000000
BO, PREFIX, PAGES = 82 << 20, 64 << 20, 16384
OUT, DESC, REF, OBJECT, THREAD, TASK, LIST, PAGE, SP = (
    0x110000, 0x120000, 0x124000, 0x130000, 0x140000, 0x150000, 0x160000, 0x180000, 0x1e0000)
ALLOC = 'IOBufferMemoryDescriptor::inTaskWithOptions(task*, unsigned int, unsigned long, unsigned long)'
PREP = 'NativeAdrenoMemory::prepareSystem(unsigned long, bool, NativeAdrenoSystemPages*)'
FALLBACK = 'NativeAdrenoMemory::allocateSystem(unsigned long, unsigned int, unsigned long, bool, NativeAdrenoSystemPages*)'
SYS = 'systemDescriptor(unsigned long, bool, unsigned long long*, unsigned long long*, unsigned char*)'
WIRE = 'IOGeneralMemoryDescriptor::wireVirtual(unsigned int)'
WRAP, CLAIM = '_nx769j_bo_prepare_prefix_path', '_nx769j_bo_claim_prefix'
PRESENTER = '_nx769j_is_current_presenter'
VM, REQUEST = '_vm_object_iopl_request', '_memory_object_iopl_request'
GATE, PID, COMPOSITOR = ('(anonymous namespace)::' + n for n in ('nxBoWire', 'presenterPid', 'compositor'))
WALK = 'nx769j_bo_walk_mode()::enabled'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def address(pc):
    return hex(pc + SLIDE)


def executable(raw):
    magic, arch, sub, kind, count, size = struct.unpack_from('<6I', raw)
    require((magic, arch, sub & 0xffffff, kind) == (0xfeedfacf, 0x100000c, 2, 2), 'expected arm64e executable')
    pos, end, found = 32, 32 + size, []
    require(end <= len(raw) and count <= size//8, 'bad command bounds')
    for _ in range(count):
        cmd, n = struct.unpack_from('<II', raw, pos)
        require(8 <= n <= end - pos and not n % 8, 'bad command size')
        if cmd == 25 and raw[pos+8:pos+24].rstrip(b'\0') == b'__TEXT_EXEC':
            va, span, off, length = struct.unpack_from('<4Q', raw, pos+24)
            require(n >= 72 and 0 < length <= span and off+length <= len(raw)
                    and 0x7000000 <= va-SLIDE < va-SLIDE+span <= 0x9000000
                    and not (va | length) & 4095, 'unexpected executable range')
            found.append((va-SLIDE, raw[off:off+length]))
        pos += n
    require(pos == end and len(found) == 1, 'expected one executable segment')
    return found[0]


class Linked:
    def __init__(self, root, expected):
        def record(path):
            return json.loads((root/path).read_bytes())

        meta, objects, gpu = (record(f) for f in ('kernel.json', 'resident-objects.json', 'gpu/gpu-build.json'))
        require(meta['hfs_mode'] == objects['hfs_mode'] == 'persistent-16g'
                and all(r['bo_prefix'] is True and r['orderly_edl'] is True for r in (gpu, objects))
                and gpu['target'] == 'arm64e-apple-ios27.0', 'wrong profile or missing BO prefix')
        for unit, suffix in (('IOMemoryDescriptor', '.cpo'), ('vm_pageout', '.o')):
            receipt = record(unit+'.json')
            require(digest((root/(unit+suffix)).read_bytes()) == objects['objects'][unit] == receipt['sha256']
                    and '-DNX769J_GPU_BO_PREFIX=1' in receipt['cmd'], 'wrong object or flags for '+unit)
        for header in ('Nx769jBoPrefix.inc', 'Nx769jBoWire.inc'):
            require(objects['bo_headers'][header] == digest((Path(__file__).resolve().parents[1] /
                    'package/gpu'/header).read_bytes()), 'reviewed header changed: '+header)
        image = (root/'kernel.macho').read_bytes()
        native = root/'kernel.unstripped'
        self.sha = digest(image)
        require(len(image) == meta['candidate_bytes'] and self.sha == meta['candidate_sha256']
                and native.read_bytes() == image and (not expected or self.sha == expected), 'kernel mismatch')
        self.base, self.text = executable(image)
        self.s, duplicates = {}, set()
        listing = subprocess.check_output(['llvm-nm', '-n', '-C', '--defined-only', native], text=True)
        require(digest(native.read_bytes()) == self.sha, 'kernel changed during symbol lookup')
        for line in listing.splitlines():
            fields = line.split(maxsplit=2)
            if len(fields) == 3 and len(fields[0]) == 16:
                if fields[2] in self.s:
                    duplicates.add(fields[2])
                self.s[fields[2]] = int(fields[0], 16) - SLIDE
        for name in (SYS, PREP, FALLBACK, WIRE, WRAP, CLAIM, PRESENTER, ALLOC, VM, REQUEST, PID, COMPOSITOR,
                     GATE, WALK, '_PAGE_SHIFT_CONST', '_vm_page_free_count', '_vm_page_free_target'):
            require(name in self.s and name not in duplicates, 'missing or ambiguous symbol '+name)
        require('_nx769j_bo_prepare_prefix' not in self.s, 'obsolete single-argument wrapper')
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.cs.detail = True
        self.ends = sorted(set(v for v in self.s.values() if self.base <= v < self.base+len(self.text)))
        self.calls = {self.s[k]: [] for k in (CLAIM, WRAP, PREP, SYS)}
        for i, (w,) in enumerate(struct.iter_unpack('<I', self.text)):
            if w & 0x7c000000 == 0x14000000:
                delta = ((w & 0x3ffffff) ^ 0x2000000) - 0x2000000
                target = self.base + 4*(i+delta)
                if target in self.calls:
                    require(w >> 26 == 0x25, 'unexpected tail branch')
                    self.calls[target].append(self.base + 4*i)

    def function(self, name):
        start = self.s[name]
        end = next((a for a in self.ends if a > start), 0)
        require(self.base <= start < end <= start+65536, 'unexpected function bounds '+name)
        code = list(self.cs.disasm(self.text[start-self.base:end-self.base], start))
        require(len(code)*4 == end-start, 'incomplete decode '+name)
        return code

    def branch(self, caller, target):
        return [ins.address for ins in self.function(caller) if
                ins.mnemonic == 'bl' and ins.operands[0].imm == self.s[target]]


class Replay:
    """Run bounded instruction slices. All addresses outside executable text are fixtures."""
    def __init__(self, k):
        self.k, self.s = k, k.s
        self.u = u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        u.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
        u.mem_map(k.base, len(k.text), UC_PROT_READ | UC_PROT_EXEC)
        u.mem_write(k.base, k.text)
        u.mem_map(0x100000, 0x100000, UC_PROT_READ | UC_PROT_WRITE)
        globals_ = (PID, COMPOSITOR, GATE, WALK, SYS+'::contigKiB', SYS+'::failedBytes', SYS+'::backoff',
                    '_kernel_task', '___stack_chk_guard', '_PAGE_SHIFT_CONST',
                    '_vm_page_free_count', '_vm_page_free_target')
        for base in {k.s[key] & ~4095 for key in globals_}:
            u.mem_map(base, 4096, UC_PROT_READ | UC_PROT_WRITE)
        self.stubs = {}

    def put(self, dst, value, fmt='Q'):
        self.u.mem_write(dst, struct.pack('<'+fmt, value))

    def get(self, src, fmt='Q'):
        return struct.unpack('<'+fmt, self.u.mem_read(src, struct.calcsize('<'+fmt)))[0]

    def reg(self, i, value=None):
        key = getattr(arm, 'UC_ARM64_REG_X'+str(i))
        if value is None:
            return self.u.reg_read(key)
        self.u.reg_write(key, value)

    def reset(self):
        self.u.reg_write(arm.UC_ARM64_REG_SP, SP)
        self.u.mem_write(SP-0x1000, bytes(0x2000))
        for i in range(31):
            self.reg(i, 0)
        self.stubs = {self.s['_current_thread']: THREAD}

    def run(self, start, stops):
        pc = start
        for _ in range(600):
            if pc in stops:
                return pc
            if pc in self.stubs:
                self.reg(0, self.stubs[pc])
                pc = self.reg(30)
                continue
            require(self.k.base <= pc < self.k.base+len(self.k.text), 'unexpected PC '+address(pc))
            self.u.emu_start(pc, 0, count=1)
            pc = self.u.reg_read(arm.UC_ARM64_REG_PC)
        raise ValueError('instruction bound exceeded at '+address(pc))

    def gpu(self):
        k, s = self.k, self.s
        call, = k.branch(SYS, WRAP)
        normal, = k.branch(FALLBACK, SYS)
        first, = k.branch(PREP, SYS)
        require(k.calls[s[WRAP]] == [call] and sorted(k.calls[s[SYS]]) == sorted([first, normal])
                and len(k.calls[s[PREP]]) == 1, 'unexpected GPU call graph')
        presenter, = k.branch(SYS, PRESENTER)
        branch, = (i for i in k.function(SYS) if i.address == presenter+4)
        require(branch.mnemonic == 'cbz' and presenter < call, 'presenter bypass')
        stock = branch.operands[-1].imm
        # Model the successful registration name check. Require the retained task
        # to reach the real compare-and-swap before PID publication.
        self.reset()
        self.stubs.update({s['_proc_selfname']: 0, s['_strcmp']: 0, s['_current_task']: TASK, s['_proc_selfpid']: 87})
        self.run(s['_nx769j_display_client_opened'], {s['_task_reference_grp']})
        require(self.reg(0) == TASK and not self.get(s[COMPOSITOR]), 'task published before retention')
        self.run(self.reg(30), {s['_IOLog']})
        require(self.get(s[COMPOSITOR]) == TASK and self.get(s[PID], 'I') == 87, 'missing presenter registration')
        self.put(s[SYS+'::backoff'], 1)
        tests = [
            ('ok', BO, 0, 1, 87, TASK), ('pid', BO, 0, 1, 88, TASK),
            ('reused_pid', BO, 0, 1, 87, TASK+8), ('no_task', BO, 0, 1, 87, 0),
            ('wc', BO, 1, 1, 87, TASK), ('size', BO-4096, 0, 1, 87, TASK),
            ('disabled', BO, 0, 0, 87, TASK), ('measurement', BO, 0, 2, 87, TASK),
            ('zero_pid', BO, 0, 1, 0, TASK), ('locked_fallback', BO, 0, 1, 87, TASK)]
        for label, size, wc, walk, pid, task in tests:
            self.reset()
            self.put(s[PID], 0 if not pid else 87, 'I')
            self.put(s[WALK], walk, 'I')
            self.stubs.update({s['_current_task']:task, s['_proc_selfpid']:pid, s['_mach_absolute_time']:1})
            self.reg(0, size)
            self.reg(1, wc)
            self.reg(2, OUT)
            start = s[PREP]
            if label == 'locked_fallback':
                self.reg(19, size)
                self.reg(20, wc)
                self.reg(4, OUT+0x51)
                start = normal-20
            self.run(start, {s[ALLOC]})
            require((self.reg(0), self.reg(2), self.reg(3)) == (0, size, 4096), 'unexpected descriptor inputs')
            self.reg(0, DESC)
            end = self.run(self.reg(30), {s[WRAP], stock})
            require(end == (s[WRAP] if label == 'ok' else stock), 'GPU gate: '+label)
            if label == 'ok':
                require((self.reg(0), self.reg(1), self.reg(30)) == (DESC, OUT+0x51, call+4), 'bad wirePath ABI')
        return dict(caller=address(call), presenter=address(presenter), wire_path_offset=0x51,
                    cases=[row[0] for row in tests])

    def wire(self):
        # Compiler-local layout, starting after the UPL size cap and offset computation.
        call, stock = self.k.branch(WIRE, REQUEST)
        armed = call-0x130
        self.reset()
        fp, ref = SP+0x180, REF
        for i, val in {8:PAGES, 9:ref, 10:BO, 14:PREFIX, 19:DESC, 21:PREFIX,
                       25:ref+16, 26:BO, 27:LIST, 29:fp}.items():
            self.reg(i, val)
        self.put(self.s['_kernel_task'], TASK)
        self.put(DESC+0x70, TASK)
        self.put(DESC+0x20, 0x400)
        self.put(DESC+0x50, BO)
        self.put(ref+12, 1, 'I')
        self.put(ref+16, 0x166000)
        self.put(fp-0x60, 0x1400)
        owner = self.s[GATE]
        self.put(owner, THREAD)
        self.put(owner+8, DESC)
        self.run(armed, {self.s[REQUEST]})
        triple = tuple(self.reg(i) for i in (3, 4, 5))
        require(self.reg(30) == call+4 and triple == (fp-0x90, LIST, fp-0x98)
                and struct.unpack('<3Q', self.u.mem_read(owner+16, 24)) == triple
                and self.get(owner+41, 'B') == 1, 'IOKit did not arm the exact UPL arguments')
        self.run(call+4, {call+12})
        require(not any(self.u.mem_read(owner+16, 24)), 'armed pointers retained on return')
        return dict(armed_call=address(call), stock_call=address(stock))

    def vm(self):
        k, s = self.k, self.s
        claim, = k.branch(VM, CLAIM)
        require(k.calls[s[CLAIM]] == [claim], 'unexpected claim caller')
        code = k.function(VM)
        index, = (i for i, ins in enumerate(code) if ins.mnemonic == 'mov' and ins.op_str == 'w8, #0x4000000')
        require(code[index-1].mnemonic == 'b.ne', 'page shift gate changed')
        entry, stock = code[index-6].address, code[index-1].operands[0].imm
        grab, insert, zero = (s['_vm_page_'+n] for n in ('grab_options', 'insert_internal', 'zero_fill'))
        owner, slot, count = s[GATE], OUT+0x100, OUT+0x200
        tests = ('ok', 'tail', 'offset', 'byte_offset', 'size', 'original_size', 'object', 'pages',
                 'page_shift', 'flags', 'low_free', 'high_target', 'copy', 'shadow', 'pager',
                 'resident', 'wired', 'cache', 'thread', 'slot', 'list', 'count', 'duplicate')
        for label in tests:
            self.reset()
            self.u.mem_write(OBJECT, bytes(256))
            self.put(OBJECT+0x18, BO-4096 if label == 'object' else BO)
            self.put(OBJECT+0x7c, 0x239000, 'I')
            self.put(OBJECT+0xae, 0 if label == 'cache' else 2, 'B')
            offsets = dict(copy=0x38, shadow=0x48, pager=0x50, resident=0x2c, wired=0x30)
            if label in offsets:
                self.put(OBJECT+offsets[label], 1, 'I')
            self.put(s['_PAGE_SHIFT_CONST'], 14 if label == 'page_shift' else 12, 'I')
            self.put(s['_vm_page_free_count'], 21992-(label == 'low_free'), 'I')
            self.put(s['_vm_page_free_target'], 0xffffffff if label == 'high_target' else 1000, 'I')
            self.put(count, PAGES-(label == 'pages'), 'I')
            offset = {'tail':PREFIX, 'offset':4096, 'byte_offset':1}.get(label, 0)
            size = {'tail':BO-PREFIX, 'size':PREFIX-4096}.get(label, PREFIX)
            flags = 0x1400 | (0x40000000 if label == 'flags' else 0)
            for i, val in {19:OBJECT, 20:flags, 21:offset & ~4095, 22:offset, 23:OBJECT+0x60, 24:count,
                           25:1, 27:flags, 28:size, 29:SP+0x1e0}.items():
                self.reg(i, val)
            for off, val in ((0xd8,slot), (0xe0,count), (0xe8,size), (0xf0,size-(label == 'original_size')),
                             (0xa8,LIST), (0xb0,1), (0xc4,size>>12)):
                self.put(SP+off, val)
            self.put(SP+0xd4, 7, 'I')
            self.u.mem_write(owner, struct.pack('<6Q', THREAD+(label == 'thread'), DESC, slot+(label == 'slot'),
                             LIST+(label == 'list'), count+(label == 'count'), 256+(label == 'duplicate')))
            self.stubs[s['lck_rw_assert(lck_rw_s*, unsigned int)']] = 0
            end = self.run(entry, {stock, grab})
            require(end == (grab if label == 'ok' else stock), 'VM gate: '+label)
            if label == 'ok':
                require(self.get(owner+40, 'B') == 1 and self.reg(22) == PAGES-1, 'bad claim or prefix count')
                self.reg(0, PAGE)
                self.stubs[s['_vm_page_wakeup_done']] = 0
                self.run(self.reg(30), {insert})
                require([self.reg(i) for i in range(5)] == [PAGE, OBJECT, 0, 7, 4], 'unexpected first insertion')
                self.run(self.reg(30), {zero})
                require(self.reg(0) == PAGE, 'zero fill not reached for the first page')
        return dict(entry=address(entry), claim=address(claim), cases=tests, first_zero_fill=address(zero))


def verify(root, expected=None):
    kernel = Linked(root, expected)
    check = Replay(kernel)
    return dict(kernel_sha256=kernel.sha, gpu=check.gpu(), iokit=check.wire(), vm=check.vm(),
                scope='linked instruction slices with synthetic inputs and modeled external calls',
                device_access=False)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run', type=Path, help='R350 WSL run with the final linked kernel and object receipts')
    cli.add_argument('--sha256', help='require this exact candidate SHA-256')
    args = cli.parse_args()
    try:
        print(json.dumps(verify(args.run, args.sha256), indent=2))
    except (ValueError, KeyError, OSError, UcError, struct.error, subprocess.CalledProcessError) as exc:
        cli.error(str(exc))
