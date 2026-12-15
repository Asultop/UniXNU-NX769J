# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare the Gen7 HWSCHED command just before its asynchronous HFI call."""
import ctypes as ct
from itertools import product


def check(m, lib):
    u32 = ct.c_uint32
    lib.gpu_dcvs.argtypes = [u32] * 4 + [ct.c_void_p]
    fn = 'gen7_hwsched_dcvs_set'
    dev, gmu, ddr = m.ram, m.ram+0x4000, m.ram+0x8000
    m.put(gmu+0x1228, 4, 8)  # HFI started in the model
    m.put(gmu+0x1340, 15)
    m.put(dev+0xa90, ddr, 8)
    m.put(dev+0xa98, 10)
    m.put(ddr+36, 16500000)
    fields = (u32 * 4)()
    sent = skipped = invalid = 0
    for level, bus, enabled, avg in product((*range(15), 255, 256, 0xffffffff),
                                            (*range(11), 255, 0xffffffff), (0, 1),
                                            (0, 1, 250, 32000, 65534, 65535, 65536, 65999, 66000, 66001, 0xffffffff)):
        rc = lib.gpu_dcvs(level, bus, enabled, avg, fields)
        m.put(dev+0x3800, enabled, 1)
        regs = dict(x0=gmu, x20=dev, x21=avg, x22=bus, x23=level)
        if level >= 14 and level != 255:
            m.run(fn, 0x43ca0, 0x43de0, **regs)
            m.equal((rc, bytes(fields)), (2, bytes(16)), 'invalid GPU level')
            invalid += 1
            continue
        m.run(fn, 0x43ca0, 0x43d14, **regs)
        m.run('gen7_bus_ab_quantize', 0x3b098, 0x3b0fc)
        skip = m.reg(23) and (m.reg(22) | m.reg(0)) == 0xffff00ff
        if skip:
            m.run(fn, 0x43d18, 0x43d30)
            m.equal((rc, bytes(fields)), (0, bytes(16)), 'unchanged GPU vote')
            skipped += 1
        else:
            m.run(fn, 0x43d18, 0x43d7c)
            m.equal((rc, m.reg(1), m.reg(2)), (1, m.stack+8, 16), 'DCVS request')
            m.equal(bytes(fields), bytes(m.u.mem_read(m.stack+8, 16)), (level, bus, enabled, avg))
            sent += 1
    print(f'KGSL: {sent} DCVS requests, {skipped} unchanged votes and {invalid} invalid levels')
