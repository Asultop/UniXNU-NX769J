#!/usr/bin/env python3
"""Execute linked ARM64 16 GiB storage code against an in-memory SCSI target.

Use a saved physical-profile run with its unstripped kernel and linked symbol
list. The BSD/lock, copy, DMA slot and SCSI boundaries are simulated. No
controller, external filesystem, device connection or boot is involved.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_LR, UC_ARM64_REG_PC,
                                UC_ARM64_REG_SP, UC_CPU_ARM64_MAX)

# Keep ADRP/branch displacements intact at lower emulated addresses.
SLIDE = 0xfffffff000000000
IMAGE = 0x07000000
IMAGE_BYTES = 0x01100000
STACK, SOURCE, STAGE, DMA = 0x3f0000, 0x200000, 0x300000, 0x380000
REGS, BUFFER, RETURN = 0x110000, 0x120000, 0x150000
FIRST, END = 119807744, 124002048
SYNC = '_nx769j_owner_synchronize'
STATE = '_nx769j_ufs_shutdown_state'
DRAIN = '_nx769j_ufs_drain'
STOP = '_nx769j_resident_disk_stop'
SHENG_UFS_OLD = '8f7ea0f20edef952a62233275c2e1ac659f281e2'
SHENG_UFS_MAIN = '31f953f472bc6c06a0483585583283a7fb3ff2ce'
SHENG_UFS_ARCHIVE = 'ufs/libShengUfs.a'
ALIGNED_MARKER = b'NX769J HFSX 16GiB admitted first=%llu end=%llu aligned=1\n'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def text_segment(raw):
    require(raw[:4] == b'\xcf\xfa\xed\xfe', 'expected a 64-bit Mach-O kernel')
    at = 32
    for _ in range(struct.unpack_from('<I', raw, 16)[0]):
        command, size = struct.unpack_from('<II', raw, at)
        require(8 <= size <= len(raw)-at, 'invalid load command')
        if command == 0x19 and raw[at+8:at+24].rstrip(b'\0') == b'__TEXT_EXEC':
            va, _, off, count = struct.unpack_from('<4Q', raw, at+24)
            require(off+count <= len(raw) and IMAGE <= va-SLIDE < va-SLIDE+count <= IMAGE+IMAGE_BYTES,
                    'unexpected executable mapping')
            return va-SLIDE, raw[off:off+count]
        at += size
    raise ValueError('no executable text')


class Model:
    def __init__(self, run, sheng_ufs_archive=None):
        kernel = (run/'candidate/kernel.macho').read_bytes()
        self.sha = hashlib.sha256(kernel).hexdigest()
        link = json.loads((run/'logs/link.json').read_bytes())
        require(link['kernel'] == self.sha and link['hfs_blocks'] == 4194304 and
                link['mode'] == 'persistent-16g' and link['shadow'] is False, 'expected physical 16 GiB link')
        base, code = text_segment(kernel)
        other, linked = text_segment((run/'kernel.unstripped').read_bytes())
        require(base == other, 'text base mismatch')
        symbols = {}
        for line in (run/'logs/linked.list').read_text().splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) == 3 and parts[0].startswith('fffffff00'):
                symbols[parts[2]] = int(parts[0], 16)-SLIDE
        self.sym = symbols
        require('_nx769j_hfs_16g_active' in symbols and '_nx769j_hfs_shadow_active' not in symbols,
                'mixed HFSX transport')
        # With paired root reads Clang can inline hostScsiDir into the
        # ordinary HFSX path. In that layout observe both halves separately.
        self.split = not any('::hostScsiDir(' in key for key in symbols)
        self.revision = link.get('sheng_ufs_revision')
        self.archive_sha = None
        self.aligned = ALIGNED_MARKER in kernel
        self.deadlines = (1_000_000, 2_000_000)
        new_issue = False
        if self.split:
            self.issue = self.find('::hostScsiIssue(')
            self.await_io = self.find('::hostScsiAwait(')
            signature, = (name for name in symbols if '::hostScsiIssue(' in name)
            new_issue = signature.endswith('UfsPrd const*, unsigned int, void const*, bool)')
        else:
            self.scsi = self.find('::hostScsiDir(')
        # The mainline issue ABI adds a quarantine flag. Its ordinary
        # READ(10) and FUA WRITE(10) deadlines changed together. Paired
        # root reads use a different caller and are outside this replay.
        if self.revision == SHENG_UFS_MAIN:
            require(self.split and new_issue, 'unexpected mainline ShengUfs issue ABI')
            archive = sheng_ufs_archive or run/SHENG_UFS_ARCHIVE
            raw = archive.read_bytes()
            self.archive_sha = hashlib.sha256(raw).hexdigest()
            require(raw.startswith(b'!<arch>\n') and
                    link.get('archives', {}).get(SHENG_UFS_ARCHIVE) == self.archive_sha,
                    'mainline ShengUfs archive differs from the link record')
            require(self.aligned == (ALIGNED_MARKER in raw), 'HFSX copy mode differs between kernel and archive')
            require(all(name.encode()+b'\0' in raw and name in symbols for name in
                        ('_nx769j_hfs_16g_active', '_nx769j_resident_ufs_read_pair',
                         '_nx769j_owner_transfer_bytes', SYNC, DRAIN)) and
                    b'_nx769j_hfs_shadow_active\0' not in raw,
                    'unexpected mainline ShengUfs transport')
            self.deadlines = (10_000_000, 15_000_000)
        else:
            require(self.revision in (None, SHENG_UFS_OLD) and not new_issue and sheng_ufs_archive is None
                    and not self.aligned,
                    'unrecognized ShengUfs revision or missing mainline evidence')
        self.pending = None
        self.final_fence = b'NX769J UFS FINAL fence=1 ' in kernel
        stop_path = (STOP, STATE, '_nx769j_owner_hfs_blocks') if self.final_fence else ()
        transport = (self.issue, self.await_io) if self.archive_sha else ()
        for key in ('_disk_strategy','_nx769j_owner_transfer_bytes',SYNC,DRAIN,*transport,
                    self.find('::hostRead4k('),self.find('::hostWrite4k('),*stop_path):
            start = key if isinstance(key,int) else self.sym[key]
            stop = min(a for a in symbols.values() if a > start)
            require(base <= start < stop <= base+len(code) and
                    code[start-base:stop-base] == linked[start-base:stop-base], 'linked text mismatch')
        self.cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.cpu.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        self.cpu.mem_map(IMAGE, IMAGE_BYTES)
        self.cpu.mem_write(base, code)
        self.cpu.mem_map(0x100000, 0x300000)
        self.reads, self.writes, self.media, self.buf = [], [], {}, {}
        self.fail = 0
        for name in ('_buf_map','_buf_unmap','_buf_setresid','_buf_seterror','_buf_biodone',
                     '_buf_count','_buf_flags','_buf_blkno','_buf_device','_lck_mtx_lock',
                     '_lck_mtx_unlock','_memcpy','_bzero','_IOLog'):
            self.intercept(self.sym[name], name)
        self.intercept(self.find('::hostSlotTake('), 'slot')
        if self.split:
            self.intercept(self.issue, 'issue')
            self.intercept(self.await_io, 'await')
        else:
            self.intercept(self.scsi, 'scsi')
        if self.final_fence:
            self.intercept(self.sym['_printf'], '_printf')
        self.reset()

    def find(self, token):
        matches = [a for s,a in self.sym.items() if token in s]
        require(len(matches) == 1, 'ambiguous compiled symbol '+token)
        return matches[0]

    def store(self, address, value, size=4):
        self.cpu.mem_write(address, value.to_bytes(size,'little'))

    def load(self, address, size=4):
        return int.from_bytes(self.cpu.mem_read(address,size),'little')

    def reset(self):
        require(self.pending is None, 'uncollected command on reset')
        # Model the runtime state following admission of the physical HFSX view.
        self.store(self.sym['nxHostOnline'],1,1)
        self.store(self.find('::gHost (.8)'),1,1)
        self.store(self.find('::gHost (.9)'),0,1)
        self.store(self.find('::gHost (.2)'),REGS,8)
        self.store(self.sym['nxPolicy (.0)'],3997952,8)
        self.store(self.sym['nxPolicy (.2)'],0)
        for i,x in zip(range(3,7),(1,1,0,1)):
            self.store(self.sym[f'nxPolicy (.{i})'],x,1)
        self.store(self.sym['nxStage'],STAGE,8)
        self.store(self.find('::gOutstanding'),0)
        self.store(REGS+0x58,0)
        self.store(REGS+0x20,0)
        for name in ('gStoreOpen','gStoreFirst','gStoreBlocks'):
            self.store(self.find('::'+name),1,1)
        self.store(self.find('::gZeroCopy'),0,1)
        self.store(self.sym['_owner_mode'],3)
        self.store(self.sym['_disk_bytes']+16,16<<30,8)
        self.store(self.sym['_logical']+8,512)
        self.store(self.sym['_disk_major'],1)
        page = self.sym['_nx769j_resident_page']
        self.store(page+40,8388608,8)
        self.store(page+52,2)
        self.store(page+384,0)
        self.fail = 0
        if self.final_fence:
            self.store(self.sym['_disk_stopped'],0,1)
            self.fences = []
        if STATE in self.sym:
            self.store(self.sym['nxShutdownState'],0x0b)
            require(self.call(STATE)==0x0b, 'physical admission snapshot')

    def intercept(self, pc, name):
        self.cpu.hook_add(UC_HOOK_CODE,self.boundary,name,pc,pc)

    def reg(self, index):
        return self.cpu.reg_read(UC_ARM64_REG_X0 + index)

    def boundary(self, cpu, pc, size, name):
        a,b,c = (self.reg(i) for i in range(3))
        result = 0
        if name == '_printf':
            require(self.buf.get('locked'), 'final fence outside disk lock')
            sp = cpu.reg_read(UC_ARM64_REG_SP)
            self.fences.append((self.load(sp), self.load(sp+8)))
        elif name == '_memcpy':
            require(c <= 131072, 'oversized staging copy')
            self.buf.setdefault('copies', []).append((a, b, c))
            cpu.mem_write(a,bytes(cpu.mem_read(b,c)))
            result = a
        elif name == '_bzero':
            require(b <= 131072, 'oversized clear')
            cpu.mem_write(a,bytes(b))
        elif name == 'slot':
            self.store(a,0,1)
            self.store(self.reg(8)+32,DMA,8)
        elif name == 'scsi':
            result = self.transfer(*self.command())
        elif name == 'issue':
            require(self.pending is None, 'overlapping physical Data commands')
            cmd = self.command()
            timeout = self.reg(6)
            require(timeout == self.deadlines[int(cmd[0])], 'unexpected SCSI deadline')
            deadline = 0x100000000 + timeout
            self.store(self.reg(7),deadline,8)
            self.pending = a, self.reg(4), self.reg(5), deadline, cmd
        elif name == 'await':
            require(self.pending is not None, 'completion without issue')
            slot, direction, length, deadline, cmd = self.pending
            require(self.buf['locked'] and a==slot and b==0 and c==length and
                    self.reg(3)==deadline and self.reg(5)==0 and self.reg(6)==direction and
                    self.load(a+32,8)==DMA, 'mismatched staged SCSI completion')
            self.pending = None
            result = self.transfer(*cmd)
            self.store(self.reg(4),0xffff if result else 0)
        elif name == '_buf_map':
            self.store(b,SOURCE,8)
        elif name == '_buf_setresid':
            self.buf['resid'] = b
        elif name == '_buf_seterror':
            self.buf['error'] = b
        elif name == '_buf_biodone':
            self.buf['done'] = self.buf.get('done',0)+1
        elif name in ('_lck_mtx_lock','_lck_mtx_unlock'):
            lock = name == '_lck_mtx_lock'
            require(self.pending is None, 'Data lock changed with a command pending')
            require(bool(self.buf.get('locked')) != lock, 'lock ordering')
            self.buf['locked'] = lock
        else:
            result = self.buf.get(name,0)
        cpu.reg_write(UC_ARM64_REG_X0,result)
        cpu.reg_write(UC_ARM64_REG_PC,cpu.reg_read(UC_ARM64_REG_LR))

    def command(self):
        raw = bytes(self.cpu.mem_read(self.reg(2),10))
        lba = int.from_bytes(raw[2:6],'big')
        n = int.from_bytes(raw[7:9],'big')
        write = raw[0] == 0x2a
        require(self.buf['locked'] and self.reg(1)==0 and self.reg(3)==10 and
                self.reg(4)==(1 if write else 2) and self.reg(5)==4096*n, 'SCSI call ABI')
        require(0<n<=32 and FIRST<=lba and lba+n<=END and self.load(self.reg(0)+32,8)==DMA,
                'SCSI granularity or address')
        require(raw[:2]==(b'\x2a\x08' if write else b'\x28\x00') and not raw[6] and not raw[9],
                'CDB opcode, FUA or control bits')
        return write, lba, n

    def transfer(self, write, lba, n):
        if write:
            require(self.load(self.sym['nxPolicy (.1)'],8)==lba and self.load(self.sym['nxPolicy (.2)'])==n,
                    'CDB differs from active write grant')
            self.writes.append((lba,n))
            if self.fail == len(self.writes):
                return 5
            for i in range(n):
                self.media[lba+i]=bytes(self.cpu.mem_read(DMA+i*4096,4096))
        else:
            self.reads.append((lba,n))
            for i in range(n):
                self.cpu.mem_write(DMA+i*4096,self.media.get(lba+i,b'\x39'*4096))
        return 0

    def call(self, name, *args):
        for i, value in enumerate(args):
            self.cpu.reg_write(UC_ARM64_REG_X0+i,value)
        self.cpu.reg_write(UC_ARM64_REG_SP,STACK)
        self.cpu.reg_write(UC_ARM64_REG_LR,RETURN)
        self.cpu.emu_start(self.sym[name],RETURN,count=100000)
        require(self.cpu.reg_read(UC_ARM64_REG_PC)==RETURN,'instruction limit')
        return self.reg(0)

    def io(self, offset, n, write):
        require(offset%512==0 and n<=262144,'fixture request')
        self.buf = dict(_buf_count=n,_buf_blkno=offset//512,_buf_device=2,_buf_flags=0 if write else 1)
        self.call('_disk_strategy',BUFFER)
        require(self.buf['done']==1 and not self.buf.get('locked') and self.pending is None,
                'incomplete BSD strategy')
        return self.buf.get('error',0),self.buf['resid']


def verify_stop(m):
    """Run BSD stop as well as the transport-only drain tested below."""
    results = {}
    for name, expected, log in (
            ('no_writes',0xe0b,[]), ('already_synced',0x1e5b,[]),
            ('unsynced',0x1e5b,[(1,0)]), ('late_write',0x1e5b,[(1,0)]),
            ('failed_write',0x2e3b,[]), ('fatal',0x2f9b,[(0,1)]),
            ('outstanding',0x229b,[(0,1)]), ('doorbell',0x229b,[(0,1)])):
        m.reset()
        if name == 'failed_write':
            m.fail = len(m.writes)+1
            require(m.io(0,4096,True)==(5,4096),'missing write error')
        elif name != 'no_writes':
            require(m.io(0,4096,True)==(0,0),'initial write failed')
        if name in ('already_synced','late_write'):
            require(m.call(SYNC)==1,'explicit synchronization failed')
        if name == 'late_write':
            require(m.io(4096,4096,True)==(0,0) and m.call(STATE)==0x1b,
                    'new write did not invalidate the previous fence')
        fault = {'fatal':REGS+0x20, 'doorbell':REGS+0x58, 'outstanding':m.find('::gOutstanding')}
        if name in fault:
            m.store(fault[name],0x71880)
        before = len(m.reads),len(m.writes)
        drained = int(bool(expected&0x400))
        for _ in range(2):
            require(m.call(STOP)==drained and m.call(STATE)==expected and m.fences==log and
                    not m.buf.get('locked'), 'final fence or drain mismatch for '+name)
            m.store(REGS+0x58,drained)
            m.store(m.find('::gOutstanding'),0)
        require((len(m.reads),len(m.writes))==before,'stop issued a media command')
        results[name] = hex(expected)
    return results


def verify_copy_path(m):
    """Observe the linked BSD mapping, nxStage and private slot data copies."""
    m.reset()
    offset = 7 << 30
    n = 33 * 4096
    data = bytes(i % 251 for i in range(n))
    m.cpu.mem_write(SOURCE, data)
    write, read = [], []
    for at, length in ((0, 131072), (131072, 4096)):
        if m.aligned:
            write.append((DMA, SOURCE + at, length))
            read.append((SOURCE + at, DMA, length))
        else:
            write.extend(((STAGE, SOURCE + at, length), (DMA, STAGE, length)))
            read.extend(((STAGE, DMA, length), (SOURCE + at, STAGE, length)))
    require(m.io(offset, n, True) == (0, 0) and m.buf.get('copies') == write,
            'unexpected aligned WRITE(10) copy path')
    m.cpu.mem_write(SOURCE, bytes(n))
    require(m.io(offset, n, False) == (0, 0) and m.buf.get('copies') == read and
            m.cpu.mem_read(SOURCE, n) == data, 'unexpected aligned READ(10) copy path')

    # A partial sector at each end still needs the original read-modify-write.
    m.cpu.mem_write(SOURCE, b'\x54' * 4096)
    partial = [(STAGE, DMA, 8192), (STAGE + 512, SOURCE, 4096), (DMA, STAGE, 8192)]
    require(m.io(offset + 512, 4096, True) == (0, 0) and m.buf.get('copies') == partial,
            'unaligned write bypassed staging')
    first = FIRST + offset // 4096
    require(m.media[first] + m.media[first + 1] == data[:512] + b'\x54' * 4096 + data[4608:8192],
            'unaligned write damaged adjacent bytes')
    return dict(enabled=m.aligned, bytes_each_way=n, read_copies=len(read), write_copies=len(write),
                partial_write_copies=len(partial))


def verify(run, require_final=False, sheng_ufs_archive=None, require_aligned=False):
    m = Model(run, sheng_ufs_archive)
    require(m.final_fence or not require_final, 'missing final fence in linked BSD stop')
    require(m.aligned or not require_aligned, 'missing aligned physical HFSX transport')
    rows = []
    for gib in (4,8,12,16):
        n = 131584 if gib<16 else 512
        offset = (gib<<30)-512
        data = bytes((k*23+gib)%251 for k in range(n))
        m.cpu.mem_write(SOURCE,data)
        index = len(m.writes)
        require(m.io(offset,n,True)==(0,0) and m.call(SYNC)==1,'write or fence failed')
        m.cpu.mem_write(SOURCE,bytes(n))
        require(m.io(offset,n,False)==(0,0) and bytes(m.cpu.mem_read(SOURCE,n))==data,'readback mismatch')
        first = FIRST+offset//4096
        expected = [(first,32),(first+32,1)] if gib<16 else [(first,1)]
        require(m.writes[index:]==expected and m.media[first][:3584]==b'\x39'*3584,'wrong CDB or RMW prefix')
        rows.append(dict(gib=gib,writes=m.writes[index:]))
    for gib in (4,8,12,16):
        require(m.io((gib<<30)-512,512,False)==(0,0) and
                bytes(m.cpu.mem_read(SOURCE,512))==bytes((k*23+gib)%251 for k in range(512)),
                'offsets with the same low 32 bits aliased')
    count = len(m.reads)+len(m.writes)
    for off,n in (((16<<30)-512,513),(16<<30,1),(16<<30,512),((2**63-1)*512,1024)):
        for write in (False,True):
            require(m.io(off,n,write)==(22,n),'out-of-range transfer accepted')
    require(len(m.reads)+len(m.writes)==count,'rejected transfer issued a command')
    status = {}
    def drain(key,expected):
        require(m.call(DRAIN)==expected,'drain return changed')
        if STATE in m.sym:
            bits = m.call(STATE)
            require(bool(bits&0x1000)==(key=='healthy') and bits&0x200 and bool(bits&0x400)==bool(expected),
                    'shutdown flags')
            require(bits&0xf==0xb and bool(bits&0x20)==(key=='write_failure') and
                    bool(bits&0x40)==(key=='healthy') and bool(bits&0x80)==(key!='healthy') and
                    bool(bits&0x100)==(key=='fatal') and bool(bits&0x800)==bool(expected),
                    'health and mode flags')
            status[key]=hex(bits)
    drain('healthy',1)
    for label,address in [('doorbell',REGS+0x58),('fatal',REGS+0x20),('pending',m.find('::gOutstanding'))]:
        m.reset()
        m.store(address,0x71880)
        require(m.call(SYNC)==0 and m.io(0,4096,True)==(5,4096),'synchronization did not fail closed')
        drain(label,int(label=='fatal'))
    m.reset()
    m.fail=len(m.writes)+2
    require(m.io(8<<30,131072+4096,True)==(5,4096) and m.call(SYNC)==0 and
            m.io(0,4096,False)==(5,4096),'short-write residual or failure latch')
    drain('write_failure',1)
    report = dict(kernel_sha256=m.sha,device_access=False,scope='linked instructions with simulated SCSI',
                scsi_boundary='issue-await' if m.split else 'combined',
                simulated=['admitted state','BSD buffer API','lock primitives','memory copy',
                           'DMA slot','controller registers','SCSI target','logging'],
                boundaries=rows,rejected=8,write_fua=True,shutdown=status or None,
                final_stop=verify_stop(m) if m.final_fence else None)
    if m.archive_sha:
        report.update(sheng_ufs_revision=m.revision, sheng_ufs_archive_sha256=m.archive_sha,
                      data_deadline_us=dict(read=m.deadlines[0], write_fua=m.deadlines[1]))
        copies = verify_copy_path(m)
        if m.aligned:
            report['hfs_aligned'] = copies
    return report


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run',type=Path,help='saved 16 GiB run containing candidate and logs')
    cli.add_argument('--require-final-fence',action='store_true',
                     help='reject older runs without the final HFSX fence')
    cli.add_argument('--require-aligned',action='store_true',
                     help='require one private DMA slot copy per aligned physical HFSX command')
    cli.add_argument('--sheng-ufs-archive',type=Path,
                     help='physical archive named in the mainline link record')
    args=cli.parse_args()
    print(json.dumps(verify(args.run,args.require_final_fence,args.sheng_ufs_archive,args.require_aligned),indent=2))
