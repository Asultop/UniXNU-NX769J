// SPDX-License-Identifier: BSD-2-Clause-Patent
// Staged GT9916R service adapter. GoodixBus/GoodixTouch own the physical backend.
#include "Nx769jDriverManager.h"
#include "../touch/GoodixBus.h"
#include "../touch/GoodixDigitizer.h"
extern "C" int printf(const char *, ...);
extern "C" void nx769j_touch_start(void);
extern "C" int nx769j_touch_ready(void);
extern "C" uint32_t nx769j_touch_polls(void);
extern "C" void nx769j_touch_stop(void);
#ifdef NX769J_RESIDENT_IO
extern "C" int nx769j_resident_input_start(void);
#endif
static unsigned probed,started,published,retired;

static int contract(void) {
    return nx769j_touch::kMiso==48 && nx769j_touch::kMosi==49 &&
        nx769j_touch::kClk==50 && nx769j_touch::kCs==51 &&
        nx769j_touch::kIoSupply==28 && nx769j_touch::kReset==161 &&
        nx769j_touch::kIrq==162 && sizeof(nx769j_touch::DigitizerReport)==62;
}
static int advance(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)deadline;
    if (retired) return 0;
    if (stage==NX_DRIVER_PROBE) {
        if (probed || !contract()) return 0;
        probed=1;return 1;
    }
    if (!probed) return 0;
    if (stage==NX_DRIVER_POWER) return 0; // Marked SKIPPED: the backend owns L14B inside its ordered controller start.
    if (stage==NX_DRIVER_CONTROLLER) {
        if (started) return 0;
#ifdef NX769J_RESIDENT_IO
        if (!nx769j_resident_input_start()) return 0;
#endif
        started=1;nx769j_touch_start();
        return 1;
    }
    if (stage==NX_DRIVER_PROTOCOL || stage==NX_DRIVER_SERVICE || stage==NX_DRIVER_READY) {
        if (!nx769j_touch_ready()) return 0;
        if (stage==NX_DRIVER_SERVICE) __atomic_store_n(&published,1,__ATOMIC_RELEASE);
        if (stage==NX_DRIVER_READY) printf("NX769J TOUCH adapter=GT9916R gpio=48,49,50,51 irq=162 polls=%u acceptance=UNVERIFIED\n",nx769j_touch_polls());
        return stage!=NX_DRIVER_READY || __atomic_load_n(&published,__ATOMIC_ACQUIRE);
    }
    return 0;
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)stage;(void)deadline;
    nx769j_touch_stop();
    __atomic_store_n(&published,0,__ATOMIC_RELEASE);retired=1;
    return 1;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_touch_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_touch_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_touch={advance,quiesce,0};
#endif
