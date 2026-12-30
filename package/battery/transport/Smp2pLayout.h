// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// SMEM layout from Houji QcomSmem.c at 99beb10. See ../adsp/LICENSE.
#pragma once
#include "../adsp/Survey.h"

namespace nx769j_power {
// First-match lookup suffices for the survey. A writer needs a unique
// partition, both complete item lists and the exact bounds of the free gap.
struct Smp2pLayout {
    static constexpr uint32_t Data = (Smp2p::ItemBytes + 7) & ~7u, Extent = 16 + Data;
    HoujiSmemPart part{};
    uint32_t in = 0, out = 0;

    bool follows(const Smp2pLayout &old) const {
        return part.offset == old.part.offset && part.size == old.part.size &&
               part.hosts == old.part.hosts && part.cacheline == old.part.cacheline &&
               part.uncached >= old.part.uncached && part.cached <= old.part.cached &&
               out == old.out && (old.in ? in == old.in : !in || in >= part.offset + old.part.uncached + 16);
    }

    // Metadata only. Give the live reader its own budget. On failure no
    // partial result survives, even when reusing a previous good layout.
    bool scan(HoujiSmemReader &r) {
        Smp2pLayout result;
        const bool ok = result.walk(r);
        if (!ok && !r.error) r.error = HoujiSmemInvalid;
        *this = ok ? result : Smp2pLayout{};
        return ok;
    }

    // Both cold and transferred GLINK writers need an unambiguous
    // partition and the same uncached FIFOs as the first-match survey.
    // This check grants no ownership and never reads FIFO payloads.
    bool scanGlink(HoujiSmemReader &r, Survey &s) {
        if (scan(r) && !s.scan(r) && s.txLayout() && s.valid == s.present &&
            in == s.offsets[Survey::In] && out == s.offsets[Survey::Out] &&
            s.part.offset == part.offset && s.part.size == part.size &&
            s.part.hosts == part.hosts && s.part.cacheline == part.cacheline &&
            s.part.uncached == part.uncached && s.part.cached == part.cached &&
            uniqueFifos(r, s) && !houji_smem_same_header(&r, &s.part)) return true;
        *this = {};
        s = {};
        return false;
    }

private:
    static bool uniqueFifos(HoujiSmemReader &r, const Survey &s) {
        const auto &p = s.part;
        unsigned seen = 0;
        const unsigned slot = p.cacheline < 16 ? 16 : p.cacheline;
        for (unsigned cached = 0; cached < 2; ++cached) {
            unsigned at = cached ? p.size : 32;
            while (cached ? at > p.cached : at < p.uncached) {
                if (cached && at - p.cached <= slot) return false;
                const unsigned addr = p.offset + (cached ? at - slot : at);
                uint32_t tag, bytes, pads;
                if (!houji_smem_read(&r, addr, &tag) || (tag & 0xffff) != 0xa5a5 ||
                    !houji_smem_read(&r, addr + 4, &bytes) ||
                    !houji_smem_read(&r, addr + 8, &pads)) return false;
                unsigned id = tag >> 16;
                if (id >= 478 && id <= 480) {
                    unsigned bit = 1u << (id - 478);
                    const unsigned item = Survey::Desc + (id - 478);
                    if (cached || (seen & bit) || pads ||
                        s.offsets[item] != addr + 16 || s.sizes[item] != bytes) return false;
                    seen |= bit;
                }
                const uint64_t extent = uint64_t(bytes) + (cached ? slot : 16 + (pads >> 16));
                if (extent > (cached ? at - p.cached : p.uncached - at)) return false;
                at = cached ? at - extent : at + extent;
            }
        }
        return seen == (s.sizes[Survey::Rx] ? 7u : 3u);
    }

    bool walk(HoujiSmemReader &r) {
        if (r.size != SmemSize) return false;
        const int rc = houji_smem_partition_ro(&r, 0, 2, &part);
        if (rc) { r.error = rc; return false; }
        if (!exclusive(r)) return false;
        uint32_t at = 32;
        while (at < part.uncached) {
            uint32_t id, bytes, pads;
            if (part.uncached - at < 16 || !header(r, at, id, bytes, pads)) return false;
            const uint32_t prefix = 16 + (pads >> 16);
            if (prefix > part.uncached - at || bytes > part.uncached - at - prefix ||
                ((at + prefix + bytes) & 7)) return false;
            if (id == 429 || id == 443) {
                auto &offset = id == 429 ? out : in;
                if (offset || bytes != Data || pads != Data - Smp2p::ItemBytes) return false;
                offset = part.offset + at + prefix;
            }
            at += prefix + bytes;
        }

        // Cached payloads grow down, immediately below a cache-line slot.
        const uint32_t slot = part.cacheline < 16 ? 16 : part.cacheline;
        at = part.size;
        while (at > part.cached) {
            uint32_t id, bytes, pads;
            if (at - part.cached <= slot || !header(r, at - slot, id, bytes, pads) ||
                bytes > at - part.cached - slot || (bytes & 3) ||
                ((pads >> 16) && (pads >> 16) != slot - 16) || id == 429 || id == 443) return false;
            at -= slot + bytes;
        }
        HoujiSmemPart again{};
        if (houji_smem_partition_ro(&r, 0, 2, &again) || part.offset != again.offset ||
            part.size != again.size || part.hosts != again.hosts || part.cacheline != again.cacheline ||
            part.uncached != again.uncached || part.cached != again.cached) {
            if (!r.error) r.error = HoujiSmemChanged;
            return false;
        }
        return true;
    }

    bool header(HoujiSmemReader &r, uint32_t at, uint32_t &id, uint32_t &bytes, uint32_t &pads) const {
        const uint32_t base = part.offset + at;
        uint32_t tag;
        if (!houji_smem_read(&r, base, &tag) || (tag & 0xffff) != 0xa5a5 ||
            !houji_smem_read(&r, base + 4, &bytes) || !houji_smem_read(&r, base + 8, &pads) ||
            (pads & 0xffff) >= bytes) return false;
        id = tag >> 16;
        return true;
    }

    bool exclusive(HoujiSmemReader &r) const {
        constexpr uint32_t toc = SmemSize - 4096;
        uint32_t count, matches = 0;
        if (!houji_smem_read(&r, toc + 8, &count) || count > (4096 - 32) / 48) return false;
        for (uint32_t i = 0; i < count; ++i) {
            const uint32_t e = toc + 32 + i * 48;
            uint32_t at, size, hosts;
            if (!houji_smem_read(&r, e, &at) || !houji_smem_read(&r, e + 4, &size) ||
                !houji_smem_read(&r, e + 12, &hosts)) return false;
            if (hosts == 2 || hosts == (2u << 16)) {
                if (++matches != 1 || hosts != part.hosts || at != part.offset || size != part.size) return false;
            } else if (size && at < part.offset + part.size && uint64_t(at) + size > part.offset) {
                return false;
            }
        }
        return matches == 1;
    }
};
} // namespace nx769j_power
