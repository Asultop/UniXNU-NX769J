// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included inside the staged NativeGOPPresenter. No GPU lock or callback
// that can sleep is allowed under the presenter gate.
private:
    uint64_t terminalSequence = 0;
public:
    void closeHandoff() {
        IOLockLock(gate);
        gpuClient = false;
        if (online && swap.offered) terminalSequence = swap.sequence;
        IOLockUnlock(gate);
    }

    template<class Safe, class Notify>
    bool retireHandoff(void *display, Safe safe, Notify notify) {
        IOLockLock(gate);
        if (!online || !terminalSequence || !swap.offered || gpuClient ||
            swap.display != display || swap.sequence != terminalSequence ||
            !safe(terminalSequence, swap.delivered)) {
            IOLockUnlock(gate);
            return false;
        }
        auto done = swap;
        swap = {};
        terminalSequence = 0;
        IOLockUnlock(gate);
        OSSafeReleaseNULL(done.map);
        if (done.memory) done.memory->release();
        __atomic_fetch_add(&native_gop_gpu_abandoned, 1, __ATOMIC_RELAXED);
        // Only this retirement has a terminal sequence and proof that
        // no writer remains. Generic abandonSwap() also reports Aborted.
        notify(done.display);
        return true;
    }
