// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resident firmware member. Metadata pages precede bounded, independent
// LZ4 blocks. A program never shares a block with another program.
#pragma once
#include "Nx769jAdspStage.h"

namespace nx_modem {
struct AdspPayload {
    static constexpr unsigned Dtb = 4096, Dsp = 8192, Data = 20480;
    static constexpr unsigned Block = 65536, Limit = 22u << 20;
    static constexpr unsigned Family = 2, Files = 24287528, Zero = 43396913;
    enum Error { Ok, Storage, Header, Padding, Metadata, Geometry, Truncated,
                 Length, Placement, Decode, Digest, Extra, Totals };
    unsigned loads, pieces, position, program;
    NxAdspPlan plan;

    static bool allZero(const uint8_t *p, unsigned n) {
        for (unsigned i = 0; i < n; ++i) if (p[i]) return false;
        return true;
    }

    template<class Codec>
    Error load(const uint8_t *src, size_t n, AdspStage &stage, Codec &codec, uint8_t *scratch,
               size_t available) {
        loads = pieces = position = program = 0;
        if (!stage.begin() || !scratch || available < Block + 1) return Storage;
        if (!src || n <= Data || n > Limit || memcmp(src, "NXADSP01", 8) ||
            nx_adsp_le32(src + 8) != Family || nx_adsp_le32(src + 12) != n) return Header;
        if (!allZero(src + 16, Dtb - 16) || !allZero(src + Dtb + 4044, Dsp - Dtb - 4044) ||
            !allZero(src + Dsp + 8364, Data - Dsp - 8364)) return Padding;
        // Both MDTs must match the observed family before staging either.
        if (!codec.metadata(src + Dtb, 4044, true) || !codec.metadata(src + Dsp, 8364, false))
            return Metadata;
        position = Data;
        for (unsigned image = 0; image < 2; ++image) {
            bool dtb = !image;
            const uint8_t *mdt = src + (dtb ? Dtb : Dsp);
            unsigned prefix = dtb ? NxAdspDtbHeaderBytes : NxAdspHeaderBytes;
            const uint8_t *tail = mdt + prefix;
            if (nx_adsp_parse(dtb ? "adsp_dtb" : "adsp", mdt, prefix, &plan) ||
                !nx_adsp_matches_family(&plan, Family) || nx_adsp_le32(tail+4) != 7 ||
                nx_adsp_le32(tail+20) != 48 * plan.count) return Geometry;
            const uint8_t *table = tail + 0x120;
            if (!codec.digest(mdt, prefix, table) ||
                !allZero(table + 48 * (plan.count - 1), 48)) return Digest;
            for (program = 1; program + 1 < plan.count; ++program) {
                const auto &item = plan.items[program];
                auto *dst = stage.segment(dtb, item);
                if (!dst) return Placement;
                const auto *hash = table + program * 48;
                if (!item.file_size) {
                    if (!allZero(hash, 48)) return Digest;
                    continue;
                }
                for (unsigned at = 0; at < item.file_size;) {
                    if (n - position < 4) return Truncated;
                    unsigned stored = nx_adsp_le32(src + position);
                    position += 4;
                    unsigned plain = item.file_size - at;
                    if (plain > Block) plain = Block;
                    if (!stored || stored > plain || stored > n - position) return Length;
                    if (stored == plain) memcpy(dst + at, src + position, plain);
                    else {
                        if (codec.decode(scratch, plain + 1, src + position, stored) != plain)
                            return Decode;
                        memcpy(dst + at, scratch, plain);
                    }
                    position += stored;
                    at += plain;
                    ++pieces;
                }
                if (!codec.digest(dst, item.file_size, hash)) return Digest;
                ++loads;
            }
        }
        if (position != n) return Extra;
        if (loads != 54 || !stage.finish(Files, Zero)) return Totals;
        return Ok;
    }
};
} // namespace nx_modem
