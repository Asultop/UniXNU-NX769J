// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J cmd-db, adapted from houji 99beb10 HoujiCmdDb.h and GoodixBus.cpp.
// Fetch only slave headers, names and the requested resource. Keep the
// duplicate check for power rails. No TCS or RSC access here.
#pragma once
#include <stdint.h>

namespace nx769j_power {
constexpr uint64_t CmdDbBase = 0x81c60000;
constexpr uint32_t CmdDbSize = 0x20000;
struct Resource {
    uint32_t address, count;
    uint16_t levels[16];
};

struct BcmAux {
    uint32_t unit;
    uint16_t width;
    uint8_t vcd;
};

struct CmdDb {
    const volatile uint32_t *base;
    unsigned reads;

    bool word(uint32_t off, uint32_t &v) {
        if (!base || (off & 3) || off > CmdDbSize - 4 || reads >= 8192) return false;
        ++reads;
        v = base[off / 4];
        return true;
    }
    bool find(const char (&name)[9], unsigned slave, Resource &out, BcmAux *bcm = nullptr) {
        if (bcm && slave != 5) return false;
        BcmAux metadata{};
        uint32_t key[2] = {}, magic;
        for (unsigned i = 0; i < 8; ++i)
            key[i / 4] |= uint32_t(uint8_t(name[i])) << (8 * (i % 4));
        if (!word(4, magic) || magic != 0x0c0330db) return false;
        Resource result = {};
        for (unsigned i = 0; i < 8; ++i) {
            uint32_t a, b;
            if (!word(8 + i * 16, a) || !word(12 + i * 16, b)) return false;
            if (!(a & 0xffff)) break;
            const unsigned start = 144 + (a >> 16), data = 144 + (b & 0xffff), count = b >> 16;
            if ((start & 3) || start > CmdDbSize || count > (CmdDbSize - start) / 24) return false;
            for (unsigned j = 0; j < count; ++j) {
                const unsigned off = start + j * 24;
                uint32_t lo, hi;
                if (!word(off, lo) || !word(off + 4, hi)) return false;
                if (lo != key[0] || hi != key[1]) continue;
                if (result.address || (a & 0xffff) != slave || !word(off + 16, result.address) ||
                    !result.address || ((result.address >> 16) & 7) != slave) return false;
                if (bcm) {
                    uint32_t descriptor, geometry;
                    if (!word(off + 20, descriptor) || (descriptor & 0xffff) != 8) return false;
                    const unsigned at = data + (descriptor >> 16);
                    if (at > CmdDbSize - 8 || !word(at, metadata.unit) ||
                        !word(at + 4, geometry) || (geometry >> 24)) return false;
                    metadata.width = uint16_t(geometry);
                    metadata.vcd = uint8_t(geometry >> 16);
                }
                // Only ARC resources use a list of little-endian voltage levels.
                if (slave != 3) continue;
                uint32_t aux;
                if (!word(off + 20, aux)) return false;
                unsigned at = data + (aux >> 16), length = aux & 0xffff;
                if ((at & 1) || !length || (length & 1) || length > 32 ||
                    at > CmdDbSize || length > CmdDbSize - at) return false;
                for (unsigned k = 0; k < length; k += 2, at += 2) {
                    uint32_t pair;
                    if (!word(at & ~3u, pair)) return false;
                    uint16_t v = uint16_t(pair >> ((at & 2) * 8));
                    if (k && !v) break;
                    if (k && v < result.levels[result.count - 1]) return false;
                    result.levels[result.count++] = v;
                }
            }
        }
        if (!result.address) return false;
        if (bcm) *bcm = metadata;
        out = result;
        return true;
    }
};
} // namespace nx769j_power
