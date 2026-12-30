// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_resident {
// Only the copy work loop consumes a flip result. Resume belongs to a
// previously converted successor, never to a newly enqueued IOSurface.
enum class FlipAction : uint32_t { None, CheckAgain, Resume };

// The serialized copy worker owns this state across retries. Times are
// absolute Mach ticks. Only a retired staging copy has all four marks.
struct CopyTrace {
    uint64_t first = 0, prepared = 0, copying = 0, stored = 0;
    uint32_t attempts = 0;
    bool posted = false;

    void begin(uint64_t now) {
        if (!attempts) first = now;
        ++attempts;
    }

    bool valid(uint64_t queued) const {
        return attempts && queued && queued <= first && first <= prepared &&
            prepared <= copying && copying <= stored;
    }
};

// A SwapBegin can precede a gesture. Keep only the last 32 starts
// under the existing display lock. A collision means missing timing,
// never a request to reject, reorder or retire an actual swap.
struct SwapStarts {
    struct Entry { uint32_t id; uint64_t time; };
    Entry entries[32]{};

    void begin(uint32_t id, uint64_t time) {
        entries[id % 32] = {id, time};
    }

    uint64_t find(uint32_t id, uint64_t end) const {
        const auto &slot = entries[id % 32];
        return slot.id == id && slot.time <= end ? slot.time : 0;
    }

    void accepted(uint32_t id) {
        auto &slot = entries[id % 32];
        if (slot.id == id) slot.time = 0;
    }
};

// Owned by the framebuffer lock. A VSync that found no queued frame
// can still service the first interactive SwapEnd in that period. A
// delayed software event and a timer event must not spend the tick twice.
struct CopyCadence {
    uint64_t tickAt = 0;
    bool available = false, idle = false;

    void tick(uint64_t now, bool empty) {
        tickAt = now;
        idle = empty;
        available = true;
    }

    // A tick arriving during present() still belongs to this period.
    // Only a successful retirement to an empty queue can hand it back.
    void drained() {
        idle = available;
    }

    bool enqueue(uint64_t queued, uint64_t period) {
        const bool empty = idle;
        idle = false;
        return available && empty && tickAt && queued >= tickAt && queued - tickAt < period;
    }

    bool take() {
        if (!available) return false;
        idle = false;
        available = false;
        return true;
    }
};

// Physical motion lacks a scripted gesture token. Aggregate contiguous
// staging copies on the serialized worker and keep their ticks separate
// from the periodic, cumulative PRESENT counters.
struct MotionWindow {
    uint64_t first = 0, last = 0, maxGap = 0;
    uint64_t queued = 0, producer = 0, conversion = 0, copying = 0, retirement = 0;
    uint32_t frames = 0, retries = 0;

    bool append(const CopyTrace &trace, uint64_t enqueued, uint64_t retired) {
        if (!trace.valid(enqueued) || retired < trace.stored || (frames && trace.stored < last))
            return false;
        if (!frames) first = trace.stored;
        else if (trace.stored - last > maxGap) maxGap = trace.stored - last;
        last = trace.stored;
        queued += trace.first - enqueued;
        producer += trace.prepared - trace.first;
        conversion += trace.copying - trace.prepared;
        copying += trace.stored - trace.copying;
        retirement += retired - trace.stored;
        retries += trace.attempts - 1;
        ++frames;
        return true;
    }
};
} // namespace nx769j_resident
