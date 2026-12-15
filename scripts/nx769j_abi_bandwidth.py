# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare both RPMh voter matrices and their complete HFI packet with Gen7."""
import ctypes as ct
import struct


def check(m, lib):
    # KGSL has two static functions with the same name. The Gen7 call at
    # .text+50084 resolves to 505c0, the other implementation is for A6xx.
    fn = 'build_rpmh_bw_votes@505c0'
    m.equal(m.symbols[fn], ('.text', 0x505c0, 0x368), 'Gen7 voter')
    build = 'gen7_build_rpmh_tables'
    core = m.data('adreno_gpu_core_gen7_9_1')
    dev, gmu = m.ram + 0x3000, m.ram + 0x5000
    gpu, ddr, cnoc = m.ram+0x7000, m.ram+0x8000, m.ram+0x9000
    m.write(dev, core)
    m.put(gpu+0x1900, dev, 8)
    m.put(gpu+0xa90, ddr+0x100, 8)
    m.put(gpu+0xa98, 10)
    m.run(build, 0x5003c, 0x50084, x0=gmu, x19=gpu)
    m.equal((m.reg(1), m.reg(2), m.reg(3), m.reg(4), m.reg(5)),
            (3, ddr+0x100, 10, 4, 6), 'Gen7 ACV mask and threshold')
    # The .data objects supply divisors and the fixed-vote flag. CMD-DB
    # supplies the address and aux bytes, also checked in both AOP images.
    routes = [(0x50004, 4200000, 64, 1), (0x50000, 4200000, 16, 0),
              (0x50068, 1, 0, 12), (0x50030, 140000, 4, 5)]
    ddr_rates = [0, 2136718, 3000000, 6074218, 6671875, 8171875, 10687500, 12449218, 14398437, 16500000]
    for ptr, rates, start, count, mask, threshold in ((ddr, ddr_rates, 0, 3, 4, 6), (cnoc, [0, 100], 3, 1, 0, 0)):
        m.write(ptr, bytes(0x900))
        first = ptr + 0x200
        for i in range(count):
            addr, unit, width, vcd = routes[start+i]
            at = 0xa660 + 24 * (start+i)
            record = bytearray(m.initialized[at:at+24])
            struct.pack_into('<IHB', record, 16, unit, width, vcd)  # Preserve KGSL's flag at 23.
            m.write(first + 24*i, bytes(record))
            m.put(ptr+0x300+4*i, addr)
        m.write(ptr+0x100, struct.pack(f'<{len(rates)}I', *rates))
        m.put(ptr+4, count)
        m.put(ptr+8, ptr+0x300, 8)
        m.put(ptr+16, len(rates))
        m.put(ptr+24, ptr+0x400, 8)
        m.put(m.stack+0xc, count-1)
        m.put(m.stack+0x10, ptr+0x100, 8)
        m.put(m.stack+0x30-0x14, threshold)
        m.run(fn, 0x506c4, 0x507ac, x19=ptr, x21=len(rates), x23=count, x24=first,
              x26=count, x28=mask, x29=m.stack+0x30)
        for row in range(len(rates)):
            # Supply a successful allocation, stop before the next allocation or cleanup.
            stop = 0x508e8 if row == len(rates)-1 else 0x507ac
            m.run(fn, 0x507b8, stop, x0=ptr+0x500+row*32)
    m.write(gmu+0x78, bytes(640))
    m.run(build, 0x50154, 0x504d8, x20=cnoc, x21=ddr, x22=gmu, budget=4096)
    m.run('gen7_hwsched_hfi_start', 0x4774c, 0x47758, x20=gmu)
    m.equal((m.reg(1), m.reg(2)), (gmu+0x78, 640), 'bandwidth command span')
    fields = (ct.c_uint32 * 160)()
    lib.gpu_bus.argtypes = [ct.c_void_p]
    m.equal(lib.gpu_bus(fields), 160, 'bandwidth words')
    for i, word in enumerate(fields):
        m.equal(word, m.read(gmu+0x78+4*i), f'bandwidth word {i}')
    print('KGSL: 640-byte HFI bandwidth table, 10 DDR rows, 2 CNOC rows and ACV transition')
