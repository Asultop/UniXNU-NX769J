/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host test for the kernel-side SM8650 GCC helpers. The test build supplies a
 * minimal IOKit/IOLocks.h declaration; the production Sm8650Gcc.c is compiled
 * unchanged against it, so the real compile path and both exported votes run. */
#include "Sm8650GeniUart.h"
#include "Sm8650QupDma.h"
#include <IOKit/IOLocks.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
struct HostIOLock { int depth; };
IOLock *IOLockAlloc(void) { return calloc(1, sizeof(struct HostIOLock)); }
void IOLockFree(IOLock *lock) { free(lock); }
void IOLockLock(IOLock *lock) { ((struct HostIOLock *)lock)->depth++; }
void IOLockUnlock(IOLock *lock) { struct HostIOLock *h = (struct HostIOLock *)lock; assert(h->depth > 0); h->depth--; }
int main(void) {
    volatile uint32_t bus = 0;
    assert(sm8650_geni_uart14_vote(&bus, true) && (bus & 0x40fu) == 0x40fu);
    assert(sm8650_geni_uart14_vote(&bus, true) && (bus & 0x40fu) == 0x40fu);
    assert(sm8650_geni_uart14_vote(&bus, false) && (bus & 0x40fu) == 0);
    assert(sm8650_geni_uart14_vote(&bus, true) && (bus & 0x40fu) == 0x40fu);
    volatile uint32_t gcc = 0x100;
    assert(sm8650_gcc_update32(&gcc, 0x3u, 0x1u) && gcc == 0x101);
    assert(!sm8650_gcc_update32(NULL, 0, 1));
    assert(sm8650_apps_smmu_lock());
    sm8650_apps_smmu_unlock();
    puts("PASS: SM8650 GCC UART14 shared vote and apps-SMMU lock compiled and ran against the production source");
    return 0;
}
