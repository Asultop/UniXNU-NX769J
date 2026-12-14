// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP only. The single diagnostics worker owns the mappings and baselines.
// No performance requests, SROT accesses, clock setup or writes to MMIO.
#include "Tsens.h"
#ifndef NX769J_OPP_HOST_TEST
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include <pexpert/pexpert.h>
extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
struct processor;
extern "C" struct processor *cpu_to_processor(int);
extern "C" void processor_cpu_load_info(struct processor *, unsigned int [4]);
#endif

namespace {
namespace ts = nx769j_tsens;
constexpr unsigned kCpus = 7, kDomains = 4, kRows = 40;
constexpr unsigned kWindow = 0x1000, kXoKHz = 19200;
constexpr uint64_t kEpss = 0x17d91000;
// Physical 1 (0x100) runs CDC, outside the scheduler. Logical 1 is 0x200.
constexpr unsigned kLogicalDomain[kCpus] = {0, 3, 3, 3, 1, 1, 2};
constexpr unsigned kCores[kDomains] = {2, 2, 1, 3};
using Regs = const volatile uint32_t *;
Regs epss, tm;

uint32_t readReg(Regs regs, unsigned offset) {
    const uint32_t value = regs[offset / sizeof(uint32_t)];
#ifndef NX769J_OPP_HOST_TEST
    __asm__ volatile("dmb oshld" ::: "memory");
#endif
    return value;
}

struct Table {
    unsigned rows, lowest, highest, boost;
    bool scanned;
};
Table tables[kDomains];

// Same source and core-count rules as the board's 20F66 CpuDvfs. Do not
// decode alternate-clock rows as XO multiples or use a request as a LUT index.
Table scan(Regs regs) {
    Table table = {};
    unsigned previous = 0;
    for (unsigned i = 0; i < kRows; ++i) {
        const uint32_t row = readReg(regs, 0x100 + 4 * i);
        if (row == UINT32_MAX) return {};
        if (!(row >> 30)) continue;
        const unsigned khz = (row & 255) * kXoKHz;
        if (!khz || khz < previous || khz > 3500000) return {};
        if (khz == previous) break;
        previous = khz;
        if (((row >> 16) & 7) == 1) {
            table.boost = khz;
        } else {
            if (!table.rows) table.lowest = khz;
            table.highest = khz;
            ++table.rows;
        }
    }
    table.scanned = table.rows >= 2;
    return table;
}

struct Load {
    struct processor *cpu;
    unsigned work, idle;

    int update(unsigned index) {
        auto current = cpu_to_processor((int)index);
        if (!current) {
            cpu = nullptr;
            return -1;
        }
        unsigned ticks[4] = {}; // processor_cpu_load_info adds to these.
        processor_cpu_load_info(current, ticks);
        unsigned busy = ticks[0] + ticks[1];
        uint64_t delta = busy - work, elapsed = delta + (ticks[2] - idle);
        bool known = current == cpu && elapsed;
        cpu = current;
        work = busy;
        idle = ticks[2];
        return known ? (int)(delta * 100 / elapsed) : -1;
    }
};
Load loads[kCpus];

void domain(unsigned seq, unsigned id, int busy) {
    const auto regs = epss + id * (kWindow / 4);
    const uint32_t enable = readReg(regs, 0);
    if (enable == UINT32_MAX || !(enable & 1)) {
        tables[id] = {};
        printf("NX769J OPP n=%u d=%u unavailable enable=0x%x\n", seq, id, enable);
        return;
    }
    Table &lut = tables[id];
    if (!lut.scanned) {
        lut = scan(regs);
        printf("NX769J LUT d=%u valid=%u rows=%u min=%u max=%u boost=%u\n",
               id, (unsigned)lut.scanned, lut.rows, lut.lowest, lut.highest, lut.boost);
    }
    const uint32_t control = readReg(regs, 0xb0), state = readReg(regs, 0x20);
    if (control == UINT32_MAX || state == UINT32_MAX) {
        printf("NX769J OPP n=%u d=%u unavailable state=0x%x ctrl=0x%x\n", seq, id, state, control);
        return;
    }
    const unsigned count = (control & 1) ? kCores[id] : 1;
    int req[3] = {-1, -1, -1};
    for (unsigned slot = 0; slot < count; ++slot) {
        const auto value = readReg(regs, 0x320 + 4 * slot);
        if (value < kRows) req[slot] = (int)value;
    }
    printf("NX769J OPP n=%u d=%u khz=%u busy=%d slots=%u req=%d,%d,%d\n",
           seq, id, (state & 255) * kXoKHz, busy, count, req[0], req[1], req[2]);
}
} // namespace

extern "C" void nx769j_opp_report(unsigned ready, unsigned active) {
    static unsigned sequence;
    static bool initialized, enabled, epssStarted;
    if (!ready) {
        for (auto &load : loads) load = {};
        return;
    }
    if (!initialized) {
        initialized = true;
        unsigned opt = 0;
        enabled = PE_parse_boot_argn("nx769j-opp-ro", &opt, sizeof(opt)) && opt == 1;
        if (!enabled) return;
        printf("NX769J OPP read-only mapping\n");
        tm = reinterpret_cast<Regs>(ml_io_map_with_prot(ts::Base, ts::Banks * ts::Stride, VM_PROT_READ));
    }
    if (!enabled) return;
    // An idle secondary can miss an entire timer or IPI interval. Only
    // EPSS needs that activity check. Never suppress a TSENS report for it.
    ++sequence;
    unsigned retries = 0;
    int temp[ts::Groups];
    for (unsigned i = 0; i < ts::Groups; ++i)
        temp[i] = tm ? ts::hottest(i, [](unsigned off) { return readReg(tm, off); }, retries) : ts::Missing;
    printf("NX769J THERM n=%u deciC=%d,%d,%d,%d gpu=%d retry=%u\n",
           sequence, temp[0], temp[1], temp[2], temp[3], temp[4], retries);

    if (!epssStarted) {
        if (!active || !tm) return;
        epssStarted = true;
        epss = reinterpret_cast<Regs>(ml_io_map_with_prot(kEpss, kDomains * kWindow, VM_PROT_READ));
        printf("NX769J OPP mapped epss=%d tm=%d\n", epss != nullptr, tm != nullptr);
    }
    if (epss) {
        int busy[kDomains] = {-1, -1, -1, -1};
        for (unsigned i = 0; i < kCpus; ++i) {
            const int b = loads[i].update(i);
            int &peak = busy[kLogicalDomain[i]];
            if (b > peak) peak = b;
        }
        for (unsigned i = 0; i < kDomains; ++i) domain(sequence, i, busy[i]);
    }
}
