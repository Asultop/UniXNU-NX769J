// SPDX-License-Identifier: BSD-2-Clause-Patent
// One host SMEM image shared by the adapter and a simulated peer.
#pragma once
#include "../GlinkAdapter.h"
#include <cassert>
#include <cstring>

namespace nx769j_power {
struct MappedEdge {
    static constexpr unsigned Part = 0x19f000, Table = SmemSize - 4096;
    static constexpr unsigned Desc = Part + 48, Tx = Desc + 48, TxSize = 0x4000;
    static constexpr unsigned In = Tx + TxSize + 16, Out = In + 360;
    static constexpr unsigned Rx = Out + 360, RxSize = 256;
    static inline uint32_t mem[SmemSize / 4];
    uint32_t *part = mem + Part / 4, *d = mem + Desc / 4, *in = mem + In / 4;
    uint32_t *tx = mem + Tx / 4, *rx = mem + Rx / 4;
    unsigned checks = 0, revokeAt = 0, kicks = 0;
    uint32_t bellHead = 0, bellTail = 0;
    bool deliver = true;

    static void item(unsigned offset, unsigned id, unsigned bytes, unsigned pad = 0) {
        auto h = mem + (offset - 16) / 4;
        h[0] = id << 16 | 0xa5a5;
        h[1] = bytes;
        h[2] = pad;
    }

    void addRx() {
        item(Rx, 480, RxSize);
        part[3] = Rx + RxSize - Part;
    }

    explicit MappedEdge(bool withRx = true) {
        std::memset(mem, 0, sizeof(mem));
        auto table = mem + Table / 4;
        table[0] = 0x434f5424;
        table[1] = table[2] = 1;
        table[8] = Part;
        table[9] = Table - Part;
        table[11] = 2u << 16;
        table[12] = 32;
        part[0] = 0x54525024;
        part[1] = table[11];
        part[2] = part[4] = table[9];
        part[3] = Rx - 16 - Part;
        item(Desc, 478, 32);
        item(Tx, 479, TxSize);
        item(In, 443, 344, 4);
        item(Out, 429, 344, 4);
        in[0] = 0x504d5324;
        in[1] = 0x101;
        in[2] = 2;
        in[3] = 0x10010;
        std::memcpy(in + 5, "slave-kernel", 13);
        auto ap = mem + Out / 4;
        ap[0] = in[0]; ap[1] = in[1]; ap[2] = 2u << 16; ap[3] = 16;
        if (withRx) addRx();
    }

    static bool owns(void *ctx, uint64_t generation) {
        auto &m = *static_cast<MappedEdge *>(ctx);
        return generation && ++m.checks != m.revokeAt;
    }

    static bool ring(void *ctx, uint32_t client, uint32_t signal) {
        auto &m = *static_cast<MappedEdge *>(ctx);
        assert(client == 3 && signal == 0);
        m.bellHead = m.d[1];
        m.bellTail = m.d[2];
        ++m.kicks;
        return m.deliver;
    }

    GlinkAdapter::Owner owner() { return {mem, sizeof(mem), this, owns, ring}; }
};
} // namespace nx769j_power
