// SPDX-License-Identifier: BSD-2-Clause-Patent
// Report 3 follows the UniXNU-sheng ten-finger descriptor. This panel is
// portrait. The Goodix grid has 16 units per pixel, without 20F66 offsets.
#pragma once
#include "GoodixContacts.h"

namespace nx769j_touch {
// Only retain a summary of bottom-edge contacts on the diagnostic image.
// A rejected frame or controller reset invalidates a complete HID sequence.
struct EdgeContact {
    uint64_t began;
    unsigned startX, startY, lowestY, moves, missed;
    bool active;

    void observe(const Contact &point, bool first, uint64_t now) {
        unsigned x = point.x / 16, y = point.y / 16;
        if (first) {
            *this = {now, x, y, y, 0, 0, y >= 2320 && y < 2480 && x < 1116};
        } else if (active) {
            if (y < lowestY) lowestY = y;
            moves++;
        }
    }
};

struct DigitizerReport {
    uint8_t bytes[1 + kMaxContacts * 6 + 1] = {3};

    static uint16_t normalize(uint16_t raw, unsigned extent) {
        return raw >= extent - 1 ? 32767 : uint16_t(unsigned(raw) * 32767u / (extent - 1));
    }

    void append(const Contact &point, bool down) {
        auto &count = bytes[sizeof(bytes) - 1];
        if (count >= kMaxContacts) return;
        auto finger = bytes + 1 + 6 * count++;
        const uint16_t x = normalize(point.x, 1116 * 16), y = normalize(point.y, 2480 * 16);
        finger[0] = down ? 3 : 2; // Tip and confidence. Preserve confidence on lift.
        finger[1] = uint8_t(point.id);
        finger[2] = uint8_t(x);
        finger[3] = uint8_t(x >> 8);
        finger[4] = uint8_t(y);
        finger[5] = uint8_t(y >> 8);
    }

    unsigned count() const { return bytes[sizeof(bytes) - 1]; }
};
static_assert(sizeof(DigitizerReport) == 62, "D94AP digitizer layout");

// The sensor advances even when IOHIDDevice rejects a report. Remember only
// contacts HID accepted. A lost lift must precede reuse of the same ID.
struct DigitizerDelivery {
    ContactFrame delivered{};
    uint16_t pending = 0;
    unsigned budget = 0, stalled = 0, presses = 0, lifts = 0, refused = 0, retries = 0;

private:
    template<class Send>
    bool commit(const ContactFrame &frame, const Send &send) {
        DigitizerReport report;
        ContactFrame next;
        unsigned started = 0, ended = 0;
        for (unsigned i = 0; i < frame.count; ++i) {
            const Contact &point = frame.points[i];
            const uint16_t bit = uint16_t(1u << point.id);
            if (pending & bit) continue; // send the previous lift first
            report.append(point, true);
            next.points[next.count++] = point;
            next.mask |= bit;
            if (!(delivered.mask & bit)) ++started;
        }
        for (unsigned i = 0; i < delivered.count; ++i) {
            const Contact &point = delivered.points[i];
            if (next.mask & (1u << point.id)) continue;
            report.append(point, false);
            ++ended;
        }
        if (!report.count()) return false;
        if (!send(report)) {
            ++refused;
            const uint16_t missing = delivered.mask & ~next.mask;
            if (missing & ~pending) budget = 3;
            pending |= missing;
            return false;
        }
        presses += started;
        lifts += ended;
        delivered = next;
        budget = pending = stalled = 0;
        return true;
    }

public:
    template<class Send>
    bool submit(const ContactFrame &frame, const Send &send) {
        // Finish the old stroke first. A reused ID might be a one-frame
        // tap, so submit its fresh tip now if HID accepted the lift.
        if ((pending & frame.mask) && !commit(frame, send)) return false;
        return commit(frame, send);
    }

    // Preserve accepted survivors at their last coordinates. Never replay
    // a rejected press or movement. The polling worker owns all state.
    template<class Send>
    void retry(const Send &send) {
        if (!pending) return;
        if (!budget) {
            // A transient HID refusal must not strand a lift forever. Probe a
            // bounded number of polling intervals, then reopen the retry budget.
            if (++stalled < 256) return;
            budget = 3;
            stalled = 0;
        }
        --budget;
        ++retries;
        commit(delivered, send);
    }
};
} // namespace nx769j_touch
