// SPDX-License-Identifier: BSD-2-Clause-Patent
// One AP consumer after a trusted UEFI FULL_ADSP launch. The loader record
// identifies the launch, not the current owner. The caller pins the mapping,
// authenticates that record and excludes other AP clients for each call.
#pragma once
#include "GlinkHandoffBaseline.h"
#include "../../../firmware/charger/NxAdspEdge.h"
#include "Smp2pEndpoint.h"
#include "Transport.h"

namespace nx769j_power {
class GlinkHandoff {
public:
    using Owner = Smp2pEndpoint::Owner;
    using Action = Smp2pEndpoint::Action;
    using Stamp = BatteryTransport::Stamp;
    using Step = BatteryTransport::Step;
    using Proof = NX769J_CHARGER_PROOF;
    static_assert(sizeof(Proof) == 368 && offsetof(Proof, Baseline) == 24 &&
                  sizeof(Proof::Baseline.Words) == Smp2p::ItemBytes, "PIL1 ABI");

    GlinkHandoff() = default;
    GlinkHandoff(const GlinkHandoff &) = delete;
    GlinkHandoff &operator=(const GlinkHandoff &) = delete;

    // One attempt per boot. allows must attest the authenticated generation,
    // exclusive AP ownership and, inside a transaction, mutex token readback.
    bool bind(uint64_t generation, const Owner &owner, const Proof &proof) {
        if (generation_ || !generation) return false;
        generation_ = generation;
        if (proof.Generation != generation || proof.Magic != NX769J_CHARGER_MAGIC ||
            !proof.Revision || proof.Slot != 'a' || owner.physical != SmemBase ||
            !SmemWindow{owner.smem, owner.bytes}.valid() ||
            reinterpret_cast<uintptr_t>(owner.smem) > UINTPTR_MAX - (SmemSize - 1) ||
            !owner.allows || !owner.tryLock || !owner.unlock || !owner.doorbell) return false;
        const auto &low = proof.Baseline;
        if (low.Offset == NX_EDGE_ABSENT) {
            if (!NxEdgeReceipt(&low)) return false;
            measuredCold_ = true;
        } else if (low.Offset) {
            if (!peer(low.Offset, low.Words) || !baseline_ || ready_) return false;
        } else {
            for (auto w : low.Words) if (w) return false;
        }
        owner_ = owner;
        if (transaction(Action::Prepare, nullptr)) return true;
        disconnect(generation);
        return false;
    }

    bool bound() const { return owner_.smem != nullptr; }
    bool up() const { return bound() && client_.up(); }
    bool queriesStarted() const { return up() && client_.queriesStarted(); }
    bool refresh(uint64_t generation) {
        return up() && generation == generation_ && client_.refresh(generation);
    }
    void disconnect(uint64_t generation) {
        if (!bound() || generation != generation_) return;
        client_.disconnect(generation_);
        owner_ = {};
    }
    const Battmgr::Sample *fresh(Stamp when) {
        if (!up() || !current(when)) return nullptr;
        if (!transaction(Action::Service, nullptr)) {
            disconnect(generation_);
            return nullptr;
        }
        return client_.fresh(when);
    }

    Step service(Stamp when, Battmgr::Result &event) {
        event = Battmgr::Result::Ignored;
        if (!current(when)) return Step::Stale;
        if (!versionSent_) since_ = when.ms;
        if ((!up() && when.ms - since_ >= Battmgr::FreshMs) || !transaction(Action::Service, nullptr))
            return retire(Step::Reconnect);
        BatteryTransport::Output out{};
        // ADSP may wait for VERSION before allocating item 480 or raising
        // Ready. Never drain incoming commands or open PMIC before Ready.
        if (!versionSent_) {
            glink::put(out.tx, 1u << 16 | glink::Version);
            glink::put(out.tx + 4, glink::Reuse);
            out.bytes = 8;
            if (!transaction(Action::Service, &out)) return retire(Step::Reconnect);
            versionSent_ = true;
            return Step::Progress;
        }
        if (!ready_ || !last_.fifoLayout()) return Step::Idle;
        const uint32_t room = last_.cursors.txRoom(last_.sizes[Survey::Tx]);
        if (!started_) {
            // Advance the shared codec through the exact VERSION already sent.
            // A change to that contract must never publish a second command.
            if (!client_.start(generation_, 1, true) || client_.poll(when, room, out) != Step::Progress ||
                out.bytes != 8 || out.consumed || out.tx[0] || out.tx[1] || out.tx[2] != 1 ||
                out.tx[3] || out.tx[4] != glink::Reuse || out.tx[5] || out.tx[6] || out.tx[7])
                return retire(Step::Corrupt);
            started_ = true;
        }
        const uint32_t available = last_.cursors.rxBytes(last_.sizes[Survey::Rx]);
        Step step;
        if (available) {
            step = client_.timer(when, out);
            if (step == Step::Idle) step = client_.receive(when, snapshot(available), room, out);
        } else {
            step = client_.poll(when, room, out);
        }
        if (step == Step::Corrupt || step == Step::Reconnect || step == Step::Stale)
            return retire(step);
        if (((out.bytes | out.consumed) & 7) || out.bytes > room || out.bytes > sizeof(out.tx) ||
            out.consumed > available) return retire(Step::Corrupt);
        if ((out.bytes || out.consumed) && !transaction(Action::Service, &out))
            return retire(Step::Reconnect);
        event = out.event;
        return step;
    }

private:
    bool current(Stamp when) {
        if (!bound() || when.generation != generation_ || when.ms < clock_) return false;
        clock_ = when.ms;
        return true;
    }
    Step retire(Step why) {
        disconnect(generation_);
        return why;
    }

    bool peer(uint32_t offset, const uint32_t *words) {
        if (!offset) return !peerOffset_;
        if ((peerOffset_ && (offset != peerOffset_ || peerVersion_ != words[1] ||
                             words[3] < peerCounts_)) || words[4] ||
            (words[1] != 1 && words[1] != 0x101) || (words[3] & 0xffff) != 16) return false;
        const bool added = measuredCold_ && !baseline_ && offset >= NX_EDGE_OFFSET + NX_EDGE_USED + 16;
        auto e = client_.smp2p(reinterpret_cast<const uint8_t *>(words), Smp2p::ItemBytes, added);
        if (!e.valid || e.restart || e.ackFlags || (e.value & (Smp2p::Fatal | Smp2p::StopAck)) ||
            (baseline_ && e.slot != slot_) || (ready_ && !e.ready)) return false;
        if (!baseline_ && e.hasSlave) {
            if ((e.value & (Smp2p::Ready | Smp2p::Handover)) && !(added && e.ready)) return false;
            slot_ = e.slot;
            baseline_ = true;
        }
        if ((e.value & Smp2p::Ready) && (!baseline_ || !e.ready)) return false;
        peerOffset_ = offset;
        peerVersion_ = words[1];
        peerCounts_ = words[3];
        ready_ = e.ready;
        return true;
    }

    // Smp2pLayout checks the partition and both SMP2P IDs. Also reject
    // duplicate GLINK IDs and cached aliases before using any AP cursor.
    static bool uniqueFifos(HoujiSmemReader &r, const Survey &s) {
        const auto &p = s.part;
        unsigned seen = 0;
        const unsigned slot = p.cacheline < 16 ? 16 : p.cacheline;
        for (unsigned cached = 0; cached < 2; ++cached) {
            unsigned at = cached ? p.size : 32;
            while (cached ? at > p.cached : at < p.uncached) {
                if (cached && at - p.cached <= slot) return false;
                const unsigned addr = p.offset + (cached ? at - slot : at);
                uint32_t tag, bytes, pads;
                if (!houji_smem_read(&r, addr, &tag) || (tag & 0xffff) != 0xa5a5 ||
                    !houji_smem_read(&r, addr + 4, &bytes) ||
                    !houji_smem_read(&r, addr + 8, &pads)) return false;
                unsigned id = tag >> 16;
                if (id >= 478 && id <= 480) {
                    unsigned bit = 1u << (id - 478);
                    if (cached || (seen & bit) || pads) return false;
                    seen |= bit;
                }
                const uint64_t extent = uint64_t(bytes) + (cached ? slot : 16 + (pads >> 16));
                if (extent > (cached ? at - p.cached : p.uncached - at)) return false;
                at = cached ? at - extent : at + extent;
            }
        }
        return seen == (s.sizes[Survey::Rx] ? 7u : 3u);
    }

    bool observe(bool preparing) {
        SmemWindow window{owner_.smem, owner_.bytes};
        auto r = window.reader();
        Smp2pLayout layout;
        Survey s{};
        if (!layout.scan(r) || s.scan(r) || !s.txLayout() || s.valid != s.present ||
            layout.in != s.offsets[Survey::In] || layout.out != s.offsets[Survey::Out] ||
            s.part.offset != layout.part.offset || s.part.size != layout.part.size ||
            s.part.hosts != layout.part.hosts || s.part.cacheline != layout.part.cacheline ||
            s.part.uncached != layout.part.uncached || s.part.cached != layout.part.cached ||
            !uniqueFifos(r, s) || houji_smem_same_header(&r, &s.part)) return false;

        if (measuredCold_ && (layout.part.offset != NX_EDGE_OFFSET || layout.part.size != NX_EDGE_SIZE ||
            layout.part.hosts != (2u << 16) || layout.part.cacheline != 32 ||
            layout.part.uncached < NX_EDGE_USED || s.offsets[Survey::Desc] != NX_EDGE_OFFSET + 48 ||
            s.offsets[Survey::Tx] != NX_EDGE_OFFSET + 96 ||
            (layout.in && layout.in < NX_EDGE_OFFSET + NX_EDGE_USED + 16))) return false;
        const auto &c = s.cursors;
        const uint32_t rx = s.sizes[Survey::Rx];
        if (rx ? (!s.fifoLayout() || rx < 64) : (c.rxHead || c.rxTail)) return false;
        // Repeat this check up to the first AP store to the FIFO. A peer
        // may offer its own VERSION first, but cannot ACK an unsent one.
        if (!versionSent_) {
            if (c.txHead || c.txTail || c.rxTail) return false;
            if (c.rxHead && (c.rxHead != 8 ||
                owner_.smem[s.offsets[Survey::Rx] / 4] != (1u << 16 | glink::Version))) return false;
        }
        if (preparing && (layout.out ||
            layout.part.cached - layout.part.uncached < Smp2pLayout::Extent)) return false;
        if (layout_.part.size) {
            if (preparing && !layout_.follows(layout)) return false;
            if (!layout.follows(layout_) || (!preparing && !s.uncached(Survey::Out))) return false;
            const uint32_t tx = s.sizes[Survey::Tx];
            if (rx) {
                if (!c.follows(last_.cursors, tx, rx)) return false;
            } else {
                // While waiting for 480, the only possible TX is VERSION.
                if (last_.sizes[Survey::Rx] || c.txHead != last_.cursors.txHead ||
                    c.txTail < last_.cursors.txTail || c.txTail > c.txHead) return false;
            }
            for (unsigned i = 0; i < Survey::Count; ++i) {
                if (last_.sizes[i] && (s.offsets[i] != last_.offsets[i] ||
                                       s.sizes[i] != last_.sizes[i])) return false;
            }
            if (rx && !last_.sizes[Survey::Rx] &&
                s.offsets[Survey::Rx] < layout_.part.offset + layout_.part.uncached + 16) return false;
        }
        if (!preparing) {
            auto *ap = owner_.smem + layout.out / 4;
            for (unsigned i = 0; i < Smp2pLayout::Data / 4; ++i)
                if (ap[i] != masterWord(i)) return false;
        }
        if (!peer(layout.in, s.inbound)) return false;
        last_ = s;
        layout_ = layout;
        return true;
    }

    static uint32_t masterWord(unsigned i) {
        // Version 1, no SSR acknowledgement support. A restart retires us.
        constexpr uint32_t words[] = {0x504d5324, 1, 2u << 16, 0x10010, 0,
                                      0x7473616d, 0x6b2d7265, 0x656e7265, 0x6c};
        return i < sizeof(words) / sizeof(words[0]) ? words[i] : 0;
    }

    static void order() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb osh" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    void publishMaster() {
        auto &p = layout_.part;
        layout_.out = p.offset + p.uncached + 16;
        auto *ap = owner_.smem + layout_.out / 4;
        ap[-4] = (429u << 16) | 0xa5a5;
        ap[-3] = Smp2pLayout::Data;
        ap[-2] = Smp2pLayout::Data - Smp2p::ItemBytes;
        ap[-1] = 0;
        for (unsigned i = 0; i < Smp2pLayout::Data / 4; ++i) ap[i] = masterWord(i);
        order();
        p.uncached += Smp2pLayout::Extent;
        owner_.smem[p.offset / 4 + 3] = p.uncached;
    }

    GlinkRx snapshot(uint32_t available) {
        const uint32_t size = last_.sizes[Survey::Rx];
        const uint32_t capacity = size < sizeof(rx_) ? size : sizeof(rx_);
        const uint32_t count = available < capacity - 8 ? available : capacity - 8;
        auto *src = owner_.smem + last_.offsets[Survey::Rx] / 4;
        uint32_t at = last_.cursors.rxTail;
        for (uint32_t i = 0; i < count; i += 4) {
            glink::put(rx_ + i, src[at / 4]);
            at += 4;
            if (at == size) at = 0;
        }
        return {rx_, capacity, 0, count};
    }

    void publish(const BatteryTransport::Output &out) {
        auto &c = last_.cursors;
        auto *desc = owner_.smem + last_.offsets[Survey::Desc] / 4;
        auto *tx = owner_.smem + last_.offsets[Survey::Tx] / 4;
        for (uint32_t i = 0; i < out.bytes; i += 4) {
            const auto *p = out.tx + i;
            tx[c.txHead / 4] = uint32_t(p[0]) | uint32_t(p[1]) << 8 |
                              uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
            c.txHead += 4;
            if (c.txHead == last_.sizes[Survey::Tx]) c.txHead = 0;
        }
        order();
        if (out.bytes) desc[1] = c.txHead;
        if (out.consumed) {
            c.rxTail += out.consumed;
            if (c.rxTail >= last_.sizes[Survey::Rx]) c.rxTail -= last_.sizes[Survey::Rx];
            desc[2] = c.rxTail;
        }
    }

    bool transaction(Action action, const BatteryTransport::Output *out) {
        const bool prepare = action == Action::Prepare;
        auto ctx = owner_.context;
        if (!owner_.allows(ctx, generation_, action) || !owner_.tryLock(ctx, 3)) return false;
        order();
        bool ok = owner_.allows(ctx, generation_, action) && observe(prepare);
        if (ok && (prepare || out)) {
            // The hardware mutex protects allocation, not the peer's own
            // cursors or Ready bit. Check both after the last owner callback.
            ok = owner_.allows(ctx, generation_, action) && observe(prepare);
            if (ok) {
                if (prepare) publishMaster();
                else publish(*out);
                order();
            }
        }
        if (!owner_.unlock(ctx, 3) || !ok || !owner_.allows(ctx, generation_, action)) return false;
        if (prepare) return owner_.doorbell(ctx, 3, 2);
        return !out || (!out->bytes && !out->readNotif) || owner_.doorbell(ctx, 3, 0);
    }

    Owner owner_{};
    uint64_t generation_ = 0, clock_ = 0, since_ = 0;
    bool measuredCold_ = false, ready_ = false, baseline_ = false, versionSent_ = false, started_ = false;
    unsigned slot_ = Smp2p::MaxEntries;
    uint32_t peerOffset_ = 0, peerVersion_ = 0, peerCounts_ = 0;
    Smp2pLayout layout_{};
    Survey last_{};
    BatteryTransport client_;
    uint8_t rx_[8 + 8 * BatteryTransport::RemoteCount + 8];
};
} // namespace nx769j_power
