// SPDX-License-Identifier: BSD-2-Clause-Patent
// Integer-only RGhA (three half-float channels) to opaque BGRA conversion.
#pragma once

#include <stdint.h>

namespace Nx769jHalfCopy {

struct Stats {
    uint64_t pixels;
    uint64_t pairs;
    uint64_t duplicatePairs;
    uint64_t scalarPixels;
};

static inline uint8_t code(uint16_t half, const uint8_t *table) {
    return (half & 0x8000) ? 0 : table[half];
}

static inline bool rgbZero(uint64_t value) {
    return !(value & UINT64_C(0x0000ffffffffffff));
}

static inline uint32_t pixel(uint64_t value, const uint8_t *table) {
    // The opaque background dominates the compositor frames. Its alpha half can
    // be 1.0 while every colour channel remains zero.
    if (rgbZero(value) && !table[0]) return 0xff000000u;
    const uint32_t r = uint32_t(value) & 0xffff;
    const uint32_t g = uint32_t(value >> 16) & 0xffff;
    const uint32_t b = uint32_t(value >> 32) & 0xffff;
    if (r == g && g == b) {
        const uint8_t grey = code(uint16_t(r), table);
        return 0xff000000u | uint32_t(grey) << 16 | uint32_t(grey) << 8 | grey;
    }
    return 0xff000000u | uint32_t(code(uint16_t(r), table)) << 16 |
        uint32_t(code(uint16_t(g), table)) << 8 | code(uint16_t(b), table);
}

static inline uint64_t load64(const void *source) {
    uint64_t value;
    __builtin_memcpy(&value, source, sizeof(value));
    return value;
}

static inline uint64_t pair(uint64_t first, uint64_t second, const uint8_t *table, Stats &stats,
                            bool zeroMapsBlack) {
    if (zeroMapsBlack && rgbZero(first) && rgbZero(second)) {
        ++stats.duplicatePairs;
        return UINT64_C(0xff000000ff000000);
    }
    const uint32_t firstOut = pixel(first, table);
    uint32_t secondOut = firstOut;
    if (first != second) {
        secondOut = pixel(second, table);
    } else {
        ++stats.duplicatePairs;
    }
    return uint64_t(firstOut) | uint64_t(secondOut) << 32;
}

static inline bool checkedEnd(uint64_t stride, uint32_t height, uint64_t rowBytes,
                              uint64_t length, uint64_t &end) {
    if (!height || stride < rowBytes) return false;
    const uint64_t rows = uint64_t(height - 1);
    if (rows && stride > (UINT64_MAX - rowBytes) / rows) return false;
    end = stride * rows + rowBytes;
    return end <= length;
}

// Convert only the visible rectangle. A widened block store is deliberately
// not used here: the surrounding row and allocation padding must stay intact.
static inline bool convert(volatile void *destination, uint64_t destinationLength,
                           uint64_t destinationStride, const void *source,
                           uint64_t sourceLength, uint64_t sourceStride,
                           uint32_t width, uint32_t height, const uint8_t *table,
                           Stats *stats = nullptr) {
    if (stats) *stats = {};
    if (!table || !height) return false;
    const uint64_t destinationRow = uint64_t(width) * 4;
    const uint64_t sourceRow = uint64_t(width) * 8;
    uint64_t destinationEnd = 0, sourceEnd = 0;
    if (!checkedEnd(destinationStride, height, destinationRow, destinationLength, destinationEnd) ||
        !checkedEnd(sourceStride, height, sourceRow, sourceLength, sourceEnd)) {
        return false;
    }
    if (!width) return true;

    auto *outBase = static_cast<volatile uint8_t *>(destination);
    const auto *inBase = static_cast<const uint8_t *>(source);
    if (!outBase || !inBase || (reinterpret_cast<uintptr_t>(outBase) & 3) || (destinationStride & 3)) {
        return false;
    }

    Stats counted{};
    const bool zeroMapsBlack = !table[0];
    const bool paired = !(reinterpret_cast<uintptr_t>(outBase) & 7) &&
        !(reinterpret_cast<uintptr_t>(inBase) & 7) &&
        !(destinationStride & 7) && !(sourceStride & 7);
    for (uint32_t y = 0; y < height; ++y) {
        auto *out = reinterpret_cast<volatile uint32_t *>(outBase + uint64_t(y) * destinationStride);
        const uint8_t *in = inBase + uint64_t(y) * sourceStride;
        uint32_t x = 0;
        if (paired) {
            const auto *in64 = reinterpret_cast<const uint64_t *>(in);
            auto *out64 = reinterpret_cast<volatile uint64_t *>(out);
            for (; x + 3 < width; x += 4) {
                const uint64_t p0 = in64[x], p1 = in64[x + 1];
                const uint64_t p2 = in64[x + 2], p3 = in64[x + 3];
                if (zeroMapsBlack && !((p0 | p1 | p2 | p3) & UINT64_C(0x0000ffffffffffff))) {
                    out64[x / 2] = UINT64_C(0xff000000ff000000);
                    out64[x / 2 + 1] = UINT64_C(0xff000000ff000000);
                    counted.duplicatePairs += 2;
                } else if (p0 == p1 && p1 == p2 && p2 == p3) {
                    const uint32_t value = pixel(p0, table);
                    const uint64_t pixels = uint64_t(value) | uint64_t(value) << 32;
                    out64[x / 2] = pixels;
                    out64[x / 2 + 1] = pixels;
                    counted.duplicatePairs += 2;
                } else {
                    out64[x / 2] = pair(p0, p1, table, counted, zeroMapsBlack);
                    out64[x / 2 + 1] = pair(p2, p3, table, counted, zeroMapsBlack);
                }
                counted.pairs += 2;
            }
            for (; x + 1 < width; x += 2) {
                out64[x / 2] = pair(in64[x], in64[x + 1], table, counted, zeroMapsBlack);
                ++counted.pairs;
            }
            if (x < width) {
                out[x] = pixel(in64[x], table);
                ++counted.scalarPixels;
            }
        } else {
            for (; x < width; ++x) {
                out[x] = pixel(load64(in + uint64_t(x) * 8), table);
                ++counted.scalarPixels;
            }
        }
    }
    counted.pixels = uint64_t(width) * height;
    if (stats) *stats = counted;
    return true;
}

}  // namespace Nx769jHalfCopy
