// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// FIFO layout from HoujiAdspTransport.cpp and QcomGlink.c at 99beb10.
// See ../adsp/LICENSE and docs/official-glink-adapter.md.
#pragma once
#include "../adsp/Survey.h"
#include "Smp2pLayout.h"
#include "Transport.h"

namespace nx769j_power {
// One serialized consumer per AP/ADSP edge. The owner pins the mapping and
// excludes other AP clients for the entire call, including the doorbell.
class GlinkAdapter {
public:
    using Stamp = BatteryTransport::Stamp;
    using Step = BatteryTransport::Step;
    struct Owner {
        volatile uint32_t *smem;
        size_t bytes;
        void *context;
        // Attest the authenticated ADSP epoch and exclusive AP endpoint.
        // A successful firmware audit or a ready bit alone cannot grant it.
        bool (*owns)(void *, uint64_t generation);
        bool (*doorbell)(void *, uint32_t client, uint32_t signal);
    };

    GlinkAdapter() = default;
    GlinkAdapter(const GlinkAdapter &) = delete;
    GlinkAdapter &operator=(const GlinkAdapter &) = delete;

    // Establish the low baseline without touching either FIFO. Item 480
    // may appear later. Never reset cursors or drain an inherited queue.
    bool bind(uint64_t generation, const Owner &owner) {
        if (bound() || generation <= generation_ || !owner.owns || !owner.doorbell ||
            !SmemWindow{owner.smem, owner.bytes}.valid() ||
            reinterpret_cast<uintptr_t>(owner.smem) > UINTPTR_MAX - (SmemSize - 1) ||
            !owner.owns(owner.context, generation))
            return false;
        Survey s{};
        if (!scan(owner, s) || !empty(s.cursors) ||
            (s.slave & (Smp2p::Fatal | Smp2p::Ready | Smp2p::Handover | Smp2p::StopAck))) return false;
        owner_ = owner;
        generation_ = generation;
        clock_ = 0;
        last_ = s;
        slot_ = client_.smp2p(s.incoming(), sizeof(s.inbound)).slot;
        return true;
    }

    bool bound() const { return owner_.smem != nullptr; }
    bool up() const { return bound() && client_.up(); }
    bool queriesStarted() const { return up() && client_.queriesStarted(); }

    void disconnect(uint64_t generation) {
        if (!bound() || generation != generation_) return;
        client_.disconnect(generation);
        client_.smp2p(nullptr, 0);
        owner_ = {};
        ready_ = started_ = false;
    }

    bool refresh(uint64_t generation) {
        return up() && generation == generation_ && client_.refresh(generation);
    }

    const Battmgr::Sample *fresh(Stamp when) {
        if (!up() || !current(when)) return nullptr;
        if (!observe()) {
            disconnect(generation_);
            return nullptr;
        }
        return client_.fresh(when);
    }

    // One command, one poll or one timer event. A delivery failure retires
    // all private state even if the peer may already see a publication.
    Step service(Stamp when, Battmgr::Result &event) {
        event = Battmgr::Result::Ignored;
        if (!current(when)) return Step::Stale;
        if (!observe()) return retire(Step::Reconnect);
        if (!started_) {
            if (!ready_ || !last_.fifoLayout()) return Step::Idle;
            if (!client_.start(generation_)) return retire(Step::Reconnect);
            started_ = true;
        }

        const auto &c = last_.cursors;
        const uint32_t room = c.txRoom(last_.sizes[Survey::Tx]);
        const uint32_t available = c.rxBytes(last_.sizes[Survey::Rx]);
        BatteryTransport::Output out{};
        Step step;
        if (available) {
            step = client_.timer(when, out);
            if (step == Step::Idle)
                step = client_.receive(when, snapshot(available), room, out);
        } else {
            step = client_.poll(when, room, out);
        }

        if ((out.bytes | out.consumed) & 7 || out.bytes > room || out.bytes > sizeof(out.tx) ||
            out.consumed > available) return retire(Step::Corrupt);
        if ((out.bytes || out.consumed) && !publish(out)) return retire(Step::Reconnect);
        event = out.event;
        if (step == Step::Reconnect || step == Step::Corrupt) return retire(step);
        return step;
    }

private:
    static bool scan(const Owner &owner, Survey &s) {
        SmemWindow window{owner.smem, owner.bytes};
        auto reader = window.reader();
        Smp2pLayout layout{};
        if (!layout.scanGlink(reader, s) || !s.hasSlave || !s.uncached(Survey::In) ||
            !s.uncached(Survey::Out) || (s.inbound[4] & (Smp2p::RestartDone | Smp2p::RestartAck)))
            return false;
        if (!(s.present & (1u << Survey::Rx))) return !s.cursors.rxHead && !s.cursors.rxTail;
        // Leave one empty slot beyond a complete unfragmented GET reply.
        return s.fifoLayout() && s.sizes[Survey::Rx] >= 16 + Battmgr::RequestBytes + 8;
    }

    static bool empty(const GlinkCursors &c) {
        return c.txHead == c.txTail && c.rxHead == c.rxTail;
    }

    bool current(Stamp when) {
        if (!bound() || when.generation != generation_ || when.ms < clock_) return false;
        clock_ = when.ms;
        return true;
    }

    Step retire(Step step) {
        disconnect(generation_);
        return step;
    }

    bool observe() {
        Survey s{};
        if (!owner_.owns(owner_.context, generation_) || !scan(owner_, s)) return false;
        // The named 443 entry may gain neighbors. It cannot move or
        // change its negotiated header during this authenticated lifetime.
        const auto &a = last_.part, &b = s.part;
        if (b.offset != a.offset || b.size != a.size || b.hosts != a.hosts ||
            b.cacheline != a.cacheline || b.uncached < a.uncached || b.cached > a.cached ||
            s.inbound[1] != last_.inbound[1] || (s.inbound[3] & 0xffff) != (last_.inbound[3] & 0xffff) ||
            (s.inbound[3] >> 16) < (last_.inbound[3] >> 16)) return false;
        for (unsigned i = 0; i < Survey::Count; ++i) {
            if (i == Survey::Rx && !last_.sizes[i]) {
                // Late item 480 must have its own new allocation header.
                if (s.sizes[i] && s.offsets[i] < a.offset + a.uncached + 16) return false;
                continue;
            }
            if (s.offsets[i] != last_.offsets[i] || s.sizes[i] != last_.sizes[i]) return false;
        }
        if (started_) {
            if (!s.cursors.follows(last_.cursors, s.sizes[Survey::Tx], s.sizes[Survey::Rx])) return false;
        } else if (!empty(s.cursors) || s.cursors.txHead != last_.cursors.txHead ||
                   s.cursors.rxTail != last_.cursors.rxTail) return false;

        const auto e = client_.smp2p(s.incoming(), sizeof(s.inbound));
        if (e.slot != slot_ || e.restart || e.ackFlags || (e.value & (Smp2p::Fatal | Smp2p::StopAck)) ||
            (!e.ready && (ready_ || (e.value & Smp2p::Ready)))) return false;
        ready_ = e.ready;
        last_ = s;
        return true;
    }

    // Copy at most one full-size DATA frame into ordinary memory. Keep
    // the real ring's smaller limit and one empty slot for the decoder.
    GlinkRx snapshot(uint32_t available) {
        const uint32_t size = last_.sizes[Survey::Rx];
        const uint32_t capacity = size < sizeof(rx_) ? size : sizeof(rx_);
        const uint32_t count = available < capacity - 8 ? available : capacity - 8;
        const volatile uint32_t *src = owner_.smem + last_.offsets[Survey::Rx] / 4;
        uint32_t at = last_.cursors.rxTail;
        for (uint32_t i = 0; i < count; i += 4) {
            glink::put(rx_ + i, src[at / 4]);
            at += 4;
            if (at == size) at = 0;
        }
        return {rx_, capacity, 0, count};
    }

    bool publish(const BatteryTransport::Output &out) {
        // Revalidate the lease, layout, readiness and AP cursors after
        // parsing and before the first store. Peer progress is allowed.
        if (!observe()) return false;
        auto &c = last_.cursors;
        volatile uint32_t *d = owner_.smem + last_.offsets[Survey::Desc] / 4;
        volatile uint32_t *tx = owner_.smem + last_.offsets[Survey::Tx] / 4;
        for (uint32_t i = 0; i < out.bytes; i += 4) {
            const uint8_t *p = out.tx + i;
            tx[c.txHead / 4] = uint32_t(p[0]) | uint32_t(p[1]) << 8 |
                               uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
            c.txHead += 4;
            if (c.txHead == last_.sizes[Survey::Tx]) c.txHead = 0;
        }
        c.rxTail += out.consumed;
        if (c.rxTail >= last_.sizes[Survey::Rx]) c.rxTail -= last_.sizes[Survey::Rx];
        // Order RX loads and TX stores before releasing either AP cursor.
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dmb osh" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
        if (out.bytes) d[1] = c.txHead;
        if (out.consumed) d[2] = c.rxTail;
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb oshst" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
        if (!out.bytes && !out.readNotif) return true;
        return owner_.doorbell(owner_.context, 3, 0); // LPASS GLINK, never SMP2P
    }

    Owner owner_{};
    uint64_t generation_ = 0, clock_ = 0;
    unsigned slot_ = Smp2p::MaxEntries;
    bool ready_ = false, started_ = false;
    Survey last_{};
    BatteryTransport client_;
    uint8_t rx_[BatteryTransport::SnapshotBytes];
};
} // namespace nx769j_power
