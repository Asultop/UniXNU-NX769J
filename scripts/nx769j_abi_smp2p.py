# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the ADSP AP item and bit-zero stop transitions in private memory."""
import ctypes as ct


def check_route(nodes, fdt, equal):
    edge = '/soc/qcom,smp2p-adsp'
    props = nodes[edge]
    equal(fdt.cells(props['qcom,smem']), (443, 429), 'SMP2P inbound/outbound')
    equal(tuple(fdt.word(props['qcom,' + key + '-pid']) for key in ('local', 'remote')), (0, 2), 'AP/ADSP')
    equal(fdt.cells(props['mboxes']), (fdt.word(props['interrupt-parent']), 3, 2), 'SMP2P mailbox')
    equal(fdt.cells(props['interrupts']), (3, 2, 1), 'SMP2P interrupt')
    master, slave = (nodes[edge + '/' + name + '-kernel'] for name in ('master', 'slave'))
    equal(master['qcom,entry-name'], b'master-kernel\0', 'AP entry')
    equal(slave['qcom,entry-name'], b'slave-kernel\0', 'DSP entry')
    dsp = nodes['/soc/remoteproc-adsp@03000000']
    equal(dsp['qcom,smem-state-names'], b'stop\0', 'ADSP outbound signal')
    equal(dsp['qcom,smem-states'], master['phandle'] + bytes(4), 'master bit zero')
    names, interrupts = fdt.strings(dsp['interrupt-names']), fdt.cells(dsp['interrupts-extended'])
    for bit, name in enumerate(('fatal', 'ready', 'handover', 'stop-ack')):
        index = 3 * names.index(name)
        equal(interrupts[index:index + 2], (fdt.word(slave['phandle']), bit), 'slave ' + name)
    print('FDT: SMP2P AP/ADSP, items 443/429, IPCC 3:2, stop bit and four remote signals')


def check(m, lib):
    lib.smp2p_cycle.argtypes = [ct.c_uint32, ct.c_uint32, ct.c_void_p, ct.c_void_p]
    item, updates = (ct.c_uint8 * 340)(), (ct.c_uint32 * 8)()
    dev, ap, entry, name = (m.ram + off for off in (0, 0x1000, 0x2000, 0x3000))
    alloc = 'qcom_smp2p_alloc_outbound_item'
    m.put(dev + 0x1c, 429)
    m.put(dev + 0x30, 0)
    m.put(dev + 0x34, 2)
    m.run(alloc, 0x658, 0x670, x0=dev)
    m.equal(tuple(m.reg(i) for i in range(3)), (2, 429, len(item)), 'qcom_smem_alloc arguments')
    m.run(alloc, 0x6b0, 0x6bc, x19=ap)
    m.equal(tuple(m.reg(i) for i in range(3)), (ap+4, 0, len(item)-4), 'item clear range')
    m.write(ap, b'\xa5'*4 + bytes(len(item)-4))
    m.run(alloc, 0x6c0, 0x6fc, x19=ap, x20=dev)
    header = bytes(m.u.mem_read(ap, len(item)))
    label = b'master-kernel'
    m.write(name, label + b'\0')
    steps = 0
    for slot in range(16):
        m.write(ap, header)
        # Pre-existing slots are synthetic, as in Smp2pEdge. Substitute only
        # strlen and memcpy. Check both the chosen length and pointer.
        m.put(ap + 14, slot, 2)
        for i in range(slot):
            m.put(ap + 20 + 20*i, ord('a') + i)
        m.run('qcom_smp2p_probe', 0x31c, 0x334, x0=len(label), x28=name)
        m.equal(tuple(m.reg(i) for i in range(3)), (m.stack+8, name, len(label)), 'name copy')
        m.write(m.stack+8, label.ljust(16, b'\0'))
        m.run('qcom_smp2p_probe', 0x338, 0x380, x24=ap, x27=entry)
        value = ap + 36 + 20*slot
        m.equal(m.read(entry+0x20, 8), value, 'master value pointer')
        android = bytes(m.u.mem_read(ap, len(item)))
        for initial in (0, 2, 0x80000000, 0xaaaa5554, 0xfffffffe):
            m.equal(lib.smp2p_cycle(slot, initial, item, updates), len(item), 'endpoint length')
            m.equal(bytes(item), android, f'AP entry at slot {slot}')
            current = initial
            for i, stop in enumerate((1, 1, 0, 0)):
                # Stop before writel. Verify the actual notification branch
                # separately, without invoking the logger or mailbox.
                fn = 'smp2p_update_bits'
                m.run(fn, 0xeb8, 0xecc, x0=current, x19=entry, x20=stop, x21=1)
                new, address = m.reg(0), m.reg(1)
                m.equal((new, address), (updates[2*i], value), f'stop store {slot}/{i}')
                m.run(fn, 0xf08, 0xf10 if updates[2*i+1] else 0xf4c, budget=2)
                m.equal(updates[2*i+1], int(current != new), 'notify once on change')
                current = new
                steps += 1
    print(f'SMP2P: 16 complete 340-byte AP layouts, {steps} stop stores and notification branches')
