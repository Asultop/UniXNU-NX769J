// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// NX769J LUN0. Keep the authenticated root and the historical overlay separate.
namespace nx_owner {
constexpr uint64_t First = 120856320, Blocks = 1048576, Page = 4096;
constexpr uint32_t Chunk = 32;
static_assert(First == 115613440 + 20 * 262144 && First + Blocks <= 122691295, "Data window");
inline bool geometry(uint64_t first, uint64_t last, uint64_t rootBytes) {
    return first == 115613440 && last == 124002047 && rootBytes &&
           rootBytes <= (First - first - 1024) * Page;
}
inline bool range(uint64_t block, uint64_t n) {
    return block < Blocks && n && n <= Chunk && n <= Blocks - block;
}
inline bool validHeader(const uint8_t *p) {
    if (!p) return false;
    const uint8_t magic[] = {'N','X','S','B',0,16,0,0,0,0,16,0,0,0,0,0};
    // Container identity is distinct from the mounted OwnerData volume UUID.
    const uint8_t uuid[] = {0x58,0x70,0xba,0xe7,0x7a,0xd4,0x47,0x82,
                            0xa1,0xd7,0x9a,0xb4,0x83,0xb9,0x88,0x82};
    for (unsigned i = 0; i < 16; ++i)
        if (p[32+i] != magic[i] || p[72+i] != uuid[i]) return false;
    uint64_t a = 0, b = 0;
    constexpr uint64_t mod = 0xffffffff;
    for (unsigned i = 8; i < Page; i += 4) {
        a += uint32_t(p[i]) | uint32_t(p[i+1]) << 8 | uint32_t(p[i+2]) << 16 | uint32_t(p[i+3]) << 24;
        b += a;
    }
    uint64_t lo = mod - (a + b) % mod, hi = mod - (a + lo) % mod;
    for (unsigned i = 0; i < 8; ++i)
        if (p[i] != uint8_t((lo | (hi << 32)) >> (8*i))) return false;
    return true;
}
inline bool container(const uint8_t *p, const uint8_t *seed) {
    // The two checkpoint transaction IDs may differ after a successful boot.
    return validHeader(p) && validHeader(seed);
}

// The caller serializes I/O and owns the staging buffer. Unaligned endpoints
// are read before modification. Every write is durable before completion.
template<class Device, class Buffer>
uint64_t transfer(Device &disk, Buffer &buffer, bool write, uint64_t offset, uint64_t bytes, uint8_t *stage) {
    if (!stage || !bytes || offset >= Blocks * Page || bytes > Blocks * Page - offset) return 0;
    uint64_t done = 0;
    while (done < bytes) {
        const uint64_t at = offset + done;
        const uint64_t first = at / Page, skip = at % Page;
        const uint64_t limit = Chunk * Page - skip;
        const uint64_t take = bytes - done < limit ? bytes - done : limit;
        const uint32_t blocks = uint32_t((skip + take + Page - 1) / Page);
        if (!range(first, blocks)) break;
        if ((!write || skip || take % Page) && !disk.read(first, blocks, stage)) break;
        if (write) {
            if (buffer.read(done, stage + skip, take) != take || !disk.write(first, blocks, stage)) break;
        } else if (buffer.copy(done, stage + skip, take) != take) break;
        done += take;
    }
    return done;
}
}
