// SPDX-License-Identifier: BSD-2-Clause-Patent
// Integer-only RGhA (three half-float channels) to opaque BGRA conversion.
#pragma once

#include <stdint.h>
#if defined(__aarch64__) && defined(__ARM_NEON)
#include <arm_neon.h>
#endif

namespace Nx769jHalfCopy {

struct Stats {
    uint64_t pixels;
    uint64_t pairs;
    uint64_t duplicatePairs;
    uint64_t scalarPixels;
};

// The exact thresholds from NativeHalfCodes.h, duplicated here so the display
// component and its host regression have no dependency on a generated feed.
static constexpr uint16_t kEncodedThresholds[255] = {
    0x1805,0x1e07,0x2106,0x2308,0x2485,0x2586,0x2687,0x2788,0x2845,0x28c5,0x2946,0x29c6,0x2a47,0x2ac7,0x2b48,0x2bc8,
    0x2c25,0x2c65,0x2ca5,0x2ce5,0x2d26,0x2d66,0x2da6,0x2de6,0x2e27,0x2e67,0x2ea7,0x2ee7,0x2f28,0x2f68,0x2fa8,0x2fe8,
    0x3015,0x3035,0x3055,0x3075,0x3095,0x30b5,0x30d5,0x30f5,0x3116,0x3136,0x3156,0x3176,0x3196,0x31b6,0x31d6,0x31f6,
    0x3217,0x3237,0x3257,0x3277,0x3297,0x32b7,0x32d7,0x32f7,0x3318,0x3338,0x3358,0x3378,0x3398,0x33b8,0x33d8,0x33f8,
    0x340d,0x341d,0x342d,0x343d,0x344d,0x345d,0x346d,0x347d,0x348d,0x349d,0x34ad,0x34bd,0x34cd,0x34dd,0x34ed,0x34fd,
    0x350e,0x351e,0x352e,0x353e,0x354e,0x355e,0x356e,0x357e,0x358e,0x359e,0x35ae,0x35be,0x35ce,0x35de,0x35ee,0x35fe,
    0x360f,0x361f,0x362f,0x363f,0x364f,0x365f,0x366f,0x367f,0x368f,0x369f,0x36af,0x36bf,0x36cf,0x36df,0x36ef,0x36ff,
    0x3710,0x3720,0x3730,0x3740,0x3750,0x3760,0x3770,0x3780,0x3790,0x37a0,0x37b0,0x37c0,0x37d0,0x37e0,0x37f0,0x3800,
    0x3809,0x3811,0x3819,0x3821,0x3829,0x3831,0x3839,0x3841,0x3849,0x3851,0x3859,0x3861,0x3869,0x3871,0x3879,0x3881,
    0x3889,0x3891,0x3899,0x38a1,0x38a9,0x38b1,0x38b9,0x38c1,0x38c9,0x38d1,0x38d9,0x38e1,0x38e9,0x38f1,0x38f9,0x3902,
    0x390a,0x3912,0x391a,0x3922,0x392a,0x3932,0x393a,0x3942,0x394a,0x3952,0x395a,0x3962,0x396a,0x3972,0x397a,0x3982,
    0x398a,0x3992,0x399a,0x39a2,0x39aa,0x39b2,0x39ba,0x39c2,0x39ca,0x39d2,0x39da,0x39e2,0x39ea,0x39f2,0x39fa,0x3a03,
    0x3a0b,0x3a13,0x3a1b,0x3a23,0x3a2b,0x3a33,0x3a3b,0x3a43,0x3a4b,0x3a53,0x3a5b,0x3a63,0x3a6b,0x3a73,0x3a7b,0x3a83,
    0x3a8b,0x3a93,0x3a9b,0x3aa3,0x3aab,0x3ab3,0x3abb,0x3ac3,0x3acb,0x3ad3,0x3adb,0x3ae3,0x3aeb,0x3af3,0x3afb,0x3b04,
    0x3b0c,0x3b14,0x3b1c,0x3b24,0x3b2c,0x3b34,0x3b3c,0x3b44,0x3b4c,0x3b54,0x3b5c,0x3b64,0x3b6c,0x3b74,0x3b7c,0x3b84,
    0x3b8c,0x3b94,0x3b9c,0x3ba4,0x3bac,0x3bb4,0x3bbc,0x3bc4,0x3bcc,0x3bd4,0x3bdc,0x3be4,0x3bec,0x3bf4,0x3bfc,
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

// Expand the three half sign bits into disjoint 16-bit masks. Negative
// channels map to index zero on both NativeHalfCodes tables. The original
// scalar path handles nonstandard tables whose index zero is nonzero.
static inline uint32_t packedPixel(uint64_t value, const uint8_t *table, bool zeroMapsBlack) {
    if (!zeroMapsBlack) {
        return 0xff000000u | uint32_t(code(uint16_t(value), table)) << 16 |
            uint32_t(code(uint16_t(value >> 16), table)) << 8 | code(uint16_t(value >> 32), table);
    }
    const uint64_t signs = (value >> 15) & UINT64_C(0x000100010001);
    value &= ~(signs * UINT64_C(0xffff));
    return 0xff000000u | uint32_t(table[uint16_t(value)]) << 16 |
        uint32_t(table[uint16_t(value >> 16)]) << 8 | table[uint16_t(value >> 32)];
}

static inline __attribute__((always_inline)) uint64_t pair(uint64_t first, uint64_t second, const uint8_t *table, Stats &stats,
                            bool zeroMapsBlack) {
    const uint32_t left = packedPixel(first, table, zeroMapsBlack);
    if (first == second || (zeroMapsBlack && rgbZero(first | second))) {
        ++stats.duplicatePairs;
        return uint64_t(left) | uint64_t(left) << 32;
    }
    return uint64_t(left) | uint64_t(packedPixel(second, table, zeroMapsBlack)) << 32;
}

// Exact encoded-half conversion without floating point. A normal half below
// one is (1024 + mantissa) * 2^(exponent - 25), so round(value * 255) is one
// 32-bit multiply, add and shift. This matches NativeHalfCodes::kEncoded for
// every 16-bit pattern and avoids kernel SIMD state.
static inline uint8_t encodedCode(uint16_t bits) {
    if (bits & 0x8000) return 0;
    if (bits >= 0x7c00) return bits == 0x7c00 ? 255 : 0;
    if (bits >= 0x3c00) return 255;
    const unsigned exponent = (bits >> 10) & 0x1f;
    if (!exponent) return 0;
    const uint32_t denom = 1u << (25 - exponent);
    const uint32_t numerator = (1024u + (bits & 0x3ff)) * 510u + denom;
    return uint8_t(numerator >> (26 - exponent));
}

static inline uint32_t encodedPixel(uint64_t value) {
    return 0xff000000u | uint32_t(encodedCode(uint16_t(value))) << 16 |
        uint32_t(encodedCode(uint16_t(value >> 16))) << 8 |
        encodedCode(uint16_t(value >> 32));
}

static inline __attribute__((always_inline)) uint64_t encodedPair(
    uint64_t first, uint64_t second, Stats &stats) {
    const uint32_t left = encodedPixel(first);
    if (first == second || rgbZero(first | second)) {
        ++stats.duplicatePairs;
        return uint64_t(left) | uint64_t(left) << 32;
    }
    return uint64_t(left) | uint64_t(encodedPixel(second)) << 32;
}

// The encoded curve is exactly round(clamp(value, 0, 1) * 255), but the
// public converter still accepts arbitrary lookup tables. Verify every boundary
// of the 32 KiB positive-half table before selecting the vector path. Linear,
// custom and mutated tables fail this proof and continue through the scalar
// table path below.
static inline bool encodedTable(const uint8_t *table) {
    unsigned thresholds = 0;
    uint8_t expected = 0;
    for (uint32_t bits = 0; bits < 0x7c00; ++bits) {
        while (thresholds < 255 && bits >= kEncodedThresholds[thresholds]) {
            ++thresholds;
            ++expected;
        }
        if (table[bits] != expected) return false;
    }
    if (table[0x7c00] != 255) return false;
    // Keep the one-byte-shifted tail scalar. Vectorizing this load creates an
    // unaligned 128-bit access in boot environments that still enable A.
    const volatile uint8_t *tail = table + 0x7c01;
    for (uint32_t bits = 0; bits < (32768 - 0x7c01); ++bits)
        if (tail[bits]) return false;
    return true;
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
    // The producer and panel have independent pitches. Use the exact table for
    // both curves and keep the misaligned source or destination on the byte-safe path.
    const bool paired = !(reinterpret_cast<uintptr_t>(outBase) & 7) &&
        !(reinterpret_cast<uintptr_t>(inBase) & 7) &&
        !(destinationStride & 7) && !(sourceStride & 7);
    // Per-call only. Every pixel is still read and every visible pair stored.
    uint64_t previous = 0;
    uint64_t repeated = UINT64_C(0xff000000ff000000) | uint64_t(table[0]) * UINT64_C(0x01010100010101);
    for (uint32_t y = 0; y < height; ++y) {
        auto *out = reinterpret_cast<volatile uint32_t *>(outBase + uint64_t(y) * destinationStride);
        const uint8_t *in = inBase + uint64_t(y) * sourceStride;
        uint32_t x = 0;
        if (paired) {
            const auto *in64 = reinterpret_cast<const uint64_t *>(in);
            auto *out64 = reinterpret_cast<volatile uint64_t *>(out);
            for (; width - x >= 4; x += 4) {
                if (width - x > 32 && !(x & 7))
                    __builtin_prefetch(in64 + x + 32, 0, 0);
                const uint64_t p0 = in64[x], p1 = in64[x + 1];
                const uint64_t p2 = in64[x + 2], p3 = in64[x + 3];
                if (!((p0 ^ p1) | (p2 ^ p3) | (p0 ^ p2))) {
                    if (p0 != previous) {
                        previous = p0;
                        const uint32_t value = packedPixel(p0, table, zeroMapsBlack);
                        repeated = uint64_t(value) | uint64_t(value) << 32;
                    }
                    out64[x / 2] = repeated;
                    out64[x / 2 + 1] = repeated;
                    counted.duplicatePairs += 2;
                } else {
                    out64[x / 2] = pair(p0, p1, table, counted, zeroMapsBlack);
                    out64[x / 2 + 1] = pair(p2, p3, table, counted, zeroMapsBlack);
                }
                counted.pairs += 2;
            }
            for (; width - x >= 2; x += 2) {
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
