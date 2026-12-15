# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare the 70901 ACD message and selected cold HWSCHED control requests."""
import ctypes as ct
import struct


def check(m, lib, levels):
    u32, ptr = ct.c_uint32, ct.c_void_p
    lib.gpu_acd.argtypes = [ptr, ptr]
    lib.gpu_control.argtypes = [u32, ptr]
    dev, gmu, desc = m.ram, m.ram+0x4000, m.ram+0x8000
    m.write(desc, m.data('adreno_gpu_core_gen7_9_1'))
    m.put(dev+0x1900, desc, 8)
    m.put(dev+0x95c, 14)
    out = (u32 * 69)()
    m.equal(lib.gpu_acd(None, out), 69, 'board ACD length')
    board = bytes(out)
    # One missing DT property, a dense sequence, each single active level
    # and an empty bin. No mailbox or register call is executed.
    rows = (u32 * 14)(*levels)
    tests = [rows, (u32 * 14)(*range(1, 15))]
    for i in range(14):
        one = (u32 * 14)()
        one[i] = 0xff001234 + i
        tests.append(one)
    for case, entries in enumerate(tests):
        m.write(gmu + 0x2f8, bytes(276))
        for i, entry in enumerate(entries):
            m.put(dev + 0x5d0 + 28*i, entry)
        m.run('gen7_gmu_acd_probe', 0x3b7e0, 0x3b894, x0=dev, x1=gmu)
        m.equal(lib.gpu_acd(entries, out), 69, 'ACD table length')
        m.equal(bytes(out), bytes(m.u.mem_read(gmu+0x2f8, 276)), f'ACD request {case}')
        if case == 0:
            m.equal(bytes(out), board, 'active ACD table vs board')
    for i in range(14):
        m.put(dev + 0x5d0 + 28*i, 0)
    m.run('gen7_gmu_acd_probe', 0x3b7e0, 0x3b8e8, x0=dev, x1=gmu)
    m.equal(lib.gpu_acd((u32*14)(), out), 0, 'ACD unavailable')

    def compare(index):
        m.equal((m.reg(0), m.reg(1), m.reg(3)), (dev, m.stack+8, 16), 'feature request arguments')
        m.equal(lib.gpu_control(index, out), 4, 'feature size')
        m.equal(tuple(out[:4]), struct.unpack('<4I', m.u.mem_read(m.stack+8, 16)), f'feature {index}')

    # Substitute to_gen7_gmu. Inspect the packet at the generic call site.
    acd = 'gen7_hfi_send_acd_feature_ctrl'
    m.put(dev+0x3181, 1, 1)
    m.run(acd, 0x405dc, 0x405f0, x19=dev, x0=gmu)
    m.run(acd, 0x405f4, 0x40638, x0=gmu)
    compare(0)
    m.run(acd, 0x4063c, 0x40678, x0=0)
    m.equal((m.reg(1), m.reg(2)), (gmu+0x2f8, 276), 'inline ACD transfer')
    m.run(acd, 0x40694, 0x406d8, x0=gmu)
    compare(1)
    m.run('gen7_init', 0x3541c, 0x35444, x0=dev, x10=0x8f0d180)
    bcl = 'gen7_hfi_send_bcl_feature_ctrl'
    m.put(dev+0x3185, 1, 1)
    m.run(bcl, 0x40344, 0x40354, x0=dev, x9=0x3185)
    m.run(bcl, 0x40358, 0x403a0, x0=gmu)
    compare(2)
    m.run('gen7_gmu_probe', 0x3b624, 0x3b638, x19=dev)
    m.put(gmu+0x434, m.reg(8))
    ifpc = 'gen7_hfi_send_ifpc_feature_ctrl'
    m.run(ifpc, 0x407d0, 0x407e4, x0=gmu, x19=dev)
    m.run(ifpc, 0x407e8, 0x40830, x0=gmu)
    compare(3)
    m.put(dev+0x18c0, 1 << 14, 8)
    startup = 'gen7_hwsched_hfi_start'
    def generic(index):
        m.run('gen7_hfi_send_feature_ctrl', 0x3fee0, 0x3ff20, x19=m.reg(1), x20=m.reg(2),
              x22=m.reg(3), x23=m.reg(0), x0=gmu)
        compare(index)

    for i, (name, start, stop) in enumerate(((startup, 0x477a4, 0x477b4), (startup, 0x477c0, 0x477d0),
                                             ('gen7_hfi_send_dms_feature_ctrl', 0x47aec, 0x47b10)), 4):
        m.run(name, start, stop, x19=dev, x0=gmu)
        generic(i)

    # The independent feature helper and cold HWSCHED use the same byte
    # as sysfs. Stop before each call, including the disabled fallthrough.
    lpac = 'gen7_hfi_send_lpac_feature_ctrl'
    for flag in (0, 1, 0x80):
        m.put(dev + 0x3187, flag, 1)
        m.run('_lpac_show', 0x5d354, 0x5d35c, x0=dev)
        m.equal(m.reg(0), flag, 'LPAC sysfs flag')
        m.run(lpac, 0x43e60, 0x43e78 if flag else 0x43e84, x0=dev)
        if flag:
            generic(7)
        else:
            m.equal(m.reg(0), 0, 'LPAC disabled')
        m.run(startup, 0x47560, 0x47570, x0=dev, x8=gmu)
        m.run(startup, 0x478ec, 0x47904 if flag else 0x47910)
        if flag:
            generic(7)
        else:
            m.equal(m.reg(8), 0, 'HWSCHED skipped LPAC')
    print('KGSL: 16 complete 276-byte ACD tables, empty bin, 8 controls and both LPAC branches')
    cp_init(m, lib, dev, gmu)


def cp_init(m, lib, dev, gmu):
    # KGSL allocates powerup_register_list in gen7_init. These synthetic GPU
    # addresses are data only. No page is mapped and no CP packet is sent.
    lib.gpu_cp_init.argtypes = [ct.c_bool, ct.c_bool, ct.c_bool, ct.c_uint64, ct.c_void_p]
    out = (ct.c_uint32 * 11)()
    m.put(dev + 0x31a0, gmu, 8)
    main = 'gen7_hwsched_cp_init'
    secondary = 'gen7_hwsched_lpac_cp_init'
    count = 0
    for lpac in (0, 1):
        m.put(dev + 0x3187, lpac, 1)
        for dms in (0, 1):
            m.put(dev + 0x3188, dms, 1)
            m.run('_dms_show', 0x5d3b8, 0x5d3c0, x0=dev)
            m.equal(m.reg(0), dms, 'DMS sysfs flag')
            for addr in (0x1000, 0xfffff000, 0x100000000, 0x1234567000):
                m.put(gmu + 0x18, addr, 8)
                for engine in (main, secondary):
                    second = engine == secondary
                    size = lib.gpu_cp_init(second, lpac, dms, addr, out)
                    if second:
                        m.run(engine, 0x486e4, 0x486ec, x0=dev, x8=gmu)
                        m.run(engine, 0x486f0, 0x48718 if lpac else 0x48834)
                        if not lpac:
                            m.equal(size, 0, 'disabled LPAC CP')
                            continue
                    else:
                        m.run(engine, 0x48550, 0x48574, x19=dev, x0=gmu)
                    m.run('gen7_cp_init_cmds', 0x351ec, 0x35250)
                    if second:
                        m.run(engine, 0x4871c, 0x48728)
                    else:
                        m.run(engine, 0x48578, 0x48584)
                    m.equal((m.reg(0), m.reg(1), m.reg(2)), (dev, m.stack + 12, size * 4), engine)
                    m.equal(bytes(out), bytes(m.u.mem_read(m.reg(1), m.reg(2))), engine + ' full request')
                    count += 1
    print(f'KGSL: {count} complete 44-byte main/LPAC CP requests, DMS on/off and 8 LPAC skips')
