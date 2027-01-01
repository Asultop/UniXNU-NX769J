// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026 zorn port contributors. All rights reserved.
// See LICENSE.zorn. Adapted from ZornGen7HostRing26::beginPresentation and
// endPresentation (87a1a27) with the Z60U RAM25 strict_ring policy (aa70465).
// Append to the board's private NativeAdrenoPublish.cpp. All process VMs use
// this single submit object and issuer lock. Never call out while holding it.

namespace {
thread_t nx769jCopyOwner = nullptr;
}

// 1 permits an early CPU frame before publication, 2 leases the live issuer.
// 0 means retry on a later presenter tick. Negative rejects invalid state.
extern "C" int nx769j_gpu_begin_copy(uint32_t producer)
{
    if (!__atomic_load_n(&g.published, __ATOMIC_ACQUIRE)) return producer ? -1 : 1;
    if (!g.lock || !g.submit || !g.vm || !g.ring) return -1;
    const thread_t thread = current_thread();
    if (!thread || __atomic_load_n(&nx769jCopyOwner, __ATOMIC_ACQUIRE) == thread) return -1;
    if (!IOLockTryLock(g.lock)) return 0;
    const auto refuse = [](int result) { IOLockUnlock(g.lock); return result; };
    if (g.submit->defaultVm() != g.vm || g.vm->poisoned() || g.vm->unusable() ||
        g.submit->poisoned() || g.submit->preemptDead() || g.ring->poisoned()) return refuse(-1);

    // A CP timestamp may arrive before the unlocked CPU cache acquisition.
    // Do not retire jobs, poll or wait from the display worker.
    if (g.retire_in_flight || g.submit->outstanding()) return refuse(0);
    uint32_t tail = 0, completed = 0, done[2] = {};
    if (!g.submit->fenceProgress(&tail, &completed, done) || !tail ||
        producer > tail || completed > tail) return refuse(-1);
    if (completed < tail) return refuse(0);

    // With no active jobs the global prefix alone equals tail even if the
    // hardware word is stale. Verify the actual timestamp on each used ring.
    uint32_t issued0 = g.ring->lastSubmitted(), issued1 = 0;
    if (g.submit->preemption() &&
        !g.submit->bothRingsFencesLockFree(&issued0, &done[0], &issued1, &done[1])) return refuse(-1);
    if (tail != (issued0 > issued1 ? issued0 : issued1) ||
        done[0] > issued0 || done[1] > issued1) return refuse(-1);
    if (done[0] != issued0 || done[1] != issued1) return refuse(0);
    __atomic_store_n(&nx769jCopyOwner, thread, __ATOMIC_RELEASE);
    return 2;
}

extern "C" void nx769j_gpu_end_copy(void)
{
    const thread_t thread = current_thread();
    if (!thread || __atomic_load_n(&nx769jCopyOwner, __ATOMIC_ACQUIRE) != thread) return;
    __atomic_store_n(&nx769jCopyOwner, static_cast<thread_t>(nullptr), __ATOMIC_RELEASE);
    IOLockUnlock(g.lock);
}
