// SPDX-License-Identifier: BSD-2-Clause-Patent
// Adapted from JerkGPF/UniXNU-tb710fu-ipados, ipados-27,
// bf1f2570c52d35c55e71b088f0ab0604bdd43ba5, package/Tb710fuA750/.
// Tb710fuA750Driver.cpp (86b898b02e4b4ee7094f192c1698ec2eea219043)
// Tb710fuA750CpSource.h (f73dc3ef2afbb3e82347c26bef6fd09ecb931014)
// ShengGmuSource.h (575556c4fafa31f8ddbc370e94f944e90e551b56)
// Origin-Commit: breezeczz/UniXNU-caihong@5052611
// Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
// This adaptation runs all GPU MMIO in the serialized completion thread.
// Each wake generation belongs to a stack waiter under the NX publisher lock.
/*
Copyright (c) 2026, UniXNU contributors. All rights reserved.

SPDX-License-Identifier: BSD-2-Clause-Patent

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

Subject to the terms and conditions of this license, each copyright holder
and contributor hereby grants to those receiving rights under this license
a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable
(except for failure to satisfy the conditions of this license) patent
license to make, have made, use, offer to sell, sell, import, and otherwise
transfer this software, where such license applies only to those patent
claims, already acquired or hereafter acquired, licensable by such copyright
holder or contributor that are necessarily infringed by:

(a) their Contribution(s) (the licensed copyrights of copyright holders and
    non-copyrightable additions of contributors, in source or binary form)
    alone; or

(b) combination of their Contribution(s) with the work of authorship to
    which such Contribution(s) was added by such copyright holder or
    contributor, if, at the time the Contribution is added, such addition
    causes such combination to be necessarily infringed. The patent license
    shall not apply to any other combinations which include the
    Contribution.

Except as expressly stated above, no rights or licenses from any copyright
holder or contributor is granted under this license, whether expressly, by
implication, estoppel or otherwise.

DISCLAIMER

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDERS OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
*/

namespace tb710 {
constexpr unsigned kGpuIrqSpi=332u;
constexpr unsigned kIrqMask=0x33d283c2u;
constexpr unsigned kCm3Fault=(1u<<15)|(1u<<23);
static_assert(kGpuIrqSpi==300+32 && (kIrqMask&Cp)==Cp && kIrqMask==A750Mask);

// Reads use the same dword coordinates as hfiCoreRead32 in Tb710fuA750Driver.
// The KGSL bit 15 and the existing NX Linux bit 23 both inhibit this route.
static bool hfiHealthy() {
    uint32_t reset=0, ready=0, ao=0, cm3=0;
    return !nx769j_gpu::gmuRead(0x1f800,&reset) && reset==0 &&
           !nx769j_gpu::gmuRead(0x1f980,&ready) && ready!=UINT32_MAX && (ready&1u) &&
           !nx769j_gpu::gmuRead(0x23b05,&ao) && !(ao&0x29u) &&
           !nx769j_gpu::gmuRead(0x1f992,&cm3) && !(cm3&kCm3Fault);
}

struct Counts {
    unsigned delivered, foreign, faults, acknowledged;
    unsigned registered, raced, awakened, expired, refused;
};
static Counts totals;
static void count(unsigned &v) { __atomic_add_fetch(&v,1u,__ATOMIC_RELAXED); }
static unsigned sample(unsigned &v) { return __atomic_load_n(&v,__ATOMIC_RELAXED); }

// TB checks (gpuIrq & 7) == 3 after enabling a level Group 1 line.
// NX claims that same SPI disabled, checks 1, then separately verifies
// ISENABLER using the exclusive ArmCpu owner before serving any waiter.
static bool registerMasked(void (*handler)(void *),uint32_t &gpuIrq,uint64_t &affinity) {
    const IOReturn kr=nx769j_gpu_spi_claim(handler,&gpuIrq,&affinity);
    return kr==kIOReturnSuccess;
}
static bool routeValid(uint32_t gpuIrq) {
    return (gpuIrq&7u)==1u && gpuIrq==0xa001u;
}

// The TB raw/active split is retained. No other owner can consume faults
// on this exclusive line. Leave foreign and mixed sources latched and mask
// on the first observation rather than clearing them or retrying 64 IRQs.
static bool readStatus(uint32_t &st,Guard &guard) {
    if (!guard.power()) return false;
    uint32_t mask=0, raw=0;
    if (nx769j_gpu::gpuRead32(nullptr,Mask,&mask) || mask!=kIrqMask ||
        nx769j_gpu::gpuRead32(nullptr,Status,&raw) || raw==UINT32_MAX) {
        count(totals.faults);
        return guard.fail(BadSource);
    }
    st=raw&kIrqMask;
    if (raw!=st || (st && st!=Cp)) {
        count(totals.foreign);
        return guard.fail(BadSource);
    }
    return true;
}

// A single posted W1C uses the bits observed under g.lock. A further write
// could swallow a later timestamp. Keep the level masked through readback.
static bool acknowledge(uint32_t st,Guard &guard) {
    if (st!=Cp) return guard.fail(BadSource);
    if (!guard.power()) return false;
    if (nx769j_gpu_admission_closed()) return guard.fail(Closing);
    if (nx769j_gpu::gpuWrite32(nullptr,Clear,st)) return guard.fail(WriteFailed);
    __builtin_arm_dsb(0xf);
    for (;;) {
        uint32_t after=~0u;
        if (!readStatus(after,guard)) return false;
        if (!after) {
            count(totals.acknowledged);
            return true;
        }
        if (!guard.retry(Asserted)) return false;
    }
}

// Both publication and shutdown disarm under wake_lock, increment this
// waiter's generation, then wake only this waiter's event. The caller owns
// the record until the existing wake_lock-protected unlink.
static bool wait(FenceWaiter &self,uint64_t began,uint64_t timeout,unsigned &budget,bool &slept) {
    if (!budget || !active()) return false;
    if (!ml_get_interrupts_enabled() || ml_at_interrupt_context() || get_preemption_level()!=0) {
        count(totals.refused);
        return false;
    }
    IOLockLock(g.wake_lock);
    const bool armed=self.armed && active();
    const uint32_t gen=__atomic_load_n(&self.nxGeneration,__ATOMIC_ACQUIRE);
    IOLockUnlock(g.wake_lock);
    if (!armed) return true;
    const uint64_t elapsed=g.clock.now_us(g.clock.cookie)-began;
    if (elapsed>=timeout) return true;
    const uint64_t left=timeout-elapsed;
    const uint32_t us=left>200 ? 200u : uint32_t(left);
    const auto result=assert_wait_timeout(event_t(&self),THREAD_UNINT,us,NSEC_PER_USEC);
    if (result!=THREAD_WAITING) {
        count(totals.refused);
        budget=0;
        return true;
    }
    count(totals.registered);
    // TB rechecks after registering. A concurrent wake either changes gen
    // before this check or satisfies the already registered event.
    if (__atomic_load_n(&self.nxGeneration,__ATOMIC_ACQUIRE)!=gen || !active()) {
        (void)clear_wait(current_thread(),THREAD_AWAKENED);
        count(totals.raced);
        return true;
    }
    slept=true;
    __atomic_add_fetch(&slices,1u,__ATOMIC_RELAXED);
    const auto why=thread_block(THREAD_CONTINUE_NULL);
    if (why==THREAD_TIMED_OUT) {
        count(totals.expired);
        if (!--budget) __atomic_add_fetch(&fallbacks,1u,__ATOMIC_RELAXED);
    } else if (why==THREAD_AWAKENED) {
        count(totals.awakened);
    } else {
        count(totals.refused);
        budget=0;
    }
    return true;
}

static void report() {
    printf("NX769J TBIRQ irq=%u ack=%u foreign=%u faults=%u wait=%u race=%u wake=%u timeout=%u refused=%u\n",
        sample(totals.delivered),sample(totals.acknowledged),sample(totals.foreign),sample(totals.faults),
        sample(totals.registered),sample(totals.raced),sample(totals.awakened),sample(totals.expired),
        sample(totals.refused));
}
} // namespace tb710
