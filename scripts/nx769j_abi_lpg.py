# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare the direct PWM path with the PM8550 LPG module before regmap calls."""
import ctypes as ct
from itertools import product


def check(m, lib):
    lib.lpg_fields.argtypes = [ct.c_uint32] * 6 + [ct.c_void_p]
    fields = (ct.c_uint32 * 15)()
    channel = m.ram
    base = 0xeb00
    m.put(channel, channel + 0x1000, 8)
    m.put(channel + 0x50, base)
    m.put(channel + 0x5c, 1, 1)  # direct, no LUT pattern
    cfg = 'qpnp_lpg_set_pwm_config'
    src = 'qpnp_lpg_pwm_src_enable'
    count = 0
    for subtype, widths, clocks in ((11, (6, 9), (1024, 32768, 19200000)),
                                    (12, range(8, 16), (1024, 32768, 19200000, 76800000))):
        m.put(channel + 0x5d, subtype, 1)
        for bits, hz, div, exp in product(widths, clocks, (1, 3, 5, 6), range(8)):
            for i, value in enumerate((bits, hz, div, exp)):
                m.put(channel + 8 + i * 4, value)
            m.run(cfg, 0x14f0, 0x15ec, x0=channel)
            # Supply the relocated .rodata for the validated divider index.
            m.run(cfg, 0x15f4, 0x1658, x12=m.rodata + 0x1e4)
            m.run(cfg, 0x165c, 0x1684)
            clock = [m.reg(1) - base, m.reg(2), m.reg(3)]
            m.run(cfg, 0x1698, 0x16a4)
            m.run(cfg, 0x16a8, 0x16d0)
            frequency = [m.reg(1) - base, m.reg(2), m.reg(3)]
            for level in range(6):
                m.run('qpnp_lpg_pwm_apply', 0x2e2c, 0x2e5c, x14=0, x15=8000 * level,
                      x17=channel, x24=40000)
                m.run(cfg, 0x16e4, 0x170c, x19=channel)
                m.run(cfg, 0x1710, 0x1734)
                high = [m.reg(1) - base, m.reg(2), m.reg(3)]
                m.run(cfg, 0x1748, 0x1754)
                m.run(cfg, 0x1758, 0x176c)
                low = [m.reg(1) - base, 0xff, m.reg(2)]
                m.run(src, 0xb34, 0xb68, x0=channel, x21=int(level != 0))
                m.run(src, 0xb6c, 0xb94, x19=channel)
                ctrl = [m.reg(1) - base, m.reg(2), m.reg(3)]
                case = (subtype, bits, hz, div, exp, level)
                m.equal(lib.lpg_fields(*case, fields), 1, case)
                m.equal(list(fields), clock + frequency + high + low + ctrl, case)
                count += 1
    print(f'LPG: {count} PWM configurations, divider, duty, source and control fields')
