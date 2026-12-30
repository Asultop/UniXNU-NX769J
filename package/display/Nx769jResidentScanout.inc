// SPDX-License-Identifier: BSD-2-Clause-Patent
// The AppleCLCD copy work loop is the only owner. The timer reads wake
// and the status worker reads counters. Neither one touches MMIO or pages.
namespace latch = nx769j_direct_latch;
static_assert(slotBase == latch::kSlot0 && slotStep == 0xa90000 &&
              frameBytes <= slotStep && slotBase + 3 * slotStep <= 0xe6440000ULL);

struct ResidentScanout {
    bool requested = false, disabled = false, paused = false, restoring = false, repainted = false;
    bool wake = false, retryArmed = false;
    IOMemoryMap *mdss = nullptr, *maps[3] = {};
    uintptr_t gop = 0;
    // front is still in use until a *later* post has been confirmed. A
    // shadow register for pending does not give front back to the GPU.
    int front = -1, pending = -1, lease = -1;
    unsigned next = 0, misses = 0, posted = 0, confirmed = 0;
    latch::Observation proof{}, resumeProof{};
    uint64_t postedAt = 0, gpuDone = 0, rateStart = 0;
    unsigned rateFrames = 0;
    struct Timing { uint64_t queued, first, ready, done; } timing{};
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
    nx769j_tb710_dpu::Scanout tbDpu{};
    bool tbFault = false, tbRepair = false;
#endif

    // The copy loop samples only a completed offscreen lease. Keep the
    // last confirmed samples in a separate bank while a flip is pending.
    // The output contains a change flag only. Never export RGB values.
    struct SampleDelta {
        bool enabled = false;
        int baseline = -1, staged = -1;
        unsigned bank = 0, change = 2;
        uint32_t samples[2][24] = {};

        void reset() { baseline = staged = -1; }

        void stage(int frontSlot, int slot, const volatile uint32_t *page) {
            // A fixed subset of the 2790-point proof, away from status and dock.
            // Each aligned load reads one pixel. Ignore the alpha channel.
            constexpr unsigned rows[] = {352, 864, 1344, 1840};
            unsigned i = 0;
            uint32_t difference = 0;
            for (unsigned y : rows) {
                for (unsigned x = 80; x <= 1040; x += 192, ++i) {
                    const uint32_t rgb = page[y * 1116 + x] & 0x00ffffffu;
                    difference |= rgb ^ samples[bank][i];
                    samples[bank ^ 1u][i] = rgb;
                }
            }
            change = baseline < 0 || frontSlot != baseline ? 2u : unsigned(difference != 0);
            staged = slot;
        }

        unsigned confirm(int slot) {
            if (slot < 0 || slot != staged) { reset(); return 2; }
            bank ^= 1u;
            baseline = slot;
            staged = -1;
            return change;
        }
    } delta{};

    static uint32_t address(int slot) {
        return slot < 0 ? latch::kSplash : uint32_t(slotBase + unsigned(slot) * slotStep);
    }

    static unsigned long long us(uint64_t ticks) {
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(ticks, &ns);
        return ns / 1000;
    }

    static void barrier() {
#if defined(__aarch64__)
        __asm__ volatile("dsb sy" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    uintptr_t pixels(int slot) const {
        return slot < 0 ? gop : maps[slot]->getVirtualAddress();
    }

    struct Read {
        volatile uint32_t *regs;
        uint32_t operator()(uint32_t offset) const { return regs[offset / 4]; }
        void write(uint32_t offset, uint32_t value) const {
            regs[offset / 4] = value;
            barrier();
        }
    };

    Read reader() const {
        return {reinterpret_cast<volatile uint32_t *>(mdss->getVirtualAddress())};
    }

#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
    void tbDisable(unsigned reason) {
        if (!tbFault) nx_tb::disable(reason);
        tbFault = true;
    }

    // The linear sidecar remains owned by the same front/pending index.
    // A pixel sample or capture is valid only for an observed front.
    bool pageReady() const {
        if (!tbDpu.active()) return latch::pageReady(reader(), address(front));
        return front >= 0 && pending < 0 && !restoring && nx_tb::mapped() &&
            tbDpu.frontSlot() == int(nx769j_tb710_dpu::kFirstSlot) + front && tbDpu.active(reader());
    }

    // After a failed compressed latch, repeat the same frame in linear
    // format. No second GPU offer, source read, counter increment or page
    // release is permitted here. An uncertain shadow waits for another tick.
    void tbReturnLinear() {
        if (pending < 0 || tbDpu.restoring() || nx769j_dpu_pipe_mask() != latch::kPipeMask) return;
        if (tbDpu.restore(reader(), address(pending))) {
            proof = tbDpu.proof();
            retryArmed = false;
        }
    }
#endif

    void stop(const char *reason) {
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
        nx769j_tb_latch(0);
#endif
        if (!disabled)
            printf("NX769J DIRECT off=%s front=%d pending=%d lease=%d\n", reason, front, pending, lease);
        delta.reset();
        disabled = true;
        paused = retryArmed = false;
        resumeProof = {};
    }

    static bool modeReady() {
        return nx769j_dpu_pipe_mask() == latch::kPipeMask && native_legacy_refresh_hz() == 120;
    }

    // A mode change alone revokes future posts. It cannot retire the
    // current writer, a posted flip, or a return to the firmware page.
    void pauseMode() {
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
        nx769j_tb_latch(0);
#endif
        if (disabled || !requested) return;
        if (!paused)
            printf("NX769J DIRECT paused front=%d pending=%d lease=%d\n", front, pending, lease);
        delta.reset();
        paused = true;
        retryArmed = false;
        resumeProof = {};
        rateStart = 0;
    }

    static bool tagsIdle() {
        return !__atomic_load_n(&reservedSlot, __ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&askedSlot, __ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&completedSlot, __ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&issuedSequence, __ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&slotBusy, __ATOMIC_ACQUIRE) &&
            !__atomic_load_n(&directOff, __ATOMIC_ACQUIRE);
    }

    static bool map(IOMemoryMap *&view, uint32_t base, uint32_t bytes, bool recheck) {
        if (view && !recheck) return true;
        if (!view) view = mapDevice(base, bytes);
        if (view && view->getPhysicalAddress() == base && view->getLength() >= bytes &&
            view->getVirtualAddress() && !(view->getVirtualAddress() & 3u)) return true;
        OSSafeReleaseNULL(view);
        return false;
    }

    // With an outstanding FLUSH the shadow may show either retained
    // page. Only the third page is writable. No such sample retires a flip.
    bool canLease() const {
        auto read = reader();
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        if (tbDpu.active()) {
            if (tbRepair || tbFault || !nx_tb::mapped() ||
                tbDpu.pinned(nx769j_tb710_dpu::kFirstSlot + next)) return false;
            return pending < 0 ? pageReady() : tbDpu.owned(read, true);
        }
#endif
        if (pending < 0) return latch::pageReady(read, address(front));
        const auto source = latch::frameSource(read(latch::kAutoRefresh), read(latch::kIntfConfig));
        if (!source || read(latch::kFlush) == UINT32_MAX) return false;
        const uint32_t frame = read(source);
        const uint32_t page = read(latch::kVig0 + 0x14);
        return frame != UINT32_MAX && (page == address(front) || page == address(pending)) &&
            read(latch::kVig1 + 0x14) == page &&
            read(latch::kVig0 + 0x24) == latch::kStride && read(latch::kVig1 + 0x24) == latch::kStride &&
            read(latch::kVig0 + 0x14) == page && read(latch::kVig1 + 0x14) == page &&
            latch::frameSource(read(latch::kAutoRefresh), read(latch::kIntfConfig)) == source &&
            read(source) == frame;
    }

    // False defers the head without sending any offer. True with no
    // lease allows the ordinary staging worker to consume the offer.
    bool prepare(uintptr_t firmware) {
        if (restoring || lease >= 0) return false;
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        if (tbDpu.active() && nx769j_dpu_pipe_mask() == latch::kPipeMask &&
            (tbFault || tbRepair || !nx_tb::mapped() || !tbDpu.check(reader()))) {
            tbDisable(0x100);
            __atomic_store_n(&wake, true, __ATOMIC_RELEASE);
            return false;
        }
#endif
        if (!requested || disabled || __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED) < 3)
            return true;
        if (!firmware || (firmware & 3u) || (gop && gop != firmware)) {
            stop("mapping");
            return true;
        }
        gop = firmware;
        if (!modeReady()) {
            pauseMode();
            return requireGop();
        }
        if (paused && !requireGop()) return false;
        if (!map(mdss, 0x0ae00000, latch::kMdssBytes, paused)) {
            stop("mapping");
            return true;
        }
        if (paused) {
            // Observe a fresh edge on the stable GOP page at the restored
            // rate. Keep staging in the meantime. No timer or extra FLUSH.
            if (!tagsIdle()) { stop("ownership"); return true; }
            auto read = reader();
            if (!latch::splashReady(read)) {
                resumeProof = {};
                if (++misses >= 3) stop("ownership");
                return true;
            }
            misses = 0;
            if (!resumeProof.posted) { resumeProof.arm(read); return true; }
            if (!resumeProof.confirm(read, latch::kSplash, nullptr)) return true;
            if (!modeReady()) { pauseMode(); return true; }
            // Check every cached page before rotation can use it again.
            for (unsigned i = 0; i < 3; ++i) {
                if (maps[i] && i != next && !map(maps[i], address(int(i)), frameBytes, true)) {
                    stop("page");
                    return true;
                }
            }
        }
        const unsigned slot = next;
        if (int(slot) == front || int(slot) == pending ||
            !map(maps[slot], address(int(slot)), frameBytes, paused)) {
            stop("page");
            return true;
        }
        if (!canLease()) {
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            if (tbDpu.active() && pending >= 0) return false;
#endif
            if (++misses < 3) return false;
            stop("ownership");
            return true;
        }
        misses = 0;
        if (paused && !modeReady()) { pauseMode(); return true; }
        if (paused && !tagsIdle()) { stop("ownership"); return true; }
        if (!nx769j_gc_reserve(slot)) {
            stop("reserve");
            return true;
        }
        lease = int(slot);
        gpuDone = 0;
        if (paused) {
            paused = false;
            resumeProof = {};
            printf("NX769J DIRECT resumed slot=%u\n", slot);
        }
        return true;
    }

    void cancel() {
        if (lease >= 0) nx769j_gc_release_slot();
        lease = -1;
    }

    bool cancelClosed() {
        const unsigned key = unsigned(lease) + 1;
        const unsigned asked = __atomic_load_n(&askedSlot, __ATOMIC_ACQUIRE);
        if (lease < 0 || lease >= 3 || lease == front || lease == pending ||
            __atomic_load_n(&reservedSlot, __ATOMIC_ACQUIRE) != key ||
            (asked && asked != key) ||
            __atomic_load_n(&slotBusy, __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&completedSlot, __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&issuedSequence, __ATOMIC_ACQUIRE)) {
            stop("ownership");
            return false;
        }
        // No completedSlot exists for a cancelled offer. release_slot()
        // clears the reservation and returns -1, never a presentable page.
        cancel();
        gpuDone = 0;
        return true;
    }

    // Caller has received the matching completion. A late reply never
    // reaches here. Keep a completed successor off screen until the prior
    // post settles, even if the VIG registers already match it.
    enum class Result { Wait, Posted, Staging, Cpu };
    Result submit(bool converted, const nx769j_resident::CopyTrace *trace, uint64_t queued) {
        const int slot = lease;
        const unsigned done = __atomic_load_n(&completedSlot, __ATOMIC_ACQUIRE);
        if (!converted || done != unsigned(slot + 1)) {
            stop("reply");
            cancel();
            return converted && !done ? Result::Staging : Result::Cpu;
        }
        // Measure the matching reply before a late hardware poll or
        // preview on this loop can add its own delay to the GPU interval.
        if (!gpuDone) gpuDone = swap.replied;
        if (!modeReady()) pauseMode();
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        if (tbDpu.active() && (pending >= 0 || restoring)) return Result::Wait;
#endif
        if (!disabled && (pending >= 0 || restoring)) return Result::Wait;
        if (paused) {
            // The matching reply closes the old writer. Discard that
            // conversion and let the original input take the fenced CPU path.
            if (nx769j_gc_release_slot() != slot) stop("reply");
            lease = -1;
            return Result::Cpu;
        }
        if (!disabled && slot != front) {
            auto read = reader();
            nx769j_check_pixels(unsigned(slot), reinterpret_cast<const volatile uint32_t *>(pixels(slot)), false);
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            const bool ready = pageReady();
#endif
#ifdef NX769J_GOP_CLIENT_CLOSE
            if (delta.enabled) {
                // beginCounters clears the retirement record for every delivered
                // offer. Only an exact format-5 ticket can republish it.
                delta.staged = -1;
                const uint64_t retired = __atomic_load_n(&nxRetiredSequence, __ATOMIC_ACQUIRE);
                if (slot >= 0 && slot < 3 && slot != pending && !restoring && !swap.retiredClose &&
                    retired && retired == __atomic_load_n(&gcTimedSequence, __ATOMIC_ACQUIRE) &&
                    __atomic_load_n(&nxRetiredTicket, __ATOMIC_RELAXED) &&
                    !__atomic_load_n(&issuedSequence, __ATOMIC_ACQUIRE) &&
                    !__atomic_load_n(&slotBusy, __ATOMIC_ACQUIRE) &&
                    __atomic_load_n(&reservedSlot, __ATOMIC_ACQUIRE) == done &&
                    __atomic_load_n(&askedSlot, __ATOMIC_ACQUIRE) == done &&
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
                    ready) {
#else
                    latch::pageReady(read, address(front))) {
#endif
                    barrier();
                    delta.stage(front, slot, reinterpret_cast<const volatile uint32_t *>(pixels(slot)));
                }
            }
#endif
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            nx769j_tb710_dpu::Surface surface{};
            const bool compressed = ready && !tbFault && nx_tb::mapped() &&
                nx_tb::take(unsigned(slot), surface);
            if (!ready) {
#else
            if (!latch::pageReady(read, address(front))) {
#endif
                if (++misses < 3) return Result::Wait;
            } else if (nx769j_gc_release_slot() == slot) {
                lease = -1;
                misses = 0;
                timing = trace ? Timing{queued, trace->first, trace->prepared, gpuDone} : Timing{};
                barrier();
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
                bool issued = false;
                if (compressed) {
                    if (surface.iova == nx769j_tb710_dpu::iova(nx769j_tb710_dpu::kFirstSlot + unsigned(slot)) &&
                        nx_tb::mapped() && tbDpu.post(read, address(front), surface)) issued = true;
                    else tbDisable(0x101);
                }
                if (!issued && tbDpu.active()) {
                    // The trial ended or admission failed. Switch directly
                    // to this completed sidecar in a single paired FLUSH.
                    if (!tbDpu.restore(read, address(slot))) {
                        tbDisable(0x102);
                        stop("ubwc-restore");
                        return Result::Cpu;
                    }
                    issued = true;
                }
                if (issued) proof = tbDpu.proof();
                else {
                    if (compressed && !latch::pageReady(read, address(front))) {
                        stop("ubwc-preflight");
                        return Result::Cpu;
                    }
#endif
                read.write(latch::kVig0 + 0x14, address(slot));
                read.write(latch::kVig1 + 0x14, address(slot));
                read.write(latch::kFlush, latch::kPipeMask);
                proof.arm(read);
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
                }
#endif
                pending = slot;
                retryArmed = false;
                next = unsigned(slot + 1) % 3;
                postedAt = mach_absolute_time();
                __atomic_add_fetch(&posted, 1u, __ATOMIC_RELAXED);
                __atomic_store_n(&wake, true, __ATOMIC_RELEASE);
                return Result::Posted;
            } else lease = -1;
        }
        stop("post");
        cancel();
        return Result::Cpu;
    }

    // A return to GOP has its own proof. Preserve both page pins if a
    // stalled or torn pair cannot be restored safely. The next VSync
    // retries the preflight, never a FLUSH that was already issued.
    bool requireGop() {
        if (restoring || pending >= 0 || lease >= 0) return false;
        if (front < 0) return true;
        beginRestore();
        return false;
    }

    void beginRestore() {
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
        nx769j_tb_latch(0);
#endif
        delta.reset();
        restoring = true;
        repainted = false;
        rateStart = 0;
        proof = {};
        __atomic_store_n(&wake, true, __ATOMIC_RELEASE);
        postRestore();
    }

    void postRestore() {
        if (proof.posted || nx769j_dpu_pipe_mask() != latch::kPipeMask) return;
        auto read = reader();
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        if (tbDpu.active()) {
            if (!tbDpu.owned(read)) return;
            if (front >= 0 && !repainted) {
                memcpy(reinterpret_cast<void *>(gop),
                       reinterpret_cast<const void *>(pixels(pending >= 0 ? pending : front)), frameBytes);
                barrier();
                repainted = true;
            }
            if (tbDpu.restore(read, latch::kSplash)) proof = tbDpu.proof();
            return;
        }
#endif
        const uint32_t page = read(latch::kVig0 + 0x14);
        if ((page != address(front) && (pending < 0 || page != address(pending))) ||
            !latch::pageReady(read, page)) return;
        // A partial BGRA update must start with the latest full frame.
        // If the initial flip is uncertain, GOP may still be fetched.
        // In that case defer repaint until the restore is confirmed.
        if (front >= 0 && !repainted) {
            memcpy(reinterpret_cast<void *>(gop),
                   reinterpret_cast<const void *>(pixels(pending >= 0 ? pending : front)), frameBytes);
            barrier();
            repainted = true;
            if (!latch::pageReady(read, page)) return;
        }
        auto write = [&](uint32_t offset, uint32_t value) { read.write(offset, value); };
        latch::postWhenIdle(read, write, latch::kSplash, proof);
    }

    void latched(uint32_t frame, uint64_t now) {
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
        nx769j_tb_latch(!disabled && !paused && !restoring && requested ? now : 0);
#endif
        const unsigned n = __atomic_add_fetch(&confirmed, 1u, __ATOMIC_RELAXED);
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        nx_tb::flip(tbDpu.active(), unsigned(front), tbDpu.errors(), n);
#endif
        // Also commit untraced DIRECT flips so the first interactive latch
        // has a real predecessor. A missing sample breaks the comparison.
        const unsigned change = delta.enabled ? delta.confirm(front) : 2u;
        if (!rateStart) { rateStart = now; rateFrames = 0; }
        else ++rateFrames;
        if (n <= 3 || rateFrames == 60) {
            // Measure completed flips over device time, including idle gaps.
            const auto elapsed = us(now - rateStart);
            printf("NX769J DIRECT confirmed=%u slot=%d frame=%u us=%llu post_us=%llu panel_hz=%u intervals=%u fps_milli=%llu\n",
                   n, front, frame, us(now), us(now - postedAt), native_legacy_refresh_hz(),
                   rateFrames, elapsed ? rateFrames * 1000000000ULL / elapsed : 0ULL);
            if (rateFrames == 60) { rateFrames = 0; rateStart = now; }
        }
        if (timing.queued && timing.queued <= timing.first && timing.first <= timing.ready &&
            timing.ready <= timing.done && timing.done <= postedAt) {
            printf("NX769J TL l n=%u frame=%u us=%llu fence=%u gpu=%u copy=0 swap=%llu\n",
                   n, frame, us(now), unsigned(us(timing.ready - timing.first)),
                   unsigned(us(timing.done - timing.ready)), us(timing.queued));
            if (delta.enabled)
                printf("NX769J TL d n=%u enter=%llu fenced=%llu ready=%llu posted=%llu change=%u\n",
                       n, us(timing.first), us(timing.ready), us(timing.done), us(postedAt), change);
            else
                printf("NX769J TL d n=%u enter=%llu fenced=%llu ready=%llu posted=%llu\n",
                       n, us(timing.first), us(timing.ready), us(timing.done), us(postedAt));
        }
        const auto *page = reinterpret_cast<const uint32_t *>(pixels(front));
        nx769j_check_pixels(unsigned(front), page, true);
        const uint32_t copy = __atomic_load_n(&previewCopies, __ATOMIC_RELAXED) + 1;
        if (!nx769j_preview_mini(page, copy, now)) {
            IOLockLock(swap.gate);
            if (!swap.input) {
                deferredPage = page;
                deferredCopy = copy;
                __atomic_store_n(&deferredStore, now, __ATOMIC_RELEASE);
            }
            IOLockUnlock(swap.gate);
        }
        samplePreview(pixels(front));
    }

    // Run even with an empty input queue. A timer tick is only a prompt
    // to look at the hardware, never a substitute for a post-flush edge.
    void poll() {
        if ((front >= 0 || pending >= 0 || lease >= 0 || paused) && !disabled && !modeReady())
            pauseMode();
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        if (!restoring && pending < 0 && front >= 0 && tbDpu.active() &&
            nx769j_dpu_pipe_mask() == latch::kPipeMask &&
            (tbFault || !nx_tb::mapped() || !tbDpu.check(reader()))) {
            // A fault first seen on an already confirmed frame requires
            // a new edge but must not count that frame a second time.
            tbDisable(0x103);
            tbRepair = true;
            pending = front;
            postedAt = mach_absolute_time();
            __atomic_store_n(&wake, true, __ATOMIC_RELEASE);
        }
#endif
        if (!restoring && pending < 0) {
            if (paused && front >= 0 && lease < 0) beginRestore();
            return;
        }
        uint32_t frame = 0;
        const bool paired = nx769j_dpu_pipe_mask() == latch::kPipeMask;
        if (restoring) {
            if (!proof.posted) { postRestore(); return; }
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            if (tbDpu.active()) {
                if (!paired || !tbDpu.restoring() || !tbDpu.confirm(reader(), &frame)) return;
            } else
#endif
            if (!paired || !proof.confirm(reader(), latch::kSplash, &frame)) return;
            if (front < 0 && pending >= 0) {
                memcpy(reinterpret_cast<void *>(gop), reinterpret_cast<const void *>(pixels(pending)), frameBytes);
                barrier();
            }
            front = pending = -1;
            restoring = false;
            printf("NX769J DIRECT restored frame=%u off=%u\n", frame, unsigned(disabled));
        } else {
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            if (tbDpu.active()) {
                if (!paired) {
                    if (us(mach_absolute_time() - postedAt) >= 50000) tbDisable(0x106);
                    return;
                }
                if (!tbDpu.restoring() && (tbFault || !nx_tb::mapped())) {
                    tbDisable(0x104);
                    tbReturnLinear();
                    return;
                }
                // The SMMU owner can be mapping a separate lease. A busy
                // try-lock is inconclusive, never an excuse to retire this one.
                if (!tbDpu.restoring() && !nx_tb::live(unsigned(pending))) {
                    if (us(mach_absolute_time() - postedAt) >= 50000) {
                        tbDisable(0x107);
                        tbReturnLinear();
                    }
                    return;
                }
                if (!tbDpu.confirm(reader(), &frame)) {
                    proof = tbDpu.proof();
                    if (tbDpu.errors() || us(mach_absolute_time() - postedAt) >= 50000) {
                        tbDisable(tbDpu.errors() ? 0x105 : 0x106);
                        tbReturnLinear();
                    }
                    return;
                }
                if (tbDpu.errors()) tbDisable(0x105);
                if (tbRepair) {
                    tbRepair = false;
                    pending = -1;
                    if (paused && lease < 0) { beginRestore(); return; }
                    __atomic_store_n(&wake, false, __ATOMIC_RELEASE);
                    return;
                }
            } else
#endif
            if (!paired || !proof.confirm(reader(), address(pending), &frame)) {
                if (us(mach_absolute_time() - postedAt) >= 50000) {
                    stop("timeout");
                    beginRestore();
                }
                return;
            }
            front = pending;
            pending = -1;
            latched(frame, mach_absolute_time());
            if (paused && lease < 0) { beginRestore(); return; }
        }
        __atomic_store_n(&wake, false, __ATOMIC_RELEASE);
    }

    nx769j_resident::FlipAction pollForWork() {
        using Action = nx769j_resident::FlipAction;
        const int previous = pending;
        const uint32_t source = proof.source, baseline = proof.baseline;
        poll();
        if (previous < 0 || disabled || paused || restoring) return Action::None;
        if (pending < 0) {
            // The next page may already have a full, tagged completion.
            // Resume it immediately, without offering another conversion.
            return front == previous && lease >= 0 && gpuDone ? Action::Resume : Action::None;
        }
        // The first VSync can arrive before the hardware edge. Allow one
        // extra check on a stable, stationary paired source. Neither a
        // timer nor a shadow address can release either display page.
        if (!timing.queued || retryArmed || !source || baseline == UINT32_MAX ||
            source != proof.source || baseline != proof.baseline ||
            nx769j_dpu_pipe_mask() != latch::kPipeMask || native_legacy_refresh_hz() != 120)
            return Action::None;
        auto read = reader();
        if (read(source) != baseline || !canLease() || read(source) != baseline)
            return Action::None;
        retryArmed = true;
        return Action::CheckAgain;
    }
};
static ResidentScanout direct;
