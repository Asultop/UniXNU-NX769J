# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare the EPSS register layout and Android policy calls before each I/O helper."""
import ctypes as ct
from itertools import product
import struct


def check(m, lib):
    u32 = ct.c_uint32
    lib.epss_registers.argtypes = [u32, u32, u32, ct.c_void_p]
    fields = (u32 * 7)()
    policy, driver, desc, lut, clock = (m.ram + x for x in (0, 0x800, 0x1000, 0x2000, 0x3000))
    base = 0x17d92000  # Deliberately unmapped. Stop before readl/writel.
    soc = m.data('epss_soc_data')
    m.write(desc, soc)
    m.put(driver, base, 8)
    m.put(driver + 0x18, desc, 8)
    m.put(policy + 0x2b8, driver, 8)
    m.put(policy + 0x190, lut, 8)
    m.put(clock, 19200000, 8)
    m.put(m.stack + 0x30, driver, 8)
    m.equal(soc[0x27], 0, 'EPSS has no separate perf lock')
    m.equal(lib.epss_registers(0, 1, 0, fields), 1, 'single voter')
    m.equal(tuple(fields[:3]), struct.unpack_from('<3I', soc, 4), 'state, control and LUT')
    m.equal(fields[4], struct.unpack_from('<I', soc, 0x1c)[0], 'perf state')
    fn = 'qcom_cpufreq_hw_cpu_init'
    m.run(fn, 0xad0, 0xae8, x27=base)
    m.equal(m.reg(0), base + fields[1], 'per-core mode address')

    # Stop at the real call sites. Substitute only the policy CPU count and
    # read results. The board reports all slots but writes only in shared mode.
    target, fast = 'qcom_cpufreq_hw_target_index', 'qcom_cpufreq_hw_fast_switch'
    calls = 0
    for ctrl, cores in product((0, 1, 2, 3), (1, 2, 3)):
        m.put(driver + 0x100, 0, 1)
        m.run(fn, 0xaec, 0xafc, x0=ctrl)
        slots = lib.epss_registers(ctrl, cores, 0, fields)
        per_core = m.read(driver + 0x100, 1)
        m.equal(slots, cores if per_core else 1, 'voter count')
        for raw in range(40):
            frequency = 19200 * (raw + 19)
            m.put(lut + 12 * raw + 8, frequency)
            m.put(policy + 0x280, raw)
            for name, first, write, loop, weight, extra, done in (
                    (target, 0x1348, 0x1390, 0x13ac, 0x13b4, 0x13d8, 0x13e8),
                    (fast, 0x147c, 0x149c, 0x14b8, 0x14c0, 0x14e4, 0x14f4)):
                m.run(name, first, write, x0=policy, x1=raw if name == target else 1)
                m.equal((m.reg(0), m.reg(1)), (raw, base + fields[4]), name + ' first write')
                calls += 1
                m.run(name, write + 4, loop if per_core else done)
                if per_core:
                    for slot in range(1, slots + 1):
                        m.run(name, weight + 4, extra if slot < slots else done, x0=cores)
                        if slot < slots:
                            m.equal((m.reg(0), m.reg(1)), (raw, base + fields[4 + slot]), name + ' next write')
                            calls += 1
                            m.run(name, extra + 4, loop)
                if name == fast:
                    m.run(name, done, 0x1504)
                    m.equal(m.reg(0), frequency, 'fast-switch return in kHz')
                else:
                    m.equal(m.reg(22), frequency, 'target-index table kHz')

    get = 'qcom_cpufreq_hw_get'
    m.put(driver + 0x54, 1)
    m.run(get, 0x1540, 0x15b8, x0=policy)
    m.equal(m.reg(0), base + fields[0], 'throttle state address')
    for l in range(256):
        state = 0xa5a5ff00 | l
        m.run(get, 0x15c0, 0x15e8, x0=state, x8=clock)
        lib.epss_registers(0, 1, state, fields)
        m.equal(fields[3], m.reg(0), 'domain state kHz')
    m.put(driver + 0x54, -1)
    m.run(get, 0x1540, 0x1568, x0=policy)
    m.run(get, 0x156c, 0x1588, x0=policy)
    m.equal(m.reg(0), base + fields[4], 'request readback address')
    for raw in (*range(41), 0xffffffff):
        m.run(get, 0x158c, 0x15e8, x0=raw)
        m.equal(m.reg(0), 19200 * (min(raw, 39) + 19), 'Android index clamp')
    print(f'EPSS: {calls} target/fast-switch write arguments, 256 domain states and 42 request reads')
