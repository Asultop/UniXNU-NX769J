// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX721JDisplayGeometry28 / NX721JTouchLayout26. See dpu/z60u/LICENSE.z60u.
// Only the render server gets the larger geometry. GOP and the splash
// reservation keep the firmware's physical dimensions for the whole boot.
#pragma once
#include <stdint.h>

extern "C" bool nx769j_logical_canvas(void);
namespace NxCanvas {
constexpr uint32_t W = 1206, H = 2622, PanelW = 1116, PanelH = 2480;
constexpr int64_t Crop = int64_t(W) * PanelH - int64_t(PanelW) * H;
constexpr uint16_t hidX(uint16_t x) {
    constexpr int64_t den = int64_t(W) * PanelH, num = int64_t(PanelW) * H;
    return uint16_t((32767 * den + (int64_t(2) * x - 32767) * num + den) / (2 * den));
}
static_assert(hidX(0) + hidX(32767) == 32767 && hidX(0) > 0, "centred crop");

// Intersect a logical destination with the panel and apply the same
// clipping to the source. Round edges to the nearest physical pixel.
inline bool project(uint32_t *src, uint32_t *dst) {
    for (unsigned a = 0; a < 2; ++a) {
        const auto extent = a ? H : W, pixels = a ? PanelH : PanelW;
        if (!src[a+2] || !dst[a+2] || dst[a] >= extent || dst[a+2] > extent-dst[a] ||
            src[a+2] > UINT32_MAX-src[a]) return false;
        const int64_t start = 2LL * dst[a] * PanelH - (a ? 0 : Crop);
        const int64_t span = 2LL * dst[a+2] * PanelH;
        const int64_t end = start + span, limit = 2LL * pixels * H;
        if (start >= limit || end <= 0 || src[a+2] > 16384) return false;
        const auto left = start < 0 ? -start : 0, right = end > limit ? end-limit : 0;
        const auto skip = (left * src[a+2] + span/2) / span;
        const auto drop = (right * src[a+2] + span/2) / span;
        if (skip + drop >= src[a+2]) return false;
        src[a] += uint32_t(skip);
        src[a+2] -= uint32_t(skip + drop);
        dst[a] = uint32_t((start + left + H) / (2 * H));
        const auto edge = uint32_t((end - right + H) / (2 * H));
        if (edge <= dst[a] || edge > pixels) return false;
        dst[a+2] = edge - dst[a];
    }
    return true;
}
}
