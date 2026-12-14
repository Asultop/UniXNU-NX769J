// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "Survey.h"
#include "CmdDb.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_adsp_survey(void);

namespace {
int readWord(void *ctx, uint32_t off, uint32_t *value) {
    *value = static_cast<const volatile uint32_t *>(ctx)[off / 4];
    __asm__ volatile("dmb oshld" ::: "memory");
    return 1;
}
} // namespace

// The SMP worker owns this state. Reuse one mapping and check for late
// remote allocations without acknowledging any IRQ or advancing a FIFO.
extern "C" void nx769j_adsp_survey(void) {
    using namespace nx769j_power;
    static unsigned samples;
    static Smp2p link;
    static void *base;
    if (samples >= 12) return;
    if (++samples == 1) {
        base = reinterpret_cast<void *>(ml_io_map_with_prot(SmemBase, SmemSize, VM_PROT_READ));
        printf("NX769J ADSP survey smem=%u\n", unsigned(base != nullptr));
    }
    HoujiSmemReader reader = {readWord, base, SmemSize, 0, 8192, 0, 0};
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
    if (samples != 1) return;
    printf("NX769J ADSP smem rc=%d reads=%u last=0x%x items=0x%x valid=0x%x slave=%u state=0x%x\n",
           rc, reader.reads, reader.last_offset, survey.present, survey.valid, unsigned(survey.hasSlave), survey.slave);
    printf("NX769J ADSP sizes in=%u out=%u desc=%u tx=%u rx=%u\n",
           survey.sizes[0], survey.sizes[1], survey.sizes[2], survey.sizes[3], survey.sizes[4]);
    // Separate budget and result. The global table can be absent even when
    // the private AP/ADSP descriptor is present.
    HoujiSmemReader global = {readWord, base, SmemSize, 0, BootBattery::MaxReads, 0, 0};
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
}
