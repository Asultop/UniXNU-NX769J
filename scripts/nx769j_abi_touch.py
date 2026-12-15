# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the Goodix byte checksum used for touch reports, including wrap."""
import ctypes as ct
import random


def check(m, lib):
    lib.touch_valid.argtypes = [ct.c_void_p, ct.c_uint32]
    ptr = m.ram + 0x2001
    rng = random.Random(0x9916)
    cases = 0

    def compare(data):
        nonlocal cases
        m.write(ptr, data or b'X')
        m.run('checksum_cmp', 0x1f964, 0x1f984 if len(data) < 2 else 0x1facc,
              x0=ptr, x1=len(data), x2=0, budget=8192)
        m.equal(lib.touch_valid(data, len(data)), 1 - m.reg(0), f'Goodix checksum {cases}')
        cases += 1

    compare(b'')
    compare(b'X')
    for n in (*range(83), 255, 256, 257, 258, 511, 1024):
        for body in (rng.randbytes(n), bytes([255]) * n):
            crc = sum(body) & 0xffff
            for delta in (0, 1, 256):
                compare(body + (crc ^ delta).to_bytes(2, 'little'))
            if n:
                compare(bytes([body[0] ^ 1]) + body[1:] + crc.to_bytes(2, 'little'))
    print(f'Goodix: {cases} checksum comparisons including short, corrupt and wrapped frames')
