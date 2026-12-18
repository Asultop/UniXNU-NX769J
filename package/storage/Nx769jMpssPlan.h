// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../baseband/Nx769jMpss.h"

namespace nx_mpss {
struct Segment { uint32_t offset, size; };
struct ImagePlan {
    uint32_t id, base, reserved, span, count, metadataBytes;
    Segment loads[45];
};

// Keep the plan and the successful nx769j_mpss_stage workspace in separate
// owner allocations. The stage authenticates the pinned digests. This parser
// validates placement and framing only. PAS must still verify each signature.
struct Plan {
    ImagePlan dtb, modem;

    bool prepare(const nx769j_mpss_workspace &w, size_t capacity) {
        const uintptr_t a = reinterpret_cast<uintptr_t>(this);
        const uintptr_t b = reinterpret_cast<uintptr_t>(&w);
        if (a < b ? b - a < sizeof(*this) : a - b < sizeof(w)) return false;
        __builtin_memset(this, 0, sizeof(*this));
        const auto &c = nx769j_baseband_sm8650;
        if (capacity != NX769J_MPSS_STAGE_BYTES || !nx769j_baseband_contract_valid(&c) ||
            (w.family != 1 && w.family != 2) || w.image != NxMpssCount || w.program != 47 ||
            w.loads != 49 || !w.runs || w.runs > 10000 || w.mdt_bytes[NxMpssIpa] != 4204 ||
            w.mdt_bytes[NxMpssDtb] != 4620 || w.mdt_bytes[NxMpssModem] != 8140 ||
            w.copied != (w.family == 1 ? 151953861u : 152241614u) ||
            w.bss != (w.family == 1 ? 83165775u : 83185222u)) return false;

        // IPA is included in the stage totals but has a separate owner.
        uint64_t copied = 19584, memory = 34152;
        if (parse(dtb, w, true, copied, memory) && parse(modem, w, false, copied, memory) &&
            copied == w.copied && memory == copied + w.bss &&
            uint64_t(modem.base) + modem.reserved == dtb.base &&
            uint64_t(dtb.base) + dtb.reserved - modem.base <= capacity) return true;
        __builtin_memset(this, 0, sizeof(*this));
        return false;
    }

private:
    static uint32_t le(const uint8_t *p) {
        return p[0] | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
    }

    static bool filled(const uint8_t *p, uint32_t n, uint8_t value) {
        for (uint32_t i = 0; i < n; ++i) if (p[i] != value) return false;
        return true;
    }

    // MBN v7 common header, OEM metadata, SHA-384 table, DER signature,
    // three DER certificates, erased padding and the image-specific trailer.
    static bool metadata(const uint8_t *p, uint32_t bytes, uint32_t entries, bool tree) {
        if (bytes != 288 + entries * 48 + 104 + 3360 + 576 || le(p) || le(p + 4) != 7 ||
            le(p + 8) != 24 || le(p + 12) || le(p + 16) != 224 || le(p + 20) != entries * 48 ||
            le(p + 24) || le(p + 28) || le(p + 32) != 104 || le(p + 36) != 3360 ||
            le(p + 48) != (tree ? 81u : 2u) || le(p + 284) != 0x155656 ||
            filled(p + 288, 48, 0) || !filled(p + 288 + (entries - 1) * 48, 48, 0)) return false;
        const auto *sig = p + 288 + entries * 48;
        if (sig[0] != 0x30 || sig[1] < 100 || sig[1] > 102 ||
            !filled(sig + 2 + sig[1], 102 - sig[1], 0)) return false;
        unsigned pos = 2;
        for (unsigned i = 0; i < 2; ++i) {
            if (sig[pos] != 2 || (sig[pos + 1] != 48 && sig[pos + 1] != 49)) return false;
            pos += 2 + sig[pos + 1];
        }
        if (pos != 2u + sig[1]) return false;
        const auto *cert = sig + 104;
        uint32_t left = 3360;
        for (unsigned i = 0; i < 3; ++i) {
            if (left < 4 || cert[0] != 0x30 || cert[1] != 0x82) return false;
            uint32_t n = 4 + uint32_t(cert[2]) * 256 + cert[3];
            if (n < 256 || n > left) return false;
            cert += n;
            left -= n;
        }
        if (!filled(cert, left, 0xff)) return false;
        const auto *extra = cert + left;
        return tree ? filled(extra, 576, 0xff) :
            le(extra) == 0x51424543 && le(extra + 4) == 1 && le(extra + 8) == 576 &&
            le(extra + 12) == 508 && le(extra + 16) == 44;
    }

    static bool parse(ImagePlan &out, const nx769j_mpss_workspace &w, bool tree,
                      uint64_t &copied, uint64_t &memory) {
        const auto &c = nx769j_baseband_sm8650;
        const auto &region = tree ? c.modem_dtb : c.mpss;
        const auto index = tree ? NxMpssDtb : NxMpssModem;
        const auto *m = w.mdt[index];
        out.id = tree ? c.modem_dtb_pas_id : c.modem_pas_id;
        out.base = uint32_t(region.base);
        out.reserved = uint32_t(region.size);
        out.metadataBytes = w.mdt_bytes[index];
        out.count = tree ? 1 : 45;
        const uint32_t entries = out.count + 2;
        const uint32_t prefix = 52 + entries * 32;
        const uint32_t tail = out.metadataBytes - prefix;
        if (le(m) != 0x464c457f || le(m + 4) != 0x10101 || le(m + 8) || le(m + 12) ||
            le(m + 16) != (tree ? 0x10002u : 0xa40002u) || le(m + 20) != 1 ||
            le(m + 24) != out.base || le(m + 28) != 52 || le(m + 32) ||
            le(m + 36) != (tree ? 5u : 0x73u) || le(m + 40) != 0x200034 ||
            le(m + 44) != entries || le(m + 48)) return false;
        const auto *first = m + 52;
        const auto *last = m + prefix - 32;
        if (!filled(first, 16, 0) || le(first + 16) != prefix || le(first + 20) ||
            le(first + 24) != 0x07000000 || le(first + 28) || le(last) ||
            !filled(last + 8, 8, 0) || le(last + 16) != tail || le(last + 20) != tail ||
            le(last + 24) != 0x02000000 || le(last + 28) != 4096 ||
            !metadata(m + prefix, tail, entries, tree)) return false;

        // The two pinned Hexagon tables have the same per-segment ELF permissions.
        static constexpr char permissions[] = "756565655657474545566666664666664475655466644";
        static_assert(sizeof(permissions) == 46, "MPSS permission count");
        uint64_t end = out.base, file = tree ? prefix : 0x3000;
        for (uint32_t i = 0; i < out.count; ++i) {
            const auto *p = first + (i + 1) * 32;
            const uint32_t va = le(p + 8), pa = le(p + 12), bytes = le(p + 16), size = le(p + 20);
            const uint32_t flags = tree ? 0x09000007 : 0x08000000u + (permissions[i] - '0');
            if (le(p) != 1 || le(p + 4) != file || !size || bytes > size ||
                le(p + 24) != flags || le(p + 28) != (tree ? 1u : 4096u) ||
                (tree && (va != out.base || size != 15652 || bytes != size)) ||
                (!tree && ((va | pa) & 4095)) || !va || uint64_t(va) + size > (1ull << 32) ||
                (!i && pa != out.base) || pa < end || uint64_t(pa) + size > region.base + region.size ||
                filled(m + prefix + 288 + (i + 1) * 48, 48, 0) != (bytes == 0)) return false;
            // Physical addresses are ordered. Virtual addresses need a separate alias check.
            for (uint32_t j = 0; j < i; ++j) {
                uint32_t old = le(first + (j + 1) * 32 + 8);
                if (va < uint64_t(old) + out.loads[j].size && old < uint64_t(va) + size) return false;
            }
            out.loads[i] = {pa - out.base, size};
            copied += bytes;
            memory += size;
            end = uint64_t(pa) + size;
            file = (file + bytes + 4095) & ~4095ull;
        }
        out.span = uint32_t((end - out.base + 4095) & ~4095ull);
        return out.span == (tree ? 0x4000u : 0xe200000u) && out.span <= out.reserved &&
            le(last + 4) == file + (tree ? 0u : 4096u);
    }
};
} // namespace nx_mpss
