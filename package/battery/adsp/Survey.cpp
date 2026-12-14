// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "Survey.h"
#include <pexpert/pexpert.h>
#include "ProxyPower.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_adsp_survey(void);

// The SMP worker owns this state. Reuse one mapping and check for late
// remote allocations without acknowledging any IRQ or advancing a FIFO.
extern "C" void nx769j_adsp_survey(void) {
    using namespace nx769j_power;
    static unsigned samples;
    static Smp2p link;
    static const volatile uint32_t *base;
    if (samples >= 12) return;
    if (++samples == 1) {
        base = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(SmemBase, SmemSize, VM_PROT_READ));
        printf("NX769J ADSP survey smem=%u\n", unsigned(base != nullptr));
    }
    SmemWindow window{base, SmemSize};
    auto reader = window.reader();
    Survey survey = {};
    const int rc = base ? survey.scan(reader) : HoujiSmemReadFailed;
    const auto event = survey.observe(link);
    const auto &c = survey.cursors;
    unsigned tx = (survey.valid & 12) == 12 && c.txValid(survey.sizes[3]);
    unsigned rx = (survey.valid & 20) == 20 && c.rxValid(survey.sizes[4]);
    printf("NX769J ADSP link n=%u rc=%d items=0x%x tx=%u,%u,%u rx=%u,%u,%u pending=%u slave=%u state=0x%x ready=%u restart=%u\n",
           samples, rc, survey.valid, tx, c.txTail, c.txHead, rx, c.rxTail, c.rxHead,
           rx ? c.rxBytes(survey.sizes[4]) : 0, unsigned(event.hasSlave), event.value,
           unsigned(event.ready), unsigned(event.restart));
    static bool lastLayout;
    const bool layout = survey.fifoLayout();
    if (samples == 1 || layout != lastLayout) {
        printf("NX769J ADSP fifo n=%u desc=0x%x tx=0x%x rx=0x%x layout=%u ro=1\n", samples,
               survey.offsets[Survey::Desc], survey.offsets[Survey::Tx], survey.offsets[Survey::Rx], unsigned(layout));
        lastLayout = layout;
    }
    if (samples != 1) return;
    printf("NX769J ADSP smem rc=%d reads=%u last=0x%x items=0x%x valid=0x%x slave=%u state=0x%x\n",
           rc, reader.reads, reader.last_offset, survey.present, survey.valid, unsigned(survey.hasSlave), survey.slave);
    printf("NX769J ADSP sizes in=%u out=%u desc=%u tx=%u rx=%u\n",
           survey.sizes[0], survey.sizes[1], survey.sizes[2], survey.sizes[3], survey.sizes[4]);
    // Separate budget and result. The global table can be absent even when
    // the private AP/ADSP descriptor is present.
    auto global = window.reader(BootBattery::MaxReads);
    BootBattery battery = {};
    const int status = base ? battery.scan(global) : HoujiSmemReadFailed;
    if (status)
        printf("NX769J BAT boot rc=%d reads=%u reason=%s global=0x%x uncached=%u cached=%u last=0x%x\n",
               status, global.reads, base ? battery.reason : "map-failed", battery.globalOffset,
               battery.headers.uncached, battery.headers.cached, global.last_offset);
    else
        printf("NX769J BAT boot rc=0 reads=%u mv=%d,%d,%d soc=%d,%d,%d\n", global.reads,
               battery.mv[0], battery.mv[1], battery.mv[2], battery.soc[0], battery.soc[1], battery.soc[2]);
    auto db = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(CmdDbBase, CmdDbSize, VM_PROT_READ));
    CmdDb words = {db, 0};
    Resource cx = {}, mx = {}, xo = {};
    const bool ok = words.find("lcx.lvl\0", 3, cx) && words.find("lmx.lvl\0", 3, mx) &&
                    words.find("xo.lvl\0\0", 3, xo);
    printf("NX769J ADSP cmd-db ok=%u reads=%u lcx=%u lmx=%u xo=%u\n",
           unsigned(ok), words.reads, cx.count, mx.count, xo.count);

    uint32_t staging = 0;
    if (!ok || !PE_parse_boot_argn("nx769j-adsp-stage", &staging, sizeof(staging)) || staging != 1) return;
    ProxyPlan plan = {};
    const bool resolved = plan.resolve(cx, mx, xo);
    auto rsc = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(AppsRsc::Base, AppsRsc::Size, VM_PROT_READ));
    AppsRsc apps = {};
    const bool known = rsc && apps.inspect([rsc](unsigned off) { return rsc[off / 4]; });
    printf("NX769J ADSP proxy ok=%u cx=%x,%u,%u mx=%x,%u,%u xo=%x rsc=%x valid=%u idle=0x%x pending=0x%x\n",
           unsigned(resolved), cx.address, plan.cxIndex, plan.cxLevel, mx.address, plan.mxIndex, plan.mxLevel,
           xo.address, apps.id, unsigned(known), apps.idle, apps.pending);
    auto ram = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(Aoss::Base, Aoss::Size, VM_PROT_READ));
    Aoss aoss = {};
    const auto state = ram ? aoss.inspect([ram](unsigned off) {
        const uint32_t value = ram[off / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return value;
    }) : Aoss::Invalid;
    printf("NX769J ADSP aoss status=%u map=%u magic=%x ver=%u up=0x%x box=0x%x size=%u pending=%u\n",
           unsigned(state), unsigned(ram != nullptr), aoss.magic, aoss.version, aoss.up,
           aoss.offset, aoss.size, aoss.pending);
}
