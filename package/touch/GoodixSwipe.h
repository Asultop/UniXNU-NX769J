// SPDX-License-Identifier: BSD-2-Clause-Patent
// Normalized K90 ui-fps trajectories. Matching anntouch, schedule the points
// against one Mach start timestamp instead of adding relative sleeps.
#pragma once
#include "../usb/Nx769jSwipe.h"

namespace nx769j_touch {
struct SwipePath {
    unsigned x0, y0, x1, y1, durationMs;

    static SwipePath get(unsigned code) {
        switch (code) {
        case NX_SWIPE_LEFT:  return {850, 550, 150, 550, 400};
        case NX_SWIPE_RIGHT: return {150, 550, 850, 550, 400};
        case NX_SWIPE_LEFT360:  return {850, 550, 150, 550, 360};
        case NX_SWIPE_RIGHT360: return {150, 550, 850, 550, 360};
        case NX_SWIPE_UP:    return {500, 780, 500, 250, 450};
        case NX_SWIPE_DOWN:  return {500, 350, 500, 750, 450};
        case NX_SWIPE_NC:    return {300,   5, 300, 750, 450};
        case NX_SWIPE_CC:    return {900,   5, 900, 700, 450};
        case NX_SWIPE_CLOSE: return {500, 995, 500, 450, 250};
        case NX_SWIPE_HOME:  return {500, 995, 500, 550, 200};
        case NX_SWIPE_PREV:  return {150, 550, 850, 550, 250};
        case NX_SWIPE_NEXT:  return {850, 550, 150, 550, 250};
        default: return {};
        }
    }

    unsigned duration() const { return durationMs * 1000; }

    unsigned position(unsigned from, unsigned to, unsigned at) const {
        return (from * (duration() - at) + to * at + duration() / 2) / duration();
    }
};
} // namespace nx769j_touch
