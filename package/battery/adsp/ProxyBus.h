// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included once from Survey.cpp. The UFS publication thread owns this pass.
#pragma once
#include "AdspBoot.h"
#include "AdspRails.h"
#include "Drv2.h"

extern "C" unsigned nx769j_adsp_power_ready(void);
namespace nx769j_power { Drv2 appsDrv2{}; }
namespace {
using namespace nx769j_power;
struct RailBus {
    volatile uint32_t *regs;
    unsigned triggers;
    uint32_t command, status, response;
    bool acquire(AdspVotes &) const { return regs && appsDrv2.acquire(Drv2::Adsp); }
    bool owned() const { return appsDrv2.owned(Drv2::Adsp); }
    unsigned touchAddress() const { return appsDrv2.touchAddress; }
    bool canRaise() const { return false; } // RAM51 failed the active ARC comparison.
    void release() const { appsDrv2.release(Drv2::Adsp); }
    uint32_t read(unsigned at) {
        const uint32_t value = regs[at / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        if (at == 0xfe0) status = value;
        if (at == 0xfe4) response = value;
        return value;
    }
    void write(unsigned at, uint32_t value) {
        if (at == 0xfc4 && (value & (1u << 24))) {
            ++triggers;
            command = read(0xfd8);
            response = status = ~0u;
        }
        regs[at / 4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    void delay(unsigned us) const { IODelay(us); }
};

// Query the firmware's supported operations, never infer ownership from a
// support bit. See qcom-scm.ko __qcom_scm_is_call_available and pas_supported.
struct ScmReply { int64_t status; uint64_t value; };
static ScmReply scmQuery(bool available, unsigned pas) {
    const uint64_t fn = available ? 0x42000601 : 0x42000207;
    // Availability takes an owner/service/command ID. The actual SMC
    // remains INFO_IS_CALL_AVAIL for all five operations.
    if (available ? !AdspBoot::knownCommand(pas) : (pas != AdspBoot::Dtb && pas != AdspBoot::Dsp))
        return {-1, 0};
    uint64_t first = fn, session = 0;
    unsigned busy = 0;
    for (unsigned resume = 0; resume < 128; ++resume) {
        register uint64_t x0 asm("x0") = first, x1 asm("x1") = 1;
        register uint64_t x2 asm("x2") = available ? (0x02000200u | pas) : pas, x3 asm("x3") = 0;
        register uint64_t x4 asm("x4") = 0, x5 asm("x5") = 0, x6 asm("x6") = session, x7 asm("x7") = 0;
        asm volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3), "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
                     :: "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "memory", "cc");
        if (x0 == 1) { first = 1; session = x6; continue; }
        if (int64_t(x0) == -12 && busy++ < 3) { first = fn; session = 0; IOSleep(30); continue; }
        return {int64_t(x0), x1};
    }
    return {-1000, 0};
}
static bool probePas() {
    const auto api = scmQuery(true, AdspBoot::Supported);
    ScmReply dtb{-1, 0}, dsp{-1, 0};
    if (!api.status && api.value == 1) {
        dtb = scmQuery(false, AdspBoot::Dtb);
        if (!dtb.status) dsp = scmQuery(false, AdspBoot::Dsp);
    }
    printf("NX769J ADSP support api=%lld,%llx dtb=%lld,%llx dsp=%lld,%llx submitted=0\n",
           (long long)api.status, (unsigned long long)api.value, (long long)dtb.status,
           (unsigned long long)dtb.value, (long long)dsp.status, (unsigned long long)dsp.value);
    if (dtb.status || dsp.status || dtb.value != 1 || dsp.value != 1) return false;
    const auto caps = AdspBoot::capabilities([](unsigned op) { return scmQuery(true, op); });
    printf("NX769J ADSP calls checked=%x available=%x failed=%u rc=%lld value=%llx submitted=0\n",
           caps.checked, caps.available, caps.failed, (long long)caps.status, (unsigned long long)caps.value);
    return caps.complete();
}
} // namespace
