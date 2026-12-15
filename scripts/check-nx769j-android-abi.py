#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compare NX769J C++ to pinned AArch64 module instructions, with optional read-only ADB."""
import argparse
import csv
import ctypes as ct
import hashlib
import io
from pathlib import Path
import random
import struct
import subprocess
import tempfile

import nx769j_stock_fdt as fdt
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UcError, UC_HOOK_CODE, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC
from unicorn.arm64_const import (UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0,
                                 UC_ARM64_REG_X29, UC_ARM64_REG_X30)


ROOT = Path(__file__).resolve().parents[1]
PINS = {
    'smp2p': ('92428d408018cda7b1a6986c6632e2cc67d324e60bc807f0a0e94e5369d5a1dd',
              '19e047f72da24bcf4214c4f1e5862b11a2d4ebf3'),
    'qti_battery_charger': ('530ff228b964f0e53857cff8605c6e50c000d3971198965db88f483c56730241',
                            '65d1b64dd1b210cb8de227349104a7b2f3e25a1a'),
    'bcl_pmic5': ('096613d0af45a175b591856d84a6a710a81224954e13f7411dfd2ffe11730e5c',
                  '8068acb01d360306af3d0ef510acedc39bd6f565'),
    'qcom-cpufreq-hw': ('0227ca8b5fec574bd7278b13b0726059b3f268a2ba5b1e7cc636389957a9b200',
                        'bbc2b1b4d79663178731e6ca68502a78eec63eda'),
    'zte_tpd': ('98a73a739a9f9cf8ac081a7df4b0ac057f79de6a79f1854215b4756773900f41',
                '114d381371e6ff515fa0f6c35c0f0caf2cd78456'),
    'msm_kgsl': ('a4d0117adb545c59f0b0333a3725082d66bac7ec839e9ece39b7abaa6bdb0075',
                 'b187b68259b408c79dca311c561d175dc89740f7'),
    'soc_fan': ('0677fb8a3e870a2f90ca0f52b64b72ad07bc9f8552147b460c29b68195c88440',
                'acbc03ad7e7acecc727b144335e7919d1a58bb25'),
    'pinctrl-pineapple': ('8482231de034e4927ec0d8031cdd7ae452d446db42f5bf9579b9cc0cf1ea8183',
                          '0cb4086d27e463f294f8fa9e031993e5673b1b30'),
    'pwm-qti-lpg': ('db2d51b51539a3f4f797fa3dcd405d5f10d3d33b99c6198f0a197cf88d2bee3a',
                    '40b2e30dccdaf6b41f4ffd0f2db0da2fd359a413'),
}
TEXT, RAM, STACK = 0x100000, 0x300000, 0x310000
DEV, CACHE, MSG, OUT, RODATA = RAM, RAM+0x1000, RAM+0x2000, RAM+0x3000, 0x500000


def equal(actual, expected, case):
    if actual != expected:
        raise AssertionError(f'{case}: got {actual!r}, expected {expected!r}')


class Module:
    """Run bounded code slices. Data and stack are private RAM. No kernel calls."""
    ram, stack, rodata = RAM, STACK, RODATA
    equal = staticmethod(equal)

    def __init__(self, name, paths):
        path = next((d / f'{prefix}{name}.ko' for d in paths for prefix in ('H', '')
                     if (d / f'{prefix}{name}.ko').is_file()), None)
        if not path:
            raise FileNotFoundError(f'{name}.ko missing in {paths}')
        data = path.read_bytes()
        equal(hashlib.sha256(data).hexdigest(), PINS[name][0], name + ' SHA-256')
        elf = ELFFile(io.BytesIO(data))
        equal((elf['e_machine'], elf['e_type'], elf.little_endian), ('EM_AARCH64', 'ET_REL', True), name)
        note = next(elf.get_section_by_name('.note.gnu.build-id').iter_notes())
        equal(note.n_desc, PINS[name][1], name + ' build ID')
        self.text = elf.get_section_by_name('.text').data()
        self.ro = elf.get_section_by_name('.rodata').data()
        self.symbols = {s.name: (elf.get_section(s['st_shndx']).name, s['st_value'], s['st_size'])
                        for s in elf.get_section_by_name('.symtab').iter_symbols()
                        if isinstance(s['st_shndx'], int) and s.name}
        self.initialized = elf.get_section_by_name('.data').data() if name == 'msm_kgsl' else None
        for symbol in elf.get_section_by_name('.symtab').iter_symbols():
            if symbol.name == 'build_rpmh_bw_votes':
                start = symbol['st_value']
                self.symbols[f'{symbol.name}@{start:x}'] = (elf.get_section(symbol['st_shndx']).name,
                                                          start, symbol['st_size'])
        self.u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.u.mem_map(TEXT, (len(self.text)+4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
        self.u.mem_write(TEXT, self.text)
        self.u.mem_map(RAM, 0x20000, UC_PROT_READ | UC_PROT_WRITE)
        self.u.reg_write(UC_ARM64_REG_SP, STACK)
        # KGSL .rodata alone is 0x1dd28 bytes. Never share the stack mapping.
        self.u.mem_map(RODATA, (len(self.ro)+4095) & ~4095, UC_PROT_READ)
        self.write(RODATA, self.ro)
        self.stops = set()
        print(f'{name}: SHA-256 and GNU Build ID {note.n_desc} matched')

    def data(self, name):
        section, start, size = self.symbols[name]
        equal(section, '.rodata', name)
        return self.ro[start:start+size]

    @staticmethod
    def xreg(n):
        # Unicorn assigns separate constants to FP and LR.
        if not 0 <= n <= 30:
            raise ValueError('invalid ARM64 register')
        return UC_ARM64_REG_X0 + n if n < 29 else (UC_ARM64_REG_X29, UC_ARM64_REG_X30)[n-29]

    def reg(self, n):
        return self.u.reg_read(self.xreg(n))

    def write(self, at, data):
        self.u.mem_write(at, data)

    def put(self, at, value, size=4):
        self.write(at, (value % (1 << (size*8))).to_bytes(size, 'little'))

    def read(self, at, size=4, signed=False):
        return int.from_bytes(self.u.mem_read(at, size), 'little', signed=signed)

    def stop_at_pc(self, machine, address, size, context):
        if address == self.until:
            machine.emu_stop()

    def run(self, symbol, start, stop, *, budget=384, **registers):
        if not 0 < budget <= 65536:
            raise ValueError('invalid instruction budget')
        section, address, size = self.symbols[symbol]
        if section != '.text' or not all(address <= pc < address+size for pc in (start, stop)):
            raise ValueError(f'unexpected slice in {symbol}')
        for key, value in registers.items():
            self.u.reg_write(self.xreg(int(key[1:])), value)
        # A block cached for a different slice may span this exit. Install
        # an explicit boundary before reuse, including exits on branch targets.
        self.until = TEXT+stop
        if stop not in self.stops:
            self.u.hook_add(UC_HOOK_CODE, self.stop_at_pc, begin=self.until, end=self.until)
            self.u.ctl_flush_tb()
            self.stops.add(stop)
        try:
            self.u.emu_start(TEXT+start, 0, count=budget)
        except UcError as exc:
            pc = self.u.reg_read(UC_ARM64_REG_PC) - TEXT
            raise RuntimeError(f'{symbol} at {pc:#x} (expected exit {stop:#x})') from exc
        equal(self.u.reg_read(UC_ARM64_REG_PC)-TEXT, stop, f'{symbol} exit at {start:#x}')


def bridge(tmp):
    dest = Path(tmp) / 'board.so'
    sources = [ROOT / 'package/tests' / f'Android{name}.cpp'
               for name in ('Abi', 'Dcvs', 'Fan', 'Hfi', 'Smp2p', 'Touch')]
    subprocess.run(['c++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fPIC', '-shared',
                    '-fno-exceptions', '-fno-rtti', *sources, '-o', dest], check=True)
    lib = ct.CDLL(str(dest))
    u32, ptr = ct.c_uint32, ct.c_void_p
    lib.cycle.argtypes = [ptr, ptr, ptr, ptr]
    lib.adc.argtypes = [u32, ct.c_uint8, ct.c_int, ptr]
    lib.row.argtypes = [u32, u32, u32, ptr]
    lib.row.restype = None
    lib.inventory.argtypes = [u32, ptr]
    lib.prefixes.argtypes = [u32, ptr]
    lib.prefixes.restype = None
    lib.gpu_level.argtypes = [u32, ptr]
    lib.gpu_level.restype = ct.c_int
    lib.touch_gpio.argtypes = [u32]
    lib.touch_gpio.restype = u32
    lib.gpu_ddr.argtypes = [u32]
    lib.gpu_ddr.restype = u32
    lib.fan_shown.argtypes = [u32, u32, u32]
    lib.fan_shown.restype = u32
    return lib


# Linux power_supply_property numbers in Battmgr::Field order. The module
# supplies the remote property IDs, opcodes, message length and wire layout.
PSY = (47, 3, 0, 4, 12, 52, 17, 28, 24, 22, 7)
BASE = (6825, 1, 1, 1, 8438000, -125, -2431000, 3694000, 3622000, 5500000, 969)
ALL = (1 << len(PSY)) - 1


class Battery:
    def __init__(self, mod, lib):
        self.m, self.lib = mod, lib
        m = mod
        # Probe sets lengths and GET opcodes. Supply relocated map pointers.
        m.run('battery_chg_probe', 0x4f0, 0x544, x0=DEV)
        self.ids, self.requests = [], b''
        for is_usb, prefix, off in [(False, 'battery', 0x188), (True, 'usb', 0x1b8)]:
            key = prefix + '_prop_map'
            equal(m.read(DEV+off+16), len(m.data(key))//4, key)
            m.put(DEV+off, RODATA + m.symbols[key][1], 8)
            m.put(DEV+off+8, CACHE + int(is_usb)*0x400, 8)
        for i, psy in enumerate(PSY):
            m.write(STACK, b'\xa5'*24)
            # Run map lookup and the ordinary non-healthd request path.
            if i == 3:
                m.run('usb_psy_get_prop', 0x2800, 0x2864, x0=DEV, x21=DEV, x20=psy)
                m.run('usb_psy_get_prop', 0x2920, 0x2948)
            else:
                m.run('battery_psy_get_prop', 0x2f3c, 0x2fa0, x0=DEV, x20=DEV, x21=psy)
                m.run('battery_psy_get_prop', 0x3060, 0x3084)
            equal(m.reg(2), 24, f'GET size {psy}')
            self.requests += bytes(m.u.mem_read(m.reg(1), m.reg(2)))
            self.ids.append((m.read(STACK+8), m.read(STACK+16)))

    def getter(self, i, value, fast=False, fake=-1):
        m = self.m
        op, prop = self.ids[i]
        m.put(CACHE + (0x400 if op == 0x32 else 0) + 4*prop, value)
        if op == 0x32:
            m.run('usb_psy_get_prop', 0x2950, 0x2834, x19=OUT, x20=PSY[i], x21=DEV, x22=prop)
        else:
            m.put(DEV+0x2a8, int(fast), 1)
            m.put(DEV+0x4c8, fake)
            # .rodata+0x9c is the signed offset jump table at .text+0x30a0.
            start = 0x30c0 if PSY[i] < 33 else 0x30a0
            m.run('battery_psy_get_prop', start, 0x2f70, x19=OUT, x20=DEV, x22=prop,
                  x8=PSY[i]-33, x9=RODATA+0x9c)
        return m.read(OUT, signed=True)

    def callback(self, i, data, error):
        m = self.m
        op, prop = self.ids[i]
        at = CACHE + (0x400 if op == 0x32 else 0) + prop*4
        m.put(at, 0x5a5a5a5a)
        m.write(MSG, data)
        # Stop at the driver's explicit error branch or before complete().
        m.run('battery_chg_callback', 0x1fbc, 0x1fc8, x20=DEV, x21=MSG, x22=len(data))
        m.run('battery_chg_callback', 0x1fd0, 0x2134 if error else 0x215c, x8=RODATA+8)
        return m.read(at, signed=True)

    def cycle(self, values, failed=-1, callbacks=False):
        responses = b''
        for i, (op, prop) in enumerate(self.ids):
            packet = struct.pack('<4IiI', 0x800a, 1, op, prop, values[i], int(i == failed))
            responses += packet
            if callbacks:
                equal(self.callback(i, packet, i == failed), 0x5a5a5a5a if i == failed else values[i],
                      f'callback {i} error={failed}')
        req = ct.create_string_buffer(len(responses))
        raw, view = (ct.c_int32*11)(), (ct.c_int32*11)()
        mask = self.lib.cycle(responses, req, raw, view)
        equal(req.raw, self.requests, 'GET packets')
        expected = ALL if failed < 0 else 0 if failed < 4 else ALL ^ (1 << failed)
        equal(mask, expected, f'validity {values}, error={failed}')
        for i, v in enumerate(values):
            if mask & (1 << i):
                equal(raw[i], v, f'raw field {i}')
        return list(view)

    def test(self):
        for bad in range(-1, 11):
            view = self.cycle(BASE, bad, True)
            if bad < 0 or bad >= 4:
                for i, v in enumerate(BASE):
                    if i != bad:
                        equal(view[i], self.getter(i, v), f'field {i}')
        for i, lo, hi in [(0, 0, 10000), (5, -4000, 12500)]:
            values = list(BASE)
            for raw in range(lo, hi+1):
                values[i] = raw
                equal(self.cycle(values)[i], self.getter(i, raw), f'field {i} raw={raw}')
        for fast in (False, True):
            for fake in (-1, 0, 1, 100, 101):
                expected = fake if fast and 0 <= fake <= 100 else 68
                equal(self.getter(0, BASE[0], fast, fake), expected, f'Android override {fast}/{fake}')
                equal(self.cycle(BASE)[0], 68, 'physical capacity stays independent of the Android UI')
        print('Battmgr: 11 GETs, 12 response cycles, 10001 capacity and 16501 temperature values, 10 override cases')


def bcl(m, lib):
    # Seed the revision, scale and last_val that regmap's caller would see.
    m.put(DEV+0xd8, CACHE, 8)
    m.put(CACHE+0x12, 4, 1)
    m.put(CACHE+0x24, 10)
    m.put(CACHE+0x10, 0x4700, 2)
    # The two .bss+18 relocations select the no-QG divisor on this board.
    m.put(MSG, 0, 1)
    cached = ct.c_int()
    sets = [set(), set()]
    for current, func in enumerate(('bcl_read_vbat_tz', 'bcl_read_ibat')):
        m.run(func, 0xb7c if current else 0x880, 0xb90 if current else 0x894, x22=CACHE, x1=OUT)
        equal(m.reg(1), 0x4786 if current else 0x4776, func + ' register')
        for last in (0, -1500, 4185):
            for byte in range(256):
                m.put(DEV+0x10, last)
                m.put(STACK+4, byte)
                m.put(OUT, 0x5a5a5a5a)
                if current and byte:
                    m.run(func, 0xb94, 0xc00, x0=0, x21=DEV)
                    m.run(func, 0xc00, 0xccc, x10=MSG)
                elif current:
                    m.run(func, 0xb94, 0xccc, x0=0, x21=DEV)
                else:
                    m.run(func, 0x898, 0x920, x0=0, x21=DEV)
                value = lib.adc(current, byte, last, ct.byref(cached))
                observed = m.read(OUT, signed=True)
                case = f'{func} byte={byte:#x}, cache={last}'
                equal(value, observed, case)
                equal(m.read(DEV+0x10, signed=True), value, case + ' last_val')
                equal(cached.value, int(byte == (0 if current else 127)), case + ' cache path')
                if not cached.value and (current or 0 < byte < 127):
                    sets[current].add(value)
    print('BCL: 1536 ADC and last_val cases, SID7 offsets 0x4776 and 0x4786')
    return sets


def cpu(m, lib):
    soc = m.data('epss_soc_data')
    equal((soc[0x24], soc[0x26]), (4, 0), 'EPSS stride and turbo indicator')
    m.write(DEV, soc)
    m.put(DEV+0x100, CACHE, 8)
    m.put(MSG, 19200000, 8)
    m.put(MSG+8, 300000000, 8)  # Synthetic alternate clock after division by two.
    result = (ct.c_uint32*3)()
    fn = 'qcom_cpufreq_hw_cpu_init'
    # Stub the second readl and successful OPP registration. Supply the two
    # relocated clock addresses instead of letting an unlinked ADRP read text.
    def check(word, first, index):
        m.run(fn, 0xd90, 0xdb8, x0=word, x19=DEV, x20=first, x21=index, x27=DEV+0x100)
        m.run(fn, 0xdc4, 0xe24, x0=925, x8=MSG, x9=MSG+8)
        equal(m.reg(3), 925000, 'fixture voltage')
        m.run(fn, 0xe24, 0xe3c, x26=0xffffffff)
        m.put(OUT, 0)
        m.run(fn, 0xea0, 0xeb8, x25=OUT+8)
        lib.row(word, m.reg(20) if index == 0 else first, 300000, result)
        equal(list(result), [m.read(OUT+8), m.reg(24), m.read(OUT)], f'EPSS row={word:#x}, first={first}')
    for source in range(4):
        for cores in range(8):
            for first in range(8):
                for mult in (0, 1, 19, 25, 118, 159, 177, 255):
                    check((source << 30) | (cores << 16) | mult, first, 1)
    for cores in range(8):
        check(0x40000023 | (cores << 16), 7, 0)
        equal(m.reg(20), cores, 'first row replaces max_cc')
    # Adjacent duplicate on a non-initial row takes the driver's table end.
    m.run(fn, 0xe24, 0xf14, x21=2, x26=480000, x28=480000)
    words = (ct.c_uint32*40)(0x40020013, 0x40020018, 0x40010018, 0xffffffff)
    equal(lib.inventory(0, words), 0, 'short table denied')
    print('EPSS: 2056 source, multiplier and core-count cases, duplicate terminator')


def goodix(m, lib):
    rd, wr = 'goodix_spi_read', 'goodix_spi_write'
    rng = random.Random(9916)
    result = ct.create_string_buffer(13)
    addresses = [0, 1, 0x10000, 0x10014, 0x10070, 0xffffffff] + [rng.getrandbits(32) for _ in range(250)]
    for address in addresses:
        size = rng.choice([1, 2, 8, 16, 32, 82, 256])
        m.write(OUT, b'\xa5'*13)
        m.run(rd, 0x9ce0, 0x9cec, x1=address, x3=size)
        m.run(rd, 0x9d24, 0x9dcc, x20=OUT, x19=CACHE)
        equal(m.read(STACK+0x90), size+8, 'SPI read length')
        m.run(rd, 0x9df4, 0x9e00, x22=size)
        equal((m.reg(1), m.reg(2)), (CACHE+8, size), 'read payload offset')
        m.run(wr, 0x9ec0, 0x9ecc, x1=address, x3=size)
        m.run(wr, 0x9eec, 0x9f78, x0=OUT+8, x24=size)
        equal((m.reg(0), m.reg(2), m.reg(21)), (OUT+13, size, size+5), 'SPI write length and payload')
        lib.prefixes(address, result)
        equal(result.raw, bytes(m.u.mem_read(OUT, 13)), f'Berlin prefixes at {address:#x}')
    print('Goodix: 256 read/write address pairs, dummy bytes, payload offsets and lengths')


def opps(lib):
    levels = []
    fields = (ct.c_uint32 * 5)()
    for index in range(14):
        equal(lib.gpu_level(index, fields), 1, f'KGSL level {index}')
        levels.append((fields[0] * 1000000, *fields[1:]))
    equal(lib.gpu_level(14, fields), 0, 'KGSL level limit')
    return levels


def pinctrl(m, lib):
    groups = m.data('pineapple_groups')
    equal(len(groups), 214 * 80, 'pineapple group layout')
    for pin in (28, 48, 49, 50, 51, 161, 162, 173, 174):
        regs = struct.unpack_from('<5I', groups, 80 * pin + 36)
        cfg = 0x100000 + pin * 4096
        equal(regs, (cfg, cfg+4, cfg+8, cfg+12, cfg+8), f'GPIO {pin}')
        if pin < 173:
            equal(lib.touch_gpio(pin), 0xf000000 + regs[0], f'Goodix physical GPIO {pin}')
    print('Pinctrl: 7 Goodix and 2 fan pin groups, CFG, IN_OUT and interrupts')


def device_tree(blob, lib):
    nodes = fdt.tree(blob)
    import nx769j_abi_smp2p
    nx769j_abi_smp2p.check_route(nodes, fdt, equal)
    fdt.fan_route(nodes)
    hw = fdt.resources(nodes, nodes)
    equal(hw['epss']['domains'], [0, 0, 3, 3, 3, 1, 1, 2], 'CPU EPSS domains')
    equal(hw['gpu']['model'], 'Adreno750v2', 'GPU model')
    equal(hw['gmu']['iommus'][1:], (5, 0), 'GMU SID and mask')
    root = fdt.BINS + '/qcom,gpu-pwrlevels-0'
    equal(fdt.word(nodes[root]['qcom,initial-pwrlevel']), 13, 'initial KGSL level')
    items = sorted((v for k, v in nodes.items() if k.startswith(root + '/')),
                   key=lambda level: fdt.word(level['reg']))
    equal([fdt.word(v['reg']) for v in items], list(range(14)), 'bin 0 level indices')
    equal(fdt.cells(nodes[fdt.GMU]['qcom,gmu-freq-table']), (260000000, 64, 625000000, 128), 'GMU OPPs')
    equal(any('qcom,cx-level' in item for item in items), False, 'optional CX override')
    keys = ('gpu-freq', 'level', 'bus-freq', 'bus-min', 'bus-max')
    equal([tuple(fdt.word(v['qcom,' + key]) for key in keys) for v in items], opps(lib), 'bin 0 OPPs')
    equal(fdt.cells(nodes[fdt.GPU]['qcom,bus-table-ddr']), tuple(lib.gpu_ddr(i) for i in range(10)), 'DDR')
    equal(fdt.cells(nodes[fdt.GPU]['qcom,bus-table-cnoc']), (0, 100), 'CNOC')
    acd = [fdt.word(v['qcom,acd-level']) if 'qcom,acd-level' in v else 0 for v in items]
    equal([i for i, value in enumerate(acd) if not value], [1], 'absent ACD level')
    touch = hw['goodix']
    equal(touch['gpio'], {'goodix,reset-gpio': 161, 'goodix,irq-gpio': 162, 'iovdd-enable-gpio': 28}, 'GPIO')
    equal((touch['compatible'], touch['cs'], touch['spi_hz'], touch['irq_flags'], touch['avdd_uv']),
          ('goodix,brl-d', 0, [50000000, 20000000], 2, 3200000), 'Goodix SPI and L14B')
    equal(touch['maxima'], [1116 * 16, 2480 * 16, 4080], 'Goodix coordinates')
    print('FDT: EPSS, TSENS, 14 KGSL levels, 10 DDR entries, GMU SID, Goodix and PM8550 fan matched')
    return acd


def peripherals(lib, sample):
    rates = [row[0] for row in opps(lib)]
    level = int(sample['thermal_pwrlevel'])
    equal(0 <= level < len(rates), True, 'thermal level')
    equal(int(sample['max_gpuclk']), rates[level], 'thermal ceiling')
    equal(int(sample['gpuclk']) in rates, True, 'current GPU frequency')
    if 'gpu_cool' in sample:
        equal(int(sample['gpu_cool']), level, 'KGSL cooling state')
    shown = int(sample.get('fan_speed_level') or sample['fan'])
    equal(0 <= shown <= 5, True, 'fan level')
    # A saved level is visible while disabled. Some surveys lack the enable bit.
    if 'fan_enable' in sample:
        enabled = int(sample['fan_enable'])
        equal(enabled in (0, 1), True, 'fan enable')
        equal(lib.fan_shown(enabled, shown if enabled else 0, 0 if enabled else shown), shown, 'fan display')


def replay(battery, sets, sample):
    # These are sysfs outputs. Capacity and temperature have already been
    # rounded, so use a representative inverse, never infer the raw reading.
    status = {'Charging': 1, 'Discharging': 2, 'Not charging': 3, 'Full': 4}
    shown = [int(sample['battery_capacity']), int(sample.get('present', 1)),
             status[sample.get('battery_status') or sample['status']], int(sample['usb_online']),
             int(sample['battery_voltage_now']), int(sample['battery_temp']), int(sample['battery_current_now'])]
    for field in ('charge_counter', 'charge_full', 'charge_full_design', 'cycle_count'):
        shown.append(int(sample.get(field, BASE[len(shown)])))
    values = shown.copy()
    values[0] *= 100
    values[5] *= 10
    view = battery.cycle(values, callbacks=True)
    equal(view, shown, 'sysfs round trip')
    for i, raw in enumerate(values):
        equal(view[i], battery.getter(i, raw), f'sysfs module replay field {i}')
    for i, key in enumerate(('vbat', 'ib0', 'ib1')):
        val = int(sample.get(key) or sample[f'tz{i+3}'])
        equal(val in sets[int(i != 0)], True, f'{key}={val} outside ADC output set')


def live(adb, battery, sets, lib, blob, serial=None):
    target = [adb, '-s', serial] if serial else [adb]

    def read(cmd):
        return subprocess.check_output([*target, 'shell', cmd], text=True, timeout=30).strip()
    for name, (_, expected) in PINS.items():
        path = '/sys/module/' + name.replace('-', '_') + '/notes/.note.gnu.build-id'
        note = bytes.fromhex(read('od -An -v -tx1 ' + path))
        equal(note, struct.pack('<III4s', 4, 20, 3, b'GNU\0') + bytes.fromhex(expected), name + ' loaded ID')
    print(f'ADB: all {len(PINS)} loaded GNU Build IDs matched')
    if blob is not None:
        equal(read('sha256sum /sys/firmware/fdt').split()[0], hashlib.sha256(blob).hexdigest(), 'live FDT')
    gpu = read('cd /sys/class/kgsl/kgsl-3d0 && cat gpu_available_frequencies num_pwrlevels').splitlines()
    equal(list(map(int, gpu[0].split())), [row[0] for row in opps(lib)], 'loaded KGSL rates')
    equal(int(gpu[1]), 14, 'loaded KGSL levels')
    flags = ('acd', 'bcl', 'clx', 'ifpc', 'dms', 'lpac', 'gmu_ab')
    values = read('cd /sys/class/kgsl/kgsl-3d0 && cat ' + ' '.join(flags)).splitlines()
    equal(all(v in ('0', '1') for v in values), True, 'KGSL feature flags')
    print('ADB: KGSL features', dict(zip(flags, values, strict=True)))
    # Skip fan_speed_count. Reading it can re-power the fan.
    for _ in range(3):
        state = read('cd /sys/class/kgsl/kgsl-3d0 && cat thermal_pwrlevel gpuclk max_gpuclk thermal_pwrlevel '
                     '/sys/kernel/fan/fan_enable /sys/kernel/fan/fan_speed_level').splitlines()
        if state[0] == state[3]:
            break
    else:
        raise RuntimeError('KGSL ceiling changed during all three reads')
    sample = dict(zip(('gpuclk', 'max_gpuclk', 'thermal_pwrlevel', 'fan_enable', 'fan'), state[1:], strict=True))
    peripherals(lib, sample)
    print('ADB: KGSL and fan readback passed', sample)
    total = boost = 0
    for policy, domain, cpus in [(0, 0, '0 1'), (2, 3, '2 3 4'), (5, 1, '5 6'), (7, 2, '7')]:
        lines = read(f'cd /sys/devices/system/cpu/cpufreq/policy{policy} && '
                     'cat hw_clk_domain related_cpus scaling_available_frequencies scaling_boost_frequencies').splitlines()
        equal((int(lines[0]), lines[1].strip()), (domain, cpus), f'policy{policy}')
        regular = list(map(int, lines[2].split()))
        turbo = list(map(int, lines[3].split())) if len(lines) == 4 else []
        words = []
        for i, khz in enumerate(regular + turbo):
            mult, remainder = divmod(khz, 19200)
            equal(remainder, 0, 'XO multiple')
            # Sysfs does not expose hardware words. Reconstruct a consistent
            # max_cc and reduced count to check the complete policy inventory.
            words.append((0x40030000 if i < len(regular) else 0x40020000) | mult)
        words.append(words[-1])
        equal(lib.inventory(domain, (ct.c_uint32*40)(*words)), 1, f'domain {domain} inventory')
        total += len(regular)
        boost += len(turbo)
    print(f'ADB: {total} regular and {boost} boost rates, all CPU memberships and domain IDs')
    columns = ('battery_capacity', 'present', 'battery_status', 'usb_online', 'battery_voltage_now',
               'battery_temp', 'battery_current_now', 'charge_counter', 'charge_full', 'charge_full_design',
               'cycle_count', 'vbat', 'ib0', 'ib1')
    lines = read('cd /sys/class/power_supply/battery && cat capacity present status ../usb/online '
                 'voltage_now temp current_now charge_counter charge_full charge_full_design cycle_count '
                 '/sys/class/thermal/thermal_zone{3,4,5}/temp').splitlines()
    sample = dict(zip(columns, lines, strict=True))
    replay(battery, sets, sample)
    print('ADB: current sysfs replay passed', sample)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--modules', type=Path, nargs='+', required=True, help='directories containing [H]name.ko')
    ap.add_argument('--samples', type=Path, nargs='+', help='Android survey sample-*.csv files')
    ap.add_argument('--fdt', type=Path, help='Android /sys/firmware/fdt for the same board')
    ap.add_argument('--adb', help='optional adb executable, reads sysfs only')
    ap.add_argument('--serial', help='select one adb transport when both USB and wireless are online')
    args = ap.parse_args()
    if args.serial and not args.adb:
        ap.error('--serial requires --adb')
    with tempfile.TemporaryDirectory() as tmp:
        lib = bridge(tmp)
        modules = {name: Module(name, args.modules) for name in PINS}
        import nx769j_abi_smp2p
        nx769j_abi_smp2p.check(modules['smp2p'], lib)
        battery = Battery(modules['qti_battery_charger'], lib)
        battery.test()
        sets = bcl(modules['bcl_pmic5'], lib)
        cpu(modules['qcom-cpufreq-hw'], lib)
        import nx769j_abi_epss
        nx769j_abi_epss.check(modules['qcom-cpufreq-hw'], lib)
        goodix(modules['zte_tpd'], lib)
        pinctrl(modules['pinctrl-pineapple'], lib)
        import nx769j_abi_dcvs, nx769j_abi_fan, nx769j_abi_hfi, nx769j_abi_lpg, nx769j_abi_touch
        import nx769j_abi_perf, nx769j_abi_bandwidth
        nx769j_abi_perf.check(modules['msm_kgsl'], lib, opps(lib))
        nx769j_abi_bandwidth.check(modules['msm_kgsl'], lib)
        nx769j_abi_dcvs.check(modules['msm_kgsl'], lib)
        nx769j_abi_hfi.check(modules['msm_kgsl'], lib)
        nx769j_abi_touch.check(modules['zte_tpd'], lib)
        nx769j_abi_fan.check(modules['soc_fan'], lib)
        nx769j_abi_lpg.check(modules['pwm-qti-lpg'], lib)
        blob = args.fdt.read_bytes() if args.fdt else None
        if blob is not None:
            import nx769j_abi_features
            acd = device_tree(blob, lib)
            nx769j_abi_features.check(modules['msm_kgsl'], lib, acd)
        if args.samples:
            rows = 0
            for path in args.samples:
                with path.open(encoding='utf-8-sig', newline='') as f:
                    for sample in csv.DictReader(f):
                        replay(battery, sets, sample)
                        peripherals(lib, sample)
                        rows += 1
            if not rows:
                raise ValueError('no survey samples')
            print(f'CSV: {rows} battery round trips, BCL outputs, KGSL clocks, thermal ceilings and fan levels')
        if args.adb:
            live(args.adb, battery, sets, lib, blob, args.serial)


if __name__ == '__main__':
    main()
