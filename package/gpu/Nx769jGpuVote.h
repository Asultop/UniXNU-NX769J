// SPDX-License-Identifier: BSD-2-Clause-Patent
// Policy for a running, supervised SM8650 GMU. Never program an AP RSC slot.
#pragma once
#include "Nx769jDisplayVote.h"

namespace nx769j_gpu {

// The power owner publishes SID7 voltage and its Mach time in milliseconds
// together every ~5.2 seconds. Drop authorization before its 8.5 s cutoff.
inline unsigned supplyMv(uint64_t sample, uint64_t nowMs, int peak, unsigned level, unsigned rpm,
                         bool *waitingForFan = nullptr)
{
    if (waitingForFan) *waitingForFan = false;
    const uint64_t stamp = sample >> 16;
    const unsigned mv = unsigned(sample & 0xffffu);
    if (!stamp || nowMs < stamp || nowMs - stamp > 6500 || mv <= 3600 || mv > 4650 ||
        peak <= 0 || peak >= 600) return 0;
    // A cool, stopped fan is normal. Once hot, require a qualified Hall window.
    if (!level && !rpm) {
        if (peak < 450) return mv;
        if (waitingForFan) *waitingForFan = true;
        return 0;
    }
    return level == 3 && rpm >= 4000 && rpm < 30000 ? mv : 0;
}

// A retirement sampled from the registered compositor. observedNs is the
// original retirement time. Re-reading the snapshot never moves it forward.
struct ProducerSample {
    uint64_t observedNs, jobs, ticks;
};

struct ResidentVote {
    static constexpr unsigned Floor = DisplayVote::Floor;
    static constexpr unsigned Render = DisplayVote::Render;
    static constexpr unsigned Touch = DisplayVote::Interactive;

    // Check both indices against the table acknowledged at startup. The GMU
    // has its own BCM voter. A750 ACV uses bit 2 above 10687500 kB/s. The
    // separate AP DRV2 vote, including its bit 3, stays with its original owner.
    template<class Table, class Map>
    static bool supported(const Table &table, Map map) {
        if (table.gpu_count != 12 || table.bandwidth_count != 7 ||
            table.enable_ifpc || table.acd_count || table.ddr_count != 3 ||
            table.ddr_wait_mask != 7 || table.ddr_addresses[0] != 0x50004 ||
            table.ddr_addresses[1] != 0x50000 || table.ddr_addresses[2] != 0x50068)
            return false;
        auto matches = [&](unsigned level, unsigned mhz, unsigned index, unsigned kbps) {
            unsigned bw = 0;
            // CMD-DB SH0 and MC0 width / buswidth = 4, unit = 4200000.
            const unsigned xy = kbps / 1050;
            const uint32_t bcm = 0x60000000u | (xy << 14) | xy;
            return map(level, &bw) == level && bw == index &&
                table.gpu[level].hz == mhz * 1000000u && table.gpu[level].vote &&
                table.ddr_data[index][0] == bcm && table.ddr_data[index][1] == bcm &&
                table.ddr_data[index][2] == (kbps >= 10687500 ? 0x60000004u : 0x60000000u);
        };
        return matches(Floor, 231, 1, 2136718) && matches(Render, 578, 3, 8171875) &&
               matches(Touch, 834, 6, 14398437);
    }

    // Require actual heartbeat progress. A freshly published observer page
    // can still describe a stalled XNU sampler. Invalid samples revoke at once.
    bool supervised(uint64_t now, uint32_t generation, uint32_t beat, bool valid) {
        valid = valid && now && beat && beat != UINT32_MAX && now >= lastBeatNs;
        if (!valid || generation != observer || !lastBeat || beat < lastBeat) {
            observer = generation;
            lastBeat = valid ? beat : 0;
            lastBeatNs = now;
            live = false;
        } else if (beat != lastBeat) {
            live = now - lastBeatNs <= 200000000;
            lastBeat = beat;
            lastBeatNs = now;
        } else if (now - lastBeatNs > 200000000) {
            live = false;
        }
        return live;
    }

    unsigned target(uint64_t renderAge, uint64_t touchAge, int peak, unsigned mv,
                    ProducerSample sample = {}) {
        // A faulted observer can still report a positive peak. Keep both
        // trips conservative and require live supervision to release a cap.
        if (peak >= 600) hot = true;
        else if (live && peak > 0 && peak < 550) hot = false;
        if (peak >= 550) warm = true;
        else if (live && peak > 0 && peak < 520) warm = false;
        const bool allowed = live && !blocked && !hot && peak > 0 && mv > 3600 && mv <= 4650;
        const bool interactive = allowed && !warm && mv > 3650;
        const bool recent = touchAge < DisplayVote::TouchNs;
        // Only continue an existing ACK. Any lost clearance or stalled
        // producer ends the tail, even if a busy HFI owner defers the drop.
        if (interactive && current == Touch && touchAge < DisplayVote::AnimationNs &&
            renderAge < ProducerGapNs && sample.observedNs && sample.jobs && sample.ticks &&
            (recent || moving)) {
            if (sample.jobs != last.jobs || sample.observedNs != last.observedNs ||
                sample.ticks != last.ticks) {
                moving = last.jobs && sample.jobs > last.jobs && sample.ticks > last.ticks &&
                    sample.observedNs > last.observedNs &&
                    sample.observedNs - last.observedNs < ProducerGapNs &&
                    sample.ticks - last.ticks >= MinTicks && sample.ticks - last.ticks <= MaxTicks;
                last = sample;
            }
        } else {
            moving = false;
            last = {};
        }
        if (!allowed) return Floor;
        if (recent) return interactive ? Touch : Render;
        if (moving) return Touch;
        return renderAge < DisplayVote::HoldNs ? Render : Floor;
    }

    // Only an ACK establishes the new pair. A timeout, lost notification or
    // firmware error poisons the shared HFI queue. Never retry that queue.
    enum Result { Accepted, RefusedBeforeSend, Uncertain };
    template<class Request>
    bool transition(unsigned level, Request request, bool bandwidthChanged = false) {
        if (blocked) return false;
        if (level == current && !bandwidthChanged) return true;
        const auto result = request(level);
        if (result == Accepted) {
            current = level;
            return true;
        }
        blocked = true;
        if (result == Uncertain) current = 0;
        else if (current != Floor) {
            const auto fallback = request(Floor);
            if (fallback == Accepted) current = Floor;
            else if (fallback == Uncertain) current = 0;
        }
        return false;
    }

    unsigned current = Floor;
private:
    // Four 8 ms polls. Require 1 to 32 ms of additional 19.2 MHz CP time
    // between successive snapshots to exclude a light or stale queue.
    static constexpr uint64_t ProducerGapNs = 32000000;
    static constexpr uint64_t MinTicks = 19200, MaxTicks = MinTicks * 32;
    ProducerSample last{};
    bool moving = false;
    uint64_t lastBeatNs = 0;
    uint32_t observer = 0, lastBeat = 0;
    bool live = false, hot = false, warm = false, blocked = false;
};
} // namespace nx769j_gpu
