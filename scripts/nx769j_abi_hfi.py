# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare private HFI commands, queue cursors and inline replies with Gen7 KGSL."""
import ctypes as ct
from itertools import product
import struct


def check(m, lib):
    ptr, u32 = ct.c_void_p, ct.c_uint32
    lib.hfi_enqueue.argtypes = [ptr, u32, ptr, ptr, u32, u32, ptr]
    lib.hfi_ack.argtypes = [ptr, ptr, u32, u32]
    dev, desc, table = m.ram, m.ram + 0x800, m.ram + 0x1000
    ring, cmd, ack, expected = table + 0x350, m.ram + 0x6000, m.ram + 0x7000, m.ram + 0x7800
    m.put(dev + 0x70, desc, 8)
    m.put(desc + 8, table, 8)
    m.put(table + 0x18, 1)
    m.put(table + 0x24, 1024)
    marker = b'\xa5' * 4096
    host = (u32 * 1024)()
    # Capture the two-word core request up to the inline call. Skip the stack canary.
    core = 'gen7_hfi_send_core_fw_start'
    m.run(core, 0x3fc80, 0x3fc84)
    m.run(core, 0x3fc88, 0x3fcc0, x29=m.stack + 0x90)
    m.equal((m.reg(1), m.reg(2), m.read(m.stack, 8)), (m.stack, 8, 14), 'core start')
    sent = blocked = replies = 0
    for (first, n), seq, start, slack in product(((0x3a0f, 58), (3, 160), (14, 2), (30, 4), (1, 255)),
                                                (1, 4095, 4096, 0xffffffff, 0), (0, 996, 1020), (0, 4, 1024)):
        body = (u32 * n)(first, *range(1, n))
        m.write(cmd, bytes(body))
        if first == 30:
            m.run('gen7_hfi_send_cmd_async', 0x46224, 0x46268, x24=cmd, x23=n*4, x8=(seq-1) & 0xffffffff)
        else:
            m.run('gen7_hfi_send_cmd_wait_inline', 0x3fa88, 0x3faa4, x19=cmd, x23=n*4, x8=(seq-1) & 0xffffffff)
        read = (start + ((n+3) & ~3) + slack) % 1024 if slack != 1024 else start
        m.write(ring, marker)
        m.put(table + 0x40, read)
        m.put(table + 0x44, start)
        m.run('gen7_hfi_queue_write', 0x3f4e4, 0x3f604, budget=4096, x0=dev, x19=cmd, x20=n*4, x21=0)
        ct.memset(ct.addressof(host), 0xa5, 4096)
        cursor, request = u32(start), u32(0xdeadbeef)
        ok = lib.hfi_enqueue(host, read, ct.byref(cursor), body, n, seq, ct.byref(request))
        m.equal(m.reg(0), 0 if ok else 0xffffffe4, 'queue status')
        m.equal(cursor.value, m.read(table + 0x44), 'producer index')
        m.equal(request.value, m.read(cmd) if ok else 0xdeadbeef, 'sequence and size')
        m.equal(bytes(host), bytes(m.u.mem_read(ring, 4096)), 'queue payload, wrap and padding')
        sent += ok
        blocked += 1-ok

    # Read an ACK across the end of queue 1. KGSL checks the type before
    # dispatch, ignores profiling in the echo and checks the returned status.
    offset = ring + 4096
    m.put(table + 0x48, 1)
    m.put(table + 0x54, 1024)
    for n, start, change, status in product((3, 4, 5, 19), (0, 1020), (0, 1, 1 << 19, 1 << 20), (0, 22)):
        request = 0xfff0020e
        words = [0x10000 | n << 8 | 0x7e, request ^ change, status] + list(range(3, n))
        for i, v in enumerate(words):
            host[(start+i) % 1024] = v
        end = (start + ((n+3) & ~3)) % 1024
        m.write(offset, bytes(host))
        m.put(table + 0x70, start)
        m.put(table + 0x74, end)
        m.run('gen7_hfi_queue_read', 0x3f254, 0x3f2b4, x0=dev, x1=1, x2=ack, x3=76)
        m.write(ack, bytes(76))
        m.run('gen7_hfi_queue_read', 0x3f2b8, 0x3f358)
        m.equal(bytes(m.u.mem_read(ack, 4*n)), struct.pack(f'<{n}I', *words), 'ACK body')
        m.put(m.stack + 8, words[0])
        m.run('gen7_hfi_process_queue', 0x40280, 0x40250)
        m.put(expected, request)
        m.run('gen7_receive_ack_cmd', 0x3f888, 0x3f89c, x19=ack, x20=expected)
        match = m.reg(10) == m.reg(23)
        cursor = u32(start)
        result = lib.hfi_ack(host, ct.byref(cursor), end, request)
        if match:
            m.run('gen7_receive_ack_cmd', 0x3f89c, 0x3f8d0)
            m.equal((m.reg(0), m.reg(1), m.reg(2)), (expected+4, ack, 4*n), 'ACK copy')
            m.write(m.stack + 12, bytes(m.u.mem_read(ack, 4*n)))
            m.run(core, 0x3fcc8, 0x3fccc)
            m.equal(result, 4 if m.reg(8) else 5, 'ACK result')
        else:
            m.run('gen7_receive_ack_cmd', 0x3f89c, 0x3f8e4)
            m.equal(result, 3, 'ACK mismatch')
        m.equal(cursor.value, m.read(table+0x70) if match else start, 'local ACK cursor')
        replies += 1
    print(f'KGSL: core start, {sent} HFI writes, {blocked} capacity rejections and {replies} inline ACKs')
