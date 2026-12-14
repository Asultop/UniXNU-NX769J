// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Based on Houji QcomSmp2p.c and QcomSmem.c at 99beb10. See ../adsp/LICENSE.
#pragma once
#include "Smp2pLayout.h"

namespace nx769j_power {
// Serialize on the AP edge owner. No mapping, hardware lock or IPCC access
// is provided here. The owner pins the grant and mapping through each call.
class Smp2pEndpoint {
public:
    enum class Action { Prepare, Service, RequestStop, ClearStop };
    enum class Result { Ok, Waiting, Busy, Stale, Denied, Invalid, NoSpace, UnlockFailed, NotifyFailed, PeerFault };
    // One launch and at most one stop per generation. Only service can credit
    // an ACK. The owner supplies the deadline and independently grants clear.
    struct Lifecycle {
        unsigned slot = Smp2p::MaxEntries;
        bool baseline = false, ready = false, handover = false, fatal = false, lost = false;
        bool stopAck = false, cleared = false;
        uint32_t stopBaseline = 0, stopValue = 0;

        bool fault() const { return fatal || lost; }
    };
    struct Owner {
        volatile uint32_t *smem;
        uint64_t physical;
        size_t bytes;
        void *context;
        bool (*allows)(void *, uint64_t generation, Action);
        // A bounded attempt, including AP serialization and ownership readback.
        bool (*tryLock)(void *, uint32_t index);
        bool (*unlock)(void *, uint32_t index);
        bool (*doorbell)(void *, uint32_t client, uint32_t signal);
    };

    Smp2pEndpoint() = default;
    Smp2pEndpoint(const Smp2pEndpoint &) = delete;
    Smp2pEndpoint &operator=(const Smp2pEndpoint &) = delete;

    Result prepare(uint64_t generation, Owner owner) {
        if (bound() || generation <= generation_) return Result::Stale;
        if (owner.physical != SmemBase || !SmemWindow{owner.smem, owner.bytes}.valid() ||
            reinterpret_cast<uintptr_t>(owner.smem) > UINTPTR_MAX - (SmemSize - 1) ||
            !owner.allows || !owner.tryLock || !owner.unlock || !owner.doorbell) return Result::Invalid;
        if (!owner.allows(owner.context, generation, Action::Prepare)) return Result::Denied;
        if (!owner.tryLock(owner.context, Mutex)) return Result::Busy;
        owner_ = owner;
        generation_ = generation;
        Smp2p::Event ignored{};
        return locked(Action::Prepare, ignored);
    }

    bool bound() const { return owner_.smem != nullptr; }
    uint32_t offset() const { return layout_.out; }
    bool stopping() const { return stopping_; }
    const Lifecycle &lifecycle() const { return state_; }

    Result service(uint64_t generation, Smp2p::Event &event) {
        event = {};
        return update(generation, Action::Service, event);
    }

    Result setStop(uint64_t generation, bool stop) {
        Smp2p::Event ignored{};
        return update(generation, stop ? Action::RequestStop : Action::ClearStop, ignored);
    }

    // Never free a published item or infer permission to clear a stop bit.
    void disconnect(uint64_t generation) {
        if (generation != generation_) return;
        owner_ = {};
        layout_ = {};
        observer_ = {};
        state_ = {};
        master_ = Smp2p::MaxEntries;
        peerVersion_ = peerCounts_ = 0;
        stopping_ = false;
    }

private:
    static constexpr uint32_t Mutex = 3, Stop = 1, Magic = 0x504d5324, Pids = 2u << 16;
    static constexpr uint32_t Active = Smp2p::Fatal | Smp2p::Ready | Smp2p::Handover | Smp2p::StopAck;
    static constexpr unsigned Words = Smp2p::ItemBytes / 4;
    static constexpr char Master[] = "master-kernel";
    static constexpr unsigned entry(unsigned i) { return 5 + i * 5; }

    struct Item {
        uint32_t w[Words];

        bool empty(unsigned first, unsigned count) const {
            for (unsigned i = 0; i < count; ++i) if (w[first + i]) return false;
            return true;
        }

        bool unchanged(HoujiSmemReader &r, uint32_t offset) const {
            for (unsigned i = 0; i < Words; ++i) {
                uint32_t word;
                if (!houji_smem_read(&r, offset + 4 * i, &word) || word != w[i]) return false;
            }
            return true;
        }

        bool find(unsigned &index) const {
            const unsigned used = w[3] >> 16;
            if (w[0] != Magic || (w[1] != 1 && w[1] != (1 | Smp2p::SsrAck << 8)) || w[2] != Pids ||
                (w[3] & 0xffff) != Smp2p::MaxEntries || used > Smp2p::MaxEntries) return false;
            index = Smp2p::MaxEntries;
            for (unsigned i = 0; i < used; ++i) {
                const auto *name = reinterpret_cast<const uint8_t *>(w + entry(i));
                if (!name[0]) return false;
                unsigned j = 0;
                while (j < sizeof(Master) && name[j] == Master[j]) ++j;
                if (j != sizeof(Master)) continue;
                if (index != Smp2p::MaxEntries) return false;
                index = i;
            }
            return true;
        }
    };

    static void order() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dmb osh" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    Result update(uint64_t generation, Action action, Smp2p::Event &event) {
        if (!bound() || generation != generation_) return Result::Stale;
        if (state_.cleared && action != Action::ClearStop) return Result::Stale;
        if (!owner_.allows(owner_.context, generation, action)) {
            disconnect(generation);
            return Result::Denied;
        }
        if (!owner_.tryLock(owner_.context, Mutex)) return Result::Busy;
        return locked(action, event);
    }

    // Every successful lock attempt reaches the same release, even on a
    // revoked lease or a damaged table. No callback can replay a publication.
    Result locked(Action action, Smp2p::Event &event) {
        order();
        bool changed = false;
        Smp2p::Event next{};
        Result rc = transact(action, next, changed);
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb oshst" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
        if (!owner_.unlock(owner_.context, Mutex)) rc = Result::UnlockFailed;
        else if (changed) {
            if (!owner_.allows(owner_.context, generation_, action)) rc = Result::Denied;
            else if ((action == Action::RequestStop || action == Action::ClearStop) &&
                     bool(owner_.smem[layout_.out / 4 + entry(master_) + 4] & Stop) != stopping_)
                rc = Result::Invalid;
            else if (!owner_.doorbell(owner_.context, 3, 2)) rc = Result::NotifyFailed;
        }
        // A peer fault invalidates evidence but leaves an owned clear possible.
        if (rc == Result::Ok || rc == Result::Waiting || rc == Result::PeerFault) event = next;
        else disconnect(generation_);
        return rc;
    }

    // Follow one named slot even across an idle interval. A late allocation
    // or a missing name supplies no low sample. Other entries may be appended.
    void track(Action action, const Item &peer, Smp2p::Event &event) {
        auto &s = state_;
        const uint32_t counts = peer.w[3];
        if (!event.valid || event.restart || (peer.w[4] & Smp2p::RestartDone)) s.lost = true;
        if (peerVersion_ && (peer.w[1] != peerVersion_ || (counts & 0xffff) != (peerCounts_ & 0xffff) ||
                             (counts >> 16) < (peerCounts_ >> 16))) s.lost = true;
        if (s.slot == Smp2p::MaxEntries) s.slot = event.slot;
        else if (event.slot != s.slot) s.lost = true;
        if (event.value & Smp2p::Fatal) s.fatal = true;
        if (!stopping_ && ((event.value & Smp2p::StopAck) || (s.ready && !(event.value & Smp2p::Ready))))
            s.lost = true;

        if (s.fault()) {
            event.ready = s.ready = s.stopAck = false;
            return;
        }
        peerVersion_ = peer.w[1];
        peerCounts_ = counts;
        const uint32_t rising = event.changed & event.value;
        if (event.hasSlave && !(event.value & Active)) s.baseline = true;
        if (s.baseline && (rising & Smp2p::Handover)) s.handover = true;
        event.ready = s.ready = !stopping_ && s.baseline && event.ready;
        if (stopping_ && action == Action::Service && !s.stopAck && (rising & Smp2p::StopAck)) {
            s.stopAck = true;
            s.stopValue = event.value;
        }
    }

    Result transact(Action action, Smp2p::Event &event, bool &changed) {
        SmemWindow window{owner_.smem, owner_.bytes};
        auto r = window.reader();
        Smp2pLayout now;
        const bool preparing = action == Action::Prepare;
        if (!now.scan(r) || (!preparing && !now.follows(layout_))) return Result::Invalid;
        Item ap{};
        if (now.out && Survey::stable(r, now.out, ap.w, Words)) return Result::Invalid;
        const bool fresh = !now.out || ap.empty(0, Words);
        unsigned index = Smp2p::MaxEntries;
        if (!fresh && !ap.find(index)) return Result::Invalid;
        const bool add = index == Smp2p::MaxEntries;
        if (add) {
            if (!preparing) return Result::Invalid;
            index = ap.w[3] >> 16;
            if (index == Smp2p::MaxEntries) return Result::NoSpace;
            if (!ap.empty(entry(index), 5)) return Result::Invalid;
        }
        const unsigned value = entry(index) + 4;
        const bool stop = (ap.w[value] & Stop) != 0;
        // Only the generation which asserted stop may clear it.
        if (stop != stopping_ || (!preparing && index != master_)) return Result::Invalid;
        if (!now.out && now.part.cached - now.part.uncached < Smp2pLayout::Extent) return Result::NoSpace;

        Item peer{};
        const bool sample = now.in && (action != Action::ClearStop || stop);
        const bool stable = !sample || !Survey::stable(r, now.in, peer.w, Words);
        if (!owner_.allows(owner_.context, generation_, action)) return Result::Denied;
        // The grant callback is the last external call before publication.
        // AP integrity is mandatory even for cleanup. Once stop is asserted,
        // a torn peer snapshot invalidates the ACK but cannot block AP clear.
        Smp2pLayout check;
        if (!check.scan(r) || !check.follows(now) || !now.follows(check) ||
            (now.out && !ap.unchanged(r, now.out)) ||
            houji_smem_same_header(&r, &now.part)) return Result::Invalid;
        if (sample) {
            const bool same = stable && peer.unchanged(r, now.in);
            if (r.error) return Result::Invalid;
            if (!same || peerVersion_ || !peer.empty(0, Words)) {
                auto next = observer_;
                if (same) event = next.observe(reinterpret_cast<const uint8_t *>(peer.w), sizeof(peer));
                if (!event.valid && !stop) return Result::Invalid;
                if (preparing && ((event.value & Active) || (peer.w[4] & Smp2p::RestartDone)))
                    return Result::Invalid;
                // Repeating a request must not consume the first service edge.
                if (!stop || action == Action::Service) observer_ = next;
                track(action, peer, event);
            }
        }
        layout_ = now;
        master_ = index;
        if (add) {
            publishMaster(fresh);
            changed = true;
            return Result::Ok;
        }
        auto *out = owner_.smem + now.out / 4;
        if (action == Action::Service) {
            if (!event.valid) return state_.fault() ? Result::PeerFault : Result::Waiting;
            // Never re-enable a feature already negotiated away by this AP.
            const uint32_t version = ap.w[1] & (1 | event.features << 8);
            const uint32_t ack = (version >> 8) & Smp2p::SsrAck ? event.ackFlags : 0;
            const uint32_t flags = (ap.w[4] & ~Smp2p::RestartAck) | ack;
            if (ap.w[1] != version) { out[1] = version; changed = true; }
            if (ap.w[4] != flags) { out[4] = flags; changed = true; }
            if (state_.fault()) return Result::PeerFault;
            if (!event.hasSlave) return Result::Waiting;
        } else if (action == Action::RequestStop) {
            if (state_.fault()) return Result::PeerFault;
            if (stop) return Result::Ok;
            if (!state_.baseline || !event.hasSlave) return Result::Waiting;
            // The remote can change its word without taking the allocator lock.
            uint32_t last;
            if (!houji_smem_read(&r, now.in + 4 * (entry(event.slot) + 4), &last) || last != event.value)
                return Result::Invalid;
            state_.stopBaseline = event.value;
            state_.ready = false;
            stopping_ = true;
            out[value] = ap.w[value] | Stop;
            changed = true;
        } else if (action == Action::ClearStop && stop) {
            stopping_ = false;
            state_.cleared = true;
            out[value] = ap.w[value] & ~Stop;
            changed = true;
        }
        return Result::Ok;
    }

    void publishMaster(bool fresh) {
        auto &p = layout_.part;
        const bool allocate = !layout_.out;
        if (allocate) layout_.out = p.offset + p.uncached + 16;
        auto *out = owner_.smem + layout_.out / 4;
        if (allocate) {
            out[-4] = (429u << 16) | 0xa5a5;
            out[-3] = Smp2pLayout::Data;
            out[-2] = Smp2pLayout::Data - Smp2p::ItemBytes;
            out[-1] = 0;
            for (unsigned i = 0; i < Smp2pLayout::Data / 4; ++i) out[i] = 0;
        }
        if (fresh) {
            out[0] = Magic;
            out[2] = Pids;
        }
        for (unsigned i = 0; i < 4; ++i) {
            uint32_t word = 0;
            for (unsigned j = 0; j < 4 && 4 * i + j < sizeof(Master); ++j)
                word |= uint32_t(Master[4 * i + j]) << (8 * j);
            out[entry(master_) + i] = word;
        }
        order();
        out[3] = Smp2p::MaxEntries | (master_ + 1) << 16;
        if (fresh) {
            order();
            out[1] = 1 | Smp2p::SsrAck << 8;
        }
        if (allocate) {
            order();
            p.uncached += Smp2pLayout::Extent;
            owner_.smem[p.offset / 4 + 3] = p.uncached;
        }
    }

    Owner owner_{};
    uint64_t generation_ = 0;
    Smp2pLayout layout_{};
    Smp2p observer_{};
    Lifecycle state_{};
    unsigned master_ = Smp2p::MaxEntries;
    uint32_t peerVersion_ = 0, peerCounts_ = 0;
    bool stopping_ = false;
};
} // namespace nx769j_power
