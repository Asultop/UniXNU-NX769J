// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Adapted from Houji QcomGlink.c and HoujiBattery.cpp at 99beb10. See ../adsp/LICENSE.
#pragma once
#include "../adsp/Battmgr.h"
#include "NativeGlink.h"
#include "Smp2p.h"

namespace nx769j_power {
// Single consumer. Each step consumes at most one RX command and returns a
// complete batch in ordinary memory. The owner reserves room before the call
// and retires the generation on any subsequent delivery failure.
class BatteryTransport {
public:
    // NX769J has no qcom,intents override on PMIC_RTR_ADSP_APPS.
    // qcom_glink_announce_create advertises 1 KiB receive buffers.
    static constexpr unsigned IntentSize = 1024, LocalCount = 8, RemoteCount = 48;
    // One DATA header, its largest payload and the FIFO's empty slot.
    static constexpr unsigned SnapshotBytes = 16 + IntentSize + 8;
    static_assert(SnapshotBytes >= 8 + 8 * RemoteCount + 8);
    static constexpr char Channel[] = "PMIC_RTR_ADSP_APPS";
    struct Stamp { uint64_t generation, ms; bool finishOptional = false; };
    enum class Step { Idle, Progress, Partial, Blocked, Stale, Reconnect, Corrupt };
    struct Output {
        uint32_t consumed, bytes;
        bool readNotif;
        Battmgr::Result event;
        uint8_t tx[8 + 8 * LocalCount];
    };

    Smp2p::Event smp2p(const uint8_t *item, size_t size, bool newlyAllocated = false) {
        const auto e = smp_.observe(item, size, newlyAllocated);
        if (!e.ready) disconnect(generation_);
        return e;
    }

    bool start(uint64_t generation, uint16_t localId = 1, bool subscribe = false) {
        if (!smp_.ready() || phase_ != Phase::Down || generation <= generation_) return false;
        generation_ = generation;
        clock_ = 0;
        localId_ = localId;
        phase_ = Phase::Start;
        features_ = glink::Reuse;
        wantGet_ = asked_ = waiting_ = false;
        subscribe_ = subscribe;
        subscribing_ = false;
        sequence_ = 0;
        for (auto &s : local_) {
            s.fill = s.left = 0;
            s.advertised = false;
        }
        for (auto &r : remote_) r = {};
        return true;
    }

    void disconnect(uint64_t generation) {
        if (generation != generation_) return;
        bm_.disconnect(generation);
        phase_ = Phase::Down;
    }

    bool up() const { return phase_ == Phase::Up; }
    bool queriesStarted() const { return sequence_ != 0; }

    // The first cycle starts at OPEN_ACK. Subsequent cycles are caller paced.
    bool refresh(uint64_t generation) {
        if (!up() || generation != generation_ || !bm_.begin(generation)) return false;
        wantGet_ = true;
        return true;
    }

    const Battmgr::Sample *fresh(Stamp when) {
        if (!up() || !current(when)) return nullptr;
        return bm_.fresh(when.generation, when.ms);
    }

    // Check the GET deadline even on a busy, blocked or partial RX stream.
    // A timer alone must never send ahead of queued input.
    Step timer(Stamp when, Output &out) {
        out = {};
        if (!current(when)) return Step::Stale;
        // This opcode cannot satisfy a GET. If an older peer does not
        // acknowledge the subscription, proceed with ordinary polling.
        if (subscribing_ && when.ms - subscribeMs_ >= Battmgr::TimeoutMs)
            subscribing_ = false;
        if (up() && waiting_) {
            const auto event = bm_.timeout(generation_, when.ms);
            if (event != Battmgr::Result::Ignored) return result(event, out);
        }
        if (up() && wantGet_ && when.finishOptional) {
            const auto event = bm_.finishOptional(generation_, when.ms);
            if (event != Battmgr::Result::Ignored) return result(event, out);
        }
        return Step::Idle;
    }

    // Call at startup, after draining input, and on timer or TX space events.
    Step poll(Stamp when, size_t room, Output &out) {
        const Step tick = timer(when, out);
        if (tick != Step::Idle) return tick;
        if (phase_ == Phase::Start) {
            if (room < 8) return Step::Blocked;
            command(out, glink::Version, 1, features_);
            phase_ = Phase::Negotiating;
            return Step::Progress;
        }
        if (!up()) return Step::Idle;
        // A non-reusable DONE frees a local slot for a new INTENT.
        unsigned count = 0;
        for (const auto &s : local_) if (!s.advertised) ++count;
        if (count) {
            if (room < 8 + 8 * count) return Step::Blocked;
            command(out, glink::Intent, localId_, count);
            for (unsigned i = 0; i < LocalCount; ++i) {
                if (local_[i].advertised) continue;
                advertise(out, i);
            }
            return Step::Progress;
        }
        if (!wantGet_ || subscribing_) return Step::Idle;
        Remote *best = nullptr;
        for (auto &r : remote_)
            if (r.size && !r.busy && (!best || r.size < best->size)) best = &r;
        if (!best) {
            // A positive INTENT_ACK is only a promise. Ask again after a
            // bounded wait, without reusing any outstanding DATA intent.
            if (asked_ && when.ms - askedMs_ < 2 * Battmgr::TimeoutMs) return Step::Idle;
            if (room < 8) return Step::Blocked;
            if (asked_) subscribe_ = false;
            command(out, glink::IntentRequest, localId_,
                    subscribe_ ? Battmgr::NotifyBytes : Battmgr::RequestBytes);
            asked_ = true;
            askedMs_ = when.ms;
            return Step::Progress;
        }
        if (subscribe_ && best->size >= Battmgr::NotifyBytes) {
            // GLINK pads the 28-byte wire payload to an 8-byte boundary.
            if (room < 48) return Step::Blocked;
            command(out, glink::Data, localId_, best->id);
            glink::put(out.tx + 8, Battmgr::NotifyBytes);
            Battmgr::subscribe(out.tx + 16);
            out.bytes = 48;
            subscribeMs_ = when.ms;
            best->busy = subscribing_ = true;
            subscribe_ = asked_ = false;
            return Step::Progress;
        }
        // request() arms the timeout. Never call it while waiting for a credit or room.
        if (room < 16 + Battmgr::RequestBytes) return Step::Blocked;
        if (!bm_.request(generation_, when.ms, out.tx + 16, Battmgr::RequestBytes))
            return retire(Step::Reconnect);
        command(out, glink::Data, localId_, best->id);
        glink::put(out.tx + 8, Battmgr::RequestBytes);
        out.bytes = 16 + Battmgr::RequestBytes;
        best->busy = waiting_ = true;
        wantGet_ = asked_ = subscribe_ = false;
        ++sequence_;
        return Step::Progress;
    }

    Step receive(Stamp when, GlinkRx rx, size_t room, Output &out) {
        out = {};
        if (!current(when)) return Step::Stale;
        glink::Frame f{};
        switch (f.peek(rx)) {
        case glink::Frame::Status::Incomplete:
            if (f.cmd == glink::Intent && f.param > RemoteCount) return retire(Step::Corrupt);
            // A decoded DATA header can already exceed the advertised slot.
            if (f.chunk && up() && f.cid == remoteId_ && !validFragment(f)) return retire(Step::Corrupt);
            return rx.tail == rx.head ? Step::Idle : Step::Partial;
        case glink::Frame::Status::Corrupt: return retire(Step::Corrupt);
        case glink::Frame::Status::Complete: break;
        }
        const Step step = handle(f, room, out);
        if (step == Step::Progress || step == Step::Reconnect) out.consumed = f.bytes;
        return step;
    }

private:
    enum class Phase { Down, Start, Negotiating, Listening, Opening, Up, Closing };
    struct Local {
        uint64_t sequence;
        uint32_t fill, left;
        bool advertised;
        // Battmgr only accepts 12/16-byte control packets or a 24-byte
        // reply. Longer messages still occupy this intent until RX_DONE.
        uint8_t data[Battmgr::RequestBytes];
    };
    struct Remote { uint32_t id, size; bool busy; };

    bool current(Stamp when) {
        if (phase_ == Phase::Down || when.generation != generation_ || when.ms < clock_) return false;
        clock_ = when.ms;
        return true;
    }

    Step retire(Step step) {
        disconnect(generation_);
        return step;
    }

    static void command(Output &out, glink::Command cmd, uint16_t id, uint32_t param) {
        glink::put(out.tx + out.bytes, uint32_t(cmd) | uint32_t(id) << 16);
        glink::put(out.tx + out.bytes + 4, param);
        out.bytes += 8;
    }

    void advertise(Output &out, unsigned index) {
        glink::put(out.tx + out.bytes, IntentSize);
        glink::put(out.tx + out.bytes + 4, index + 1);
        out.bytes += 8;
        local_[index].advertised = true;
    }

    Step result(Battmgr::Result event, Output &out) {
        out.event = event;
        switch (event) {
        case Battmgr::Result::Next: waiting_ = false; wantGet_ = true; break;
        case Battmgr::Result::Done: waiting_ = wantGet_ = false; break;
        case Battmgr::Result::Reconnect: return retire(Step::Reconnect);
        default: break;
        }
        return Step::Progress;
    }

    Step version(const glink::Frame &f, size_t room, Output &out) {
        if (phase_ == Phase::Start || f.cid != 1) return retire(Step::Corrupt);
        const uint32_t agreed = features_ & f.param;
        if (phase_ == Phase::Opening || up()) {
            if (f.cmd == glink::VersionAck && f.param == features_) return Step::Progress;
            return retire(Step::Reconnect);
        }
        if (f.cmd == glink::Version) {
            if (room < 8) return Step::Blocked;
            command(out, glink::VersionAck, 1, agreed);
        } else if (f.param != features_) {
            if (room < 8) return Step::Blocked;
            command(out, glink::Version, 1, agreed);
            features_ = agreed;
            phase_ = Phase::Negotiating;
            return Step::Progress;
        }
        features_ = agreed;
        phase_ = Phase::Listening;
        return Step::Progress;
    }

    Step open(const glink::Frame &f, size_t room, Output &out) {
        bool match = (f.param & 0xffff) == sizeof(Channel);
        for (unsigned i = 0; match && i < sizeof(Channel); ++i) match = f.byte(8 + i) == Channel[i];
        if (!match) {
            if ((up() || phase_ == Phase::Opening) && f.cid == remoteId_) return retire(Step::Corrupt);
            return Step::Progress;
        }
        if (phase_ != Phase::Listening) return retire(Step::Reconnect);
        if (room < 40) return Step::Blocked;
        command(out, glink::OpenAck, f.cid, 0);
        command(out, glink::Open, localId_, sizeof(Channel));
        for (unsigned i = 0; i < sizeof(Channel); ++i) out.tx[16 + i] = static_cast<uint8_t>(Channel[i]);
        out.bytes = 40;
        remoteId_ = f.cid;
        phase_ = Phase::Opening;
        return Step::Progress;
    }

    Step intents(const glink::Frame &f) {
        if (f.param > RemoteCount) return retire(Step::Corrupt);
        for (unsigned i = 0; i < f.param; ++i) {
            const uint32_t size = f.word(8 + 8 * i), id = f.word(12 + 8 * i);
            // The smallest outgoing packet is a 24-byte GET.
            if (size < Battmgr::RequestBytes) continue;
            Remote *slot = nullptr;
            for (auto &r : remote_) {
                if (r.size && r.id == id) {
                    if (r.size != size) return retire(Step::Corrupt);
                    slot = nullptr; // Repeating an offer never releases a busy intent.
                    break;
                }
                if (!r.size && !slot) slot = &r;
            }
            if (slot) *slot = {id, size, false};
        }
        return Step::Progress;
    }

    bool validFragment(const glink::Frame &f) const {
        if (!f.param || f.param > LocalCount) return false;
        const auto &s = local_[f.param - 1];
        const bool first = f.cmd == glink::Data;
        return s.advertised && first == (s.fill == 0) && f.chunk <= IntentSize - s.fill &&
               f.left <= IntentSize - s.fill - f.chunk && (first || f.chunk + f.left == s.left);
    }

    Step data(const glink::Frame &f, size_t room, Output &out) {
        if (!up() || !validFragment(f)) return retire(Step::Corrupt);
        if (!f.left && room < 8) return Step::Blocked;
        auto &s = local_[f.param - 1];
        if (f.cmd == glink::Data) s.sequence = waiting_ ? sequence_ : 0;
        // validFragment checked the total against the advertised capacity.
        // Never interpret a prefix of a larger PMIC message as a GET reply.
        if (s.fill + f.chunk + f.left <= sizeof(s.data)) {
            for (unsigned i = 0; i < f.chunk; ++i) s.data[s.fill + i] = f.byte(16 + i);
        }
        s.fill += f.chunk;
        s.left = f.left;
        if (f.left) return Step::Progress;
        s.advertised = (features_ & glink::Reuse) != 0;
        command(out, s.advertised ? glink::DoneReuse : glink::Done, localId_, f.param);
        const uint32_t n = s.fill;
        s.fill = 0;
        if (n > sizeof(s.data)) return Step::Progress;
        if (subscribing_ && Battmgr::subscriptionReply(s.data, n)) {
            subscribing_ = false;
            return Step::Progress;
        }
        // A fragmented answer that started before this GET cannot answer it.
        if (n == Battmgr::RequestBytes && (!waiting_ || s.sequence != sequence_)) return Step::Progress;
        return result(bm_.receive(generation_, clock_, s.data, n), out);
    }

    Step handle(const glink::Frame &f, size_t room, Output &out) {
        using namespace glink;
        if (phase_ == Phase::Closing && (f.cmd != Close || f.cid != remoteId_))
            return retire(Step::Corrupt);
        switch (f.cmd) {
        case Version: case VersionAck: return version(f, room, out);
        case Open: return open(f, room, out);
        case OpenAck:
            if (phase_ == Phase::Opening && f.cid == localId_) {
                if (!bm_.connect(generation_) || !bm_.begin(generation_)) return retire(Step::Reconnect);
                phase_ = Phase::Up;
                wantGet_ = true;
            }
            return Step::Progress;
        case CloseAck: case Signals: return Step::Progress;
        case ReadNotif: out.readNotif = true; return Step::Progress;
        default: break;
        }
        if (f.cid != remoteId_ || (!up() && phase_ != Phase::Opening && phase_ != Phase::Closing))
            return Step::Progress;
        switch (f.cmd) {
        case Intent: return intents(f);
        case Data: case Continuation: return data(f, room, out);
        case Done: case DoneReuse:
            for (auto &r : remote_) {
                if (!r.busy || r.id != f.param) continue;
                if (f.cmd == DoneReuse && (features_ & Reuse)) r.busy = false;
                else r = {};
                break;
            }
            break;
        case IntentRequest:
            if (up() && f.param && f.param <= IntentSize) {
                for (unsigned i = 0; i < LocalCount; ++i) {
                    if (local_[i].advertised) continue;
                    if (room < 24) return Step::Blocked;
                    command(out, Intent, localId_, 1);
                    advertise(out, i);
                    command(out, IntentAck, localId_, 1);
                    return Step::Progress;
                }
            }
            if (room < 8) return Step::Blocked;
            command(out, IntentAck, localId_, 0);
            break;
        case IntentAck:
            if (!f.param && asked_) asked_ = subscribe_ = false;
            break;
        case Close:
            // Stop GET and revoke the sample even when both replies must wait.
            phase_ = Phase::Closing;
            bm_.disconnect(generation_);
            if (room < 16) return Step::Blocked;
            command(out, CloseAck, remoteId_, 0);
            command(out, Close, localId_, 0);
            return retire(Step::Reconnect);
        default: break;
        }
        return Step::Progress;
    }

    Smp2p smp_;
    Battmgr bm_;
    Phase phase_ = Phase::Down;
    uint64_t generation_ = 0, clock_ = 0, sequence_ = 0;
    uint16_t localId_ = 0, remoteId_ = 0;
    uint32_t features_ = 0;
    bool wantGet_ = false, waiting_ = false, asked_ = false;
    bool subscribe_ = false, subscribing_ = false;
    uint64_t subscribeMs_ = 0, askedMs_ = 0;
    Local local_[LocalCount] = {};
    Remote remote_[RemoteCount] = {};
};
} // namespace nx769j_power
