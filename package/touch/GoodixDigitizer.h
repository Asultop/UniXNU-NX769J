// SPDX-License-Identifier: BSD-2-Clause-Patent
// Report 3 follows the UniXNU-sheng ten-finger descriptor. This panel is
// portrait. The Goodix grid has 16 units per pixel, without 20F66 offsets.
#pragma once
#include "GoodixContacts.h"

namespace nx769j_touch {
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
} // namespace nx769j_touch
