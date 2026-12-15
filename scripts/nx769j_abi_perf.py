# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay KGSL ARC votes and the 70900 HFI GPU performance table format."""
import ctypes as ct
import struct


def check(m, lib, levels):
    lib.gpu_perf.argtypes = [ct.c_uint32] + [ct.c_void_p] * 4
    gmu, gpu, cmd = m.ram + 0x4000, m.ram + 0x6000, m.ram + 0x8000
    gfx, cx, mx = (m.ram + x for x in (0x9000, 0x9100, 0x9200))
    fn = 'gen7_build_rpmh_tables'
    perf = 'gen7_hfi_send_gpu_perf_table'
    version = 0x20060001
    fields = (ct.c_uint32 * 58)()
    system = [0, 16, 64, 128, 192, 256, 320, 384, 416, 480]
    graphics = [0, 52, 56, 60, 64, 80, 128, 144, 192, 224, 256, 320, 384, 416, 432]
    m.put(gpu + 0x95c, len(levels))
    for i, (hz, corner, *_) in enumerate(levels):
        row = gpu + 0x5c0 + 28 * i
        m.put(row, hz)
        m.put(row + 20, 0xffffffff)  # No qcom,cx-level in the active bin.
        m.put(row + 24, corner)
    for i, value in enumerate((260000000, 625000000, 64, 128)):
        m.put(gmu + 0x438 + 4 * i, value)
    # Exercise exact and rounded-up GFX/MX votes. Keep the final level above all demands.
    for case in range(3):
        rails = []
        for addr, arc in ((gfx, graphics), (cx, system), (mx, system)):
            values = arc.copy()
            if case == 1 and addr == gfx:
                values[1] += 1
            if case == 2 and addr == mx:
                values[4] -= 1
            data = (ct.c_uint16 * len(values))(*values)
            m.write(addr, bytes(data))
            rails.append(data)
        m.write(cmd, bytes(800))
        m.put(gmu + 0x10, version)
        m.run(fn, 0x4fcb0, 0x4fe1c, x19=gpu, x21=mx, x22=cx, x23=gmu, x25=10, x27=10)
        m.run(fn, 0x4fe20, 0x50034, budget=8192, x0=gmu, x20=gfx, x24=15, x29=m.stack+0xd0)
        m.equal((m.read(gmu + 0x1340), m.read(gmu + 0x1344)), (15, 3), 'KGSL row counts')
        # Substitute the two relocated .bss pointers and the two memcpy calls.
        m.run(perf, 0x408d8, 0x40980, x0=gmu, x8=cmd)
        m.run(perf, 0x40988, 0x409a8, x8=cmd+8)
        m.write(m.reg(0), bytes(m.u.mem_read(m.reg(1), m.reg(2))))
        m.run(perf, 0x409ac, 0x409c4)
        m.run(perf, 0x409cc, 0x409f8, x21=cmd)
        m.write(m.reg(0), bytes(m.u.mem_read(m.reg(1), m.reg(2))))
        m.run(perf, 0x409fc, 0x40a44)
        m.equal((m.reg(1), m.reg(2)), (cmd, 232), 'inline command span')
        m.equal(lib.gpu_perf(version, *rails, fields), 58, 'performance table length')
        m.equal(list(fields), list(struct.unpack('<58I', m.u.mem_read(cmd, 232))), f'ARC votes {case}')
    m.put(gmu + 0x10, version - 1)
    m.put(cmd, 0)
    m.run(perf, 0x408d8, 0x40a50, x0=gmu, x8=cmd)
    m.equal(lib.gpu_perf(version - 1, *rails, fields), 0, 'unsupported legacy format')
    print('KGSL: 3 complete 232-byte performance tables, 15 GPU + 3 GMU rows and legacy split')
