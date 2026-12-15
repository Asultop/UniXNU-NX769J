# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare the fan sysfs selection and the PWM call arguments without GPIO access."""
import ctypes as ct
from itertools import product


def check(m, lib):
    u32 = ct.c_uint32
    lib.fan_plan.argtypes = [u32, u32, ct.c_void_p]
    chip, state, pwm = m.ram, m.ram + 0x400, m.ram + 0x800
    m.put(chip + 0x10, state, 8)
    m.put(state + 0x70, pwm, 8)
    fields = (u32 * 3)()
    for enable, active, saved in product((0, 1), range(6), range(6)):
        m.write(state, bytes([active, saved]))
        m.put(state + 0xc, enable, 1)
        m.run('fan_level_show', 0xf70, 0xf84, x8=chip)
        m.equal(lib.fan_shown(enable, active, saved), m.reg(2), 'fan level shown')
    for enable, level in product((0, 1), range(6)):
        # Pass the effective level to fan_level_set. Bypass GPIO, sleeps and printk.
        effective = level if enable else 0
        m.run('fan_level_set', 0xe74, 0xe7c, x19=effective)
        m.run('fan_level_set', 0xeb8, 0xedc, x20=state)
        m.equal((m.reg(0), m.reg(1)), (pwm, m.stack), 'pwm_apply_state arguments')
        m.equal(lib.fan_plan(enable, level, fields), 1, 'fan plan')
        m.equal(tuple(fields), (m.read(m.stack, 8), m.read(m.stack+8, 8), m.read(m.stack+20, 1)),
                f'fan PWM {enable}/{level}')
    m.equal(lib.fan_plan(1, 6, fields), 0, 'reject invalid fan level')
    print('Fan: 72 active/saved readbacks and 12 effective PWM requests')
