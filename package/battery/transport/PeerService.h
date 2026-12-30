// SPDX-License-Identifier: BSD-2-Clause-Patent
// One GET cycle on the authenticated RAM37 AP/ADSP edge. See docs/official-adsp-peer.md.
#pragma once
#include "GlinkAdapter.h"
#include "Smp2pLayout.h"

namespace nx769j_power {
// Keep one instance off the kernel stack. The worker serializes calls and pins
// the mapping and the exclusive, current-boot grant through each callback.
class PeerService {
public:
    using Stamp = GlinkAdapter::Stamp;
    using Owner = GlinkAdapter::Owner;
    enum class Result {
        Idle, Waiting, Sample, Denied, Unsafe, Fatal, Restart, Timeout,
        LinkLost, InvalidSample, Cancelled, Stale
    };
    struct Report {
        unsigned polls, steps;
        uint32_t items;
        Smp2p::Event peer;
        bool fifo, up, queriesStarted;
    };
    static constexpr unsigned PollMs = 1, ReadyMs = 5000, QueryMs = Battmgr::TimeoutMs;
    static constexpr unsigned MaxPolls = (ReadyMs + QueryMs) / PollMs, Burst = 8;

    bool active() const { return result_ == Result::Waiting; }
    bool bound() const { return link_.bound(); }
    Result result() const { return result_; }
    const Report &report() const { return report_; }

    // Start observing immediately after authenticated startup. Even a rejected
    // attempt consumes its generation. Never adopt a running or inherited link.
    bool begin(Stamp when, const Owner &owner) {
        if (active() || when.generation <= last_.generation) return false;
        last_ = when;
        since_ = when.ms;
        report_ = {};
        observer_ = {};
        if (!owner.owns || !owner.doorbell || !SmemWindow{owner.smem, owner.bytes}.valid() ||
            reinterpret_cast<uintptr_t>(owner.smem) > UINTPTR_MAX - (SmemSize - 1)) {
            result_ = Result::Denied;
            return false;
        }
        owner_ = owner;
        result_ = Result::Waiting;
        return observe() == Result::Waiting;
    }

    void disconnect(uint64_t generation) {
        if (active() && generation == last_.generation) finish(Result::Cancelled);
    }

    // The supply view and wire sample always refer to the same GET cycle.
    Result poll(Stamp when, Battmgr::Sample &sample, Battmgr::Supply &supply);

    // Call on a short worker timer. No sleeps, retries on failure or refresh.
    // Only Sample returns data. A late poll cannot replay a completed sample.
    Result poll(Stamp when, Battmgr::Sample &sample) {
        sample = {};
        if (!active() || when.generation != last_.generation) return Result::Stale;
        const unsigned limit = report_.peer.ready ? QueryMs : ReadyMs;
        if (++report_.polls >= MaxPolls || when.ms < last_.ms || when.ms - since_ >= limit)
            return finish(Result::Timeout);
        last_ = when;
        if (observe() != Result::Waiting || !report_.peer.ready || !report_.fifo) return result_;

        using Step = GlinkAdapter::Step;
        for (unsigned i = 0; i < Burst; ++i) {
            ++report_.steps;
            Battmgr::Result event;
            const Step step = link_.service(when, event);
            if (step == Step::Idle || step == Step::Blocked || step == Step::Partial) break;
            if (step != Step::Progress) return finish(Result::LinkLost);
            if (link_.up()) report_.up = true;
            if (link_.queriesStarted()) report_.queriesStarted = true;
            if (event != Battmgr::Result::Done) continue;
            const auto *fresh = link_.fresh(when);
            if (!fresh) return finish(link_.bound() ? Result::InvalidSample : Result::LinkLost);
            sample = *fresh;
            return finish(Result::Sample);
        }
        return result_;
    }

private:
    Result finish(Result result) {
        link_.disconnect(last_.generation);
        owner_ = {};
        result_ = result;
        return result;
    }

    // Track the real slave even before RX exists. The adapter independently
    // checks the same edge and ownership before each FIFO publication.
    Result observe() {
        if (!owner_.owns(owner_.context, last_.generation)) return finish(Result::Denied);
        SmemWindow window{owner_.smem, owner_.bytes};
        auto reader = window.reader();
        Survey s{};
        const int rc = s.scan(reader);
        if (rc == HoujiSmemChanged && !report_.peer.valid) return Result::Waiting;
        if (rc) return finish(Result::Unsafe);
        const auto previous = report_.peer;
        const auto lost = report_.items & ~s.valid;
        report_.items = s.valid;
        report_.fifo = s.fifoLayout();
        const auto e = s.observe(observer_);
        report_.peer = e;
        if (e.value & Smp2p::Fatal) return finish(Result::Fatal);
        if (lost || e.restart || e.ackFlags || (e.value & Smp2p::StopAck) ||
            (previous.hasSlave && !e.hasSlave) || (previous.ready && !e.ready))
            return finish(Result::Restart);
        // Missing items can arrive later. Never resume after observing a
        // malformed ring, even if its cursors happen to look valid again.
        constexpr unsigned tx = (1u << Survey::Desc) | (1u << Survey::Tx);
        if (!s.uncached(Survey::Out) || ((s.present & tx) == tx && !s.txLayout()) ||
            ((s.present & (1u << Survey::Rx)) && !report_.fifo)) return finish(Result::Unsafe);
        // RAM36 left all four cursors zero. Any earlier traffic belongs to
        // another consumer, even if the queues are empty again at ready.
        const auto &c = s.cursors;
        if (!report_.steps && (c.txHead || c.txTail || c.rxHead || c.rxTail)) return finish(Result::Unsafe);
        if (!link_.bound()) {
            // Both observers need a real low baseline in the named slot.
            if (e.value & (Smp2p::Ready | Smp2p::Handover)) return finish(Result::Unsafe);
            if (!e.hasSlave || !s.txLayout()) return Result::Waiting;
            auto metadata = window.reader();
            Smp2pLayout slots{};
            if (!slots.scan(metadata) || slots.in != s.offsets[Survey::In] || slots.out != s.offsets[Survey::Out] ||
                !link_.bind(last_.generation, owner_)) return finish(Result::Unsafe);
        }
        if ((e.value & Smp2p::Ready) && !e.ready) return finish(Result::Restart);
        if (e.ready && !previous.ready) since_ = last_.ms; // Include late RX and negotiation.
        return Result::Waiting;
    }

    GlinkAdapter link_;
    Owner owner_{};
    Smp2p observer_;
    Stamp last_{};
    uint64_t since_ = 0;
    Result result_ = Result::Idle;
    Report report_{};
};
} // namespace nx769j_power
