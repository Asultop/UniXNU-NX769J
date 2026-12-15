// SPDX-License-Identifier: BSD-2-Clause-Patent
// Gen7 HWSCHED command and inline reply format. Operate only on private RAM.
#pragma once
#include "GmuHwsched.h"

namespace nx_gpu { namespace hfi {
constexpr unsigned Capacity = gmu::RingWords, MaxAck = 19;
constexpr uint32_t Padding = 0xfafafafa, Profile = 1u << 19;
static_assert(Capacity == 1024, "70901 queue size in words");

// The caller allocates the sequence. KGSL keeps its low twelve bits, including zero.
inline bool header(uint32_t id, unsigned words, unsigned sequence, uint32_t &out) {
    if (id > 255 || words == 0 || words > 255) return false;
    out = id | (words << 8) | ((sequence & 0xfff) << 20);
    return true;
}

struct Cursor {
    unsigned read, write;
    bool valid() const { return read < Capacity && write < Capacity && !((read | write) & 3); }
    unsigned used() const { return (write + Capacity - read) % Capacity; }
};
constexpr unsigned padded(unsigned count) { return (count + 3) & ~3u; }

// A template has an ID and either a zero length or the final length.
// Leave at least one slot unused so that equal indices always mean empty.
inline bool prepare(Cursor pos, uint32_t first, unsigned words, unsigned sequence, uint32_t &result) {
    uint32_t packed;
    if (!pos.valid() || !header(first & 255, words, sequence, packed) ||
        (first != (packed & 255) && first != (packed & 0xffff)) ||
        padded(words) >= Capacity - pos.used()) return false;
    result = packed;
    return true;
}

// The command must be disjoint from the ring. No shared cursor, DMA or doorbell.
inline bool enqueuePrivate(uint32_t (&ring)[Capacity], Cursor &pos, const uint32_t *cmd,
                    unsigned words, unsigned sequence, uint32_t &request) {
    if (!cmd || !words || words > 255 || gmu::detail::aliases(ring, sizeof(ring), cmd, words * 4) ||
        !prepare(pos, cmd[0], words, sequence, request)) return false;
    const unsigned span = padded(words);
    for (unsigned i = 0; i < span; ++i)
        ring[(pos.write + i) % Capacity] = !i ? request : i < words ? cmd[i] : Padding;
    pos.write = (pos.write + span) % Capacity;
    return true;
}

enum class Reply { Empty, Partial, Invalid, Mismatch, Failed, Accepted };
// Decode a stable copy of queue 1. Only a complete matching reply advances
// the local read index. Both generic and core-start check the result word.
inline Reply acknowledge(const uint32_t (&ring)[Capacity], Cursor &pos, uint32_t request) {
    if (!pos.valid() || !(request & 0xff00) || (request & 0x70000)) return Reply::Invalid;
    if (pos.read == pos.write) return Reply::Empty;
    const auto first = ring[pos.read];
    const unsigned count = (first >> 8) & 255;
    if ((first & 0xf0000) != 0x10000 || count < 3 || count > MaxAck) return Reply::Invalid;
    if (pos.used() < padded(count)) return Reply::Partial;
    if ((ring[pos.read + 1] ^ request) & ~Profile) return Reply::Mismatch;
    const auto result = ring[pos.read + 2];
    pos.read = (pos.read + padded(count)) % Capacity;
    return result ? Reply::Failed : Reply::Accepted;
}
}} // namespace nx_gpu::hfi
