// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host regression for the NX769J RGhA scanout conversion.
#include "Nx769jHalfCopy.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {

using Nx769jHalfCopy::Stats;
using Nx769jHalfCopy::convert;

std::array<uint8_t, 32768> table;

uint8_t code(uint16_t half) {
    if (half & 0x8000) return 0;
    return table[half];
}

uint32_t pixel(uint64_t value) {
    const uint16_t r = uint16_t(value);
    const uint16_t g = uint16_t(value >> 16);
    const uint16_t b = uint16_t(value >> 32);
    return 0xff000000u | uint32_t(code(r)) << 16 | uint32_t(code(g)) << 8 | code(b);
}

void require(bool value, const char *message) {
    if (!value) {
        std::fprintf(stderr, "NX769J half-copy test failed: %s\n", message);
        std::exit(1);
    }
}

uint64_t randomValue(uint64_t &state) {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
}

void allHalfCodes() {
    constexpr uint32_t width = 65536;
    std::vector<uint64_t> source(width);
    std::vector<uint32_t> destination(width);
    for (uint32_t i = 0; i < width; ++i) {
        const uint16_t half = uint16_t(i);
        source[i] = uint64_t(half) | uint64_t(half) << 16 | uint64_t(half) << 32 | uint64_t(half) << 48;
    }
    Stats stats{};
    require(convert(destination.data(), uint64_t(width) * 4, uint64_t(width) * 4,
                    source.data(), uint64_t(width) * 8, uint64_t(width) * 8,
                    width, 1, table.data(), &stats), "all-half image did not convert");
    for (uint32_t i = 0; i < width; ++i) {
        require(destination[i] == pixel(source[i]), "half code conversion differs from the scalar reference");
    }
    require(stats.pixels == width && stats.pairs == width / 2 && stats.scalarPixels == 0,
            "aligned even-width statistics are wrong");
}

void realPanel();

void encodedCurveProof() {
    std::array<uint8_t, 32768> encoded{};
    unsigned thresholds = 0;
    uint8_t expected = 0;
    for (uint32_t bits = 0; bits < encoded.size(); ++bits) {
        if (bits < 0x7c00) {
            while (thresholds < 255 && bits >= Nx769jHalfCopy::kEncodedThresholds[thresholds]) {
                ++thresholds;
                ++expected;
            }
            encoded[bits] = expected;
        } else {
            encoded[bits] = bits == 0x7c00 ? 255 : 0;
        }
    }
    require(Nx769jHalfCopy::encodedTable(encoded.data()),
            "the exact encoded threshold curve was rejected");
    const auto saved = table;
    table = encoded;
    allHalfCodes();
    realPanel();
    const uint64_t rgba[] = {0x3c00000000003c00ull, 0x3c003c0000000000ull, 0x3c0000003c000000ull};
    alignas(8) uint8_t rows[52]{};
    std::memcpy(rows + 1, rgba, 24);
    std::memcpy(rows + 27, rgba, 24);
    alignas(8) uint32_t dst[9]{};
    require(convert(dst+1, 28, 16, rows+1, 50, 26, 3, 2, encoded.data()), "unaligned RGhA");
    for (unsigned j : {1u,5u})
        require(dst[j]==0xffff0000 && dst[j+1]==0xff0000ff && dst[j+2]==0xff00ff00,
                "RGhA channels must become opaque BGRA");
    require(!dst[0] && !dst[4] && !dst[8], "BGRA padding");
    table = saved;
    encoded[0x3800] ^= 1;
    require(!Nx769jHalfCopy::encodedTable(encoded.data()),
            "a mutated encoded curve was accepted");
}

void opaqueBlackPairs() {
    constexpr uint32_t width = 1116, height = 64;
    constexpr uint64_t sourceStride = width * 8, destinationStride = width * 4;
    constexpr uint64_t opaqueBlack = uint64_t(0x3c00) << 48;
    std::vector<uint64_t> source(width * height, opaqueBlack);
    std::vector<uint32_t> destination(width * height, 0xa5a5a5a5u);
    const uint8_t savedZero = table[0];
    table[0] = 0;
    Stats stats{};
    const bool converted = convert(destination.data(), destination.size() * sizeof(destination[0]), destinationStride,
                                   source.data(), source.size() * sizeof(source[0]), sourceStride,
                                   width, height, table.data(), &stats);
    table[0] = savedZero;
    require(converted, "opaque black image did not convert");
    for (uint32_t value : destination)
        require(value == 0xff000000u, "opaque black pixel differs from the scalar reference");
    require(stats.pixels == uint64_t(width) * height && stats.pairs == uint64_t(width) * height / 2 &&
            stats.duplicatePairs == stats.pairs && stats.scalarPixels == 0,
            "opaque black pair statistics are wrong");
}

void independentSigns() {
    const uint8_t savedZero = table[0];
    table[0] = 0;
    // Simultaneous opposite signs catch a mask borrowing from another
    // channel. The highest input bit belongs to alpha, which is ignored.
    for (uint64_t i = 0; i <= 0xffff; ++i) {
        const uint64_t rgba = i | ((i ^ 0x8000) << 16) | ((65535 - i) << 32) | (i << 48);
        require(Nx769jHalfCopy::packedPixel(rgba, table.data(), true) == pixel(rgba),
                "channel sign masks differ from scalar conversion");
    }
    constexpr uint64_t grey = UINT64_C(0x3c00395539553955);
    uint64_t src[16] = {grey, grey, grey, grey, 0, UINT64_C(1) << 48, 0, 0,
                        grey, grey, grey, grey, 0, 0, 0, 0};
    alignas(8) uint32_t dst[16]{};
    for (unsigned zero : {0u, 37u}) {
        table[0] = uint8_t(zero);
        Stats stats{};
        require(convert(dst, sizeof(dst), 32, src, sizeof(src), 64, 8, 2, table.data(), &stats),
                "mixed repeated quads rejected");
        for (unsigned j = 0; j < 16; ++j)
            require(dst[j] == pixel(src[j]), "stale cached quad or incorrect alpha");
        require(stats.duplicatePairs == (zero ? 7u : 8u), "duplicate accounting after a table change");
    }
    table[0] = savedZero;
}

void opaqueWhiteQuads() {
    constexpr uint32_t width = 1116, height = 64;
    constexpr uint64_t sourceStride = width * 8, destinationStride = width * 4;
    constexpr uint64_t opaqueWhite = UINT64_C(0x3c003c003c003c00);
    std::vector<uint64_t> source(width * height, opaqueWhite);
    std::vector<uint32_t> destination(width * height, 0xa5a5a5a5u);
    const uint8_t savedWhite = table[0x3c00];
    table[0x3c00] = 255;
    Stats stats{};
    const bool converted = convert(destination.data(), destination.size() * sizeof(destination[0]), destinationStride,
                                   source.data(), source.size() * sizeof(source[0]), sourceStride,
                                   width, height, table.data(), &stats);
    table[0x3c00] = savedWhite;
    require(converted, "opaque white image did not convert");
    for (uint32_t value : destination)
        require(value == 0xffffffffu, "opaque white pixel differs from the scalar reference");
    require(stats.duplicatePairs == uint64_t(width) * height / 2, "opaque white quad statistics are wrong");
}

void realPanel() {
    constexpr uint32_t width = 1116, height = 2480;
    constexpr uint64_t sourceStride = 8960, destinationStride = 4480;
    constexpr uint64_t sourceLength = sourceStride * (height - 1) + uint64_t(width) * 8;
    constexpr uint64_t destinationLength = destinationStride * height + 4096;
    std::vector<uint64_t> source(sourceLength / 8);
    std::vector<uint32_t> destination(destinationLength / 4, 0xa5a5a5a5u);
    uint64_t state = 0x4e58583736394aULL;
    for (uint32_t y = 0; y < height; ++y) {
        auto *row = reinterpret_cast<uint64_t *>(reinterpret_cast<uint8_t *>(source.data()) + uint64_t(y) * sourceStride);
        for (uint32_t x = 0; x < width; ++x) row[x] = randomValue(state);
    }
    Stats stats{};
    require(convert(reinterpret_cast<volatile void *>(destination.data()), destinationLength, destinationStride,
                    source.data(), sourceLength, sourceStride, width, height, table.data(), &stats),
            "real panel did not convert");
    for (uint32_t y = 0; y < height; ++y) {
        const auto *sourceRow = reinterpret_cast<const uint64_t *>(
            reinterpret_cast<const uint8_t *>(source.data()) + uint64_t(y) * sourceStride);
        const auto *destinationRow = reinterpret_cast<const uint32_t *>(
            reinterpret_cast<const uint8_t *>(destination.data()) + uint64_t(y) * destinationStride);
        for (uint32_t x = 0; x < width; ++x) {
            require(destinationRow[x] == pixel(sourceRow[x]), "real panel pixel differs from the scalar reference");
        }
        for (uint64_t byte = uint64_t(width) * 4; byte < destinationStride; byte += 4) {
            require(*reinterpret_cast<const uint32_t *>(reinterpret_cast<const uint8_t *>(destinationRow) + byte) ==
                    0xa5a5a5a5u, "real panel row padding changed");
        }
    }
    require(stats.pixels == uint64_t(width) * height && stats.pairs == uint64_t(width) * height / 2,
            "real panel statistics are wrong");
}

void paddedOddSurface() {
    constexpr uint32_t width = 63, height = 47;
    constexpr uint64_t sourceStride = 512, destinationStride = 320;
    constexpr uint64_t sourceLength = sourceStride * height;
    constexpr uint64_t destinationLength = 16384;
    std::vector<uint8_t> source(sourceLength, 0xcc);
    std::vector<uint8_t> destination(destinationLength, 0x5a);
    uint64_t state = 0x123456789abcdef0ULL;
    for (uint32_t y = 0; y < height; ++y) {
        auto *row = reinterpret_cast<uint64_t *>(source.data() + uint64_t(y) * sourceStride);
        for (uint32_t x = 0; x < width; ++x) row[x] = randomValue(state);
        row[0] = row[1];  // Exercise the equal-pixel fast path.
    }
    std::vector<uint8_t> original = destination;
    Stats stats{};
    require(convert(destination.data(), destinationLength, destinationStride, source.data(), sourceLength,
                    sourceStride, width, height, table.data(), &stats), "padded odd surface did not convert");
    for (uint32_t y = 0; y < height; ++y) {
        const auto *sourceRow = reinterpret_cast<const uint64_t *>(source.data() + uint64_t(y) * sourceStride);
        const auto *destinationRow = reinterpret_cast<const uint32_t *>(destination.data() + uint64_t(y) * destinationStride);
        for (uint32_t x = 0; x < width; ++x) {
            require(destinationRow[x] == pixel(sourceRow[x]), "padded odd pixel differs from the scalar reference");
        }
    }
    for (uint64_t offset = 0; offset < destinationLength; ++offset) {
        const uint64_t row = offset / destinationStride;
        const uint64_t within = offset % destinationStride;
        if (row >= height || within >= uint64_t(width) * 4) {
            require(destination[offset] == original[offset], "odd-surface allocation or row padding changed");
        }
    }
    require(stats.pixels == uint64_t(width) * height && stats.scalarPixels == height,
            "odd-width tail accounting is wrong");
    require(stats.duplicatePairs != 0, "equal-pixel fast path was not recorded");
}

void rejectedRanges() {
    uint64_t source[2] = {};
    uint32_t destination[2] = {};
    Stats stats{};
    require(!convert(destination, 8, 8, source, 16, 16, 2, 1, nullptr, &stats), "null table was accepted");
    require(!convert(destination, 7, 8, source, 16, 16, 2, 1, table.data(), &stats), "short destination was accepted");
    require(!convert(destination, 8, 8, source, 15, 16, 2, 1, table.data(), &stats), "short source was accepted");
    require(!convert(destination, 8, 8, source, 16, 16, 2, 0, table.data(), &stats), "zero height was accepted");
    require(!convert(destination, 8, 6, source, 16, 16, 2, 1, table.data(), &stats), "short destination stride was accepted");
    require(!convert(destination, 8, 8, source, 16, 14, 2, 1, table.data(), &stats), "short source stride was accepted");
    auto *unalignedDestination = reinterpret_cast<volatile void *>(reinterpret_cast<uint8_t *>(destination) + 1);
    require(!convert(unalignedDestination, 8, 8, source, 16, 16, 1, 1, table.data(), &stats),
            "unaligned destination was accepted");
}

}  // namespace

int main() {
    for (uint32_t bits = 0; bits < table.size(); ++bits) table[bits] = uint8_t((bits * 37u + 11u) & 0xffu);
    allHalfCodes();
    encodedCurveProof();
    independentSigns();
    opaqueBlackPairs();
    opaqueWhiteQuads();
    realPanel();
    paddedOddSurface();
    rejectedRanges();
    std::puts("NX769J half-copy: PASS");
    return 0;
}
