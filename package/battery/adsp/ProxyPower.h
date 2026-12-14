// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J DRV2 and AOSS handoff. Offsets follow the pineapple vendor FDT,
// GoodixBus.cpp and the Sheng/Houji QcomQmp and QcomRpmh implementations.
#pragma once
#include "CmdDb.h"

namespace nx769j_power {
struct ProxyPlan {
    static constexpr uint32_t Requested = 0x180;
    uint32_t cxIndex, mxIndex, cxLevel, mxLevel;

    static bool select(const Resource &r, uint32_t &index, uint32_t &level) {
        if (!r.count || r.count > 16 || !r.address) return false;
        for (unsigned i = 0; i < r.count; ++i) {
            if (r.levels[i] < Requested) continue;
            index = i;
            level = r.levels[i];
            return true;
        }
        return false;
    }
    bool resolve(const Resource &cx, const Resource &mx, const Resource &xo) {
        *this = {};
        ProxyPlan result = {};
        if (!xo.address || !xo.count || xo.address == cx.address || xo.address == mx.address ||
            cx.address == mx.address || !select(cx, result.cxIndex, result.cxLevel) ||
            !select(mx, result.mxIndex, result.mxLevel)) return false;
        *this = result;
        return true;
    }
};

struct AppsRsc {
    static constexpr uint32_t Base = 0x17a20000, Size = 0x10000, Tcs = 0xd00;
    uint32_t id, pending, idle;

    template<class Read>
    bool inspect(Read read) {
        idle = pending = 0;
        id = read(0);
        const unsigned version = (id >> 16) & 255;
        if (version != 2 && version != 3) return false;
        pending = read(Tcs + 4) & 7;
        for (unsigned i = 0; i < 3; ++i) {
            const uint32_t ctl = Tcs + i * 672 + (version == 3 ? 0x24 : 0x14);
            if (read(ctl + 4) == 1 && !read(ctl + 8) && !(read(ctl) & (1u << 24))) idle |= 1u << i;
        }
        pending |= read(Tcs + 4) & 7;
        idle &= ~pending;
        return true;
    }
};

struct Aoss {
    static constexpr uint32_t Base = 0xc300000, Size = 0x400, Up = 0xffff;
    enum Status : unsigned { Open, Invalid, Changed, Closed, Busy };
    uint32_t magic, version, up, offset, size, pending;
    uint32_t channel, ack, peerOffset, peerSize, peerPending, features;

    // Validate both spans before reading either length word. Leave payloads,
    // interrupt state and acknowledgements alone.
    template<class Read>
    Status inspect(Read read) {
        *this = {};
        uint32_t d[15];
        for (unsigned i = 0; i < 15; ++i) d[i] = read(4 * i);
        magic = d[0]; version = d[1]; size = d[13]; offset = d[14];
        features = d[2]; peerSize = d[7]; peerOffset = d[8]; channel = d[11]; ack = d[12];
        if (magic != 0x4d41494c || version != 1 || (offset & 3) || offset < sizeof(d) ||
            offset > Size || size < 104 || size > Size - offset) return Invalid;
        if (peerSize && (peerSize < 4 || peerOffset < sizeof(d) || peerOffset > Size ||
            (peerOffset & 3) || peerSize > Size - peerOffset ||
            (peerOffset < offset + size && offset < peerOffset + peerSize))) return Invalid;
        for (unsigned i = 0; i < 8; ++i) {
            const uint32_t word = d[(i < 4 ? 3 : 5) + i];
            if (word == Up) up |= 1u << i;
        }
        pending = read(offset);
        if (peerSize) peerPending = read(peerOffset);
        for (unsigned i = 0; i < 15; ++i) if (d[i] != read(4 * i)) return Changed;
        if (pending != read(offset) || (peerSize && peerPending != read(peerOffset))) return Changed;
        if (up != 255) return Closed;
        return (pending || peerPending) ? Busy : Open;
    }
};
} // namespace nx769j_power
