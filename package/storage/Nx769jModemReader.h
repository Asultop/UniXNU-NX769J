// SPDX-License-Identifier: BSD-2-Clause-Patent
// FAT and GPT readers from houji-lonzzi 99beb10. Keep the metadata-only
// grant separate from the optional, bounded split image pass.
#pragma once
#include "Nx769jModemPolicy.h"
#include "../battery/adsp/FatVolume.h"
#include "../battery/adsp/Nx769jAdspPlan.h"

namespace nx_modem {
struct Reader {
    using Transfer = bool (*)(Request, void *);
    Transfer transfer;
    FatVolume fat;
    uint8_t header[4096], entries[EntryBytes], page[4096];
    uint8_t file[NxAdspHeaderBytes + NxAdspHashBytes], dtbFile[NxAdspDtbHeaderBytes + NxAdspDtbHashBytes];
    bool streaming;
    uint32_t cached, reads, calls;
    unsigned step, matched;
    // Reuse a single program table in the fixed reader, off the kernel stack.
    NxAdspPlan plan;
    unsigned planStatus, segments, loaded, zero, config;

    bool geometry(bool dtb, unsigned family, unsigned bytes) {
        const unsigned prefix = dtb ? NxAdspDtbHeaderBytes : NxAdspHeaderBytes;
        const unsigned tail = dtb ? NxAdspDtbHashBytes : NxAdspHashBytes;
        if (bytes != prefix + tail) { planStatus = NxAdspBadMetadata; return false; }
        planStatus = nx_adsp_parse(dtb ? "adsp_dtb" : "adsp", dtb ? dtbFile : file, prefix, &plan);
        if (planStatus) return false;
        if (!nx_adsp_matches_family(&plan, family)) { planStatus = NxAdspBadFamily; return false; }
        if (dtb) {
            config = unsigned(plan.loaded_bytes);
        } else {
            segments = plan.load_segments;
            loaded = unsigned(plan.loaded_bytes);
            zero = unsigned(plan.zero_bytes);
        }
        return true;
    }

    static int read(void *ctx, uint64_t offset, void *dst, size_t length) {
        auto &self = *static_cast<Reader *>(ctx);
        const uint32_t maxReads = self.streaming ? 7168 : 256;
        if (++self.calls > (self.streaming ? 8192u : 2048u) || offset > Bytes || length > Bytes - offset ||
            (length && !dst)) return 1;
        auto out = static_cast<uint8_t *>(dst);
        while (length) {
            const uint32_t sector = First + uint32_t(offset / 4096), start = offset % 4096;
            if (self.streaming && !start && length >= 4096) {
                const uint32_t blocks = length >= RunBytes ? RunBlocks : uint32_t(length / 4096);
                if (self.reads > maxReads - blocks) return 1;
                self.reads += blocks;
                if (!self.transfer({3, sector, blocks}, out)) return 1;
                offset += blocks * 4096;
                out += blocks * 4096;
                length -= blocks * 4096;
                continue;
            }
            if (self.cached != sector) {
                self.cached = 0;
                if (self.reads >= maxReads || !self.transfer({2, sector, 1}, self.page)) return 1;
                ++self.reads;
                self.cached = sector;
            }
            const size_t take = length < 4096 - start ? length : 4096 - start;
            memcpy(out, self.page + start, take);
            offset += take;
            out += take;
            length -= take;
        }
        return 0;
    }

    template<class Hash>
    bool inspect(Transfer io, Hash hash) {
        transfer = io;
        streaming = false;
        cached = reads = calls = matched = 0;
        planStatus = NxAdspBadMetadata;
        segments = loaded = zero = config = 0;
        step = 1;
        if (!io({1, 0, 0}, nullptr)) return false;
        step = 2;
        if (!io({1, 1, 1}, header) || houji_fw_gpt_bytes(header, sizeof(header)) != EntryBytes ||
            !io({1, 2, 3}, entries) || !partition(header, entries)) return false;
        step = 3;
        if (fat_mount(&fat, Bytes, read, this) || fat.fat32 || fat.sector_bytes != 4096 ||
            fat.cluster_bytes != 16384) return false;
        static const struct {
            const char *path;
            unsigned size;
            const char *stock, *hyper;
        } files[] = {
            {"image/battmgr.jsn", 516,
             "be8c6fba330908e4683fb6282761cb08485a302d6a66e09721e102e342f27236", nullptr},
            {"image/adsp.mdt", 8364,
             "59f7e1c4ebeff7fc0a7befeef986b2ac824d521e65587ae9eb465cd1c0b9eb25",
             "f6100269d899d42e1868d426328003de878c0d8704747fe3d6f446dd1eb2f944"},
            {"image/adsp_dtb.mdt", 4044,
             "104b206b037b4eb27066cb2b8f76fdf79f290777e42cdd8603e92da69ede5fbf",
             "29146fc0eacba1b5985461a2e9deb55a89e17cbfbee7d757719fca4e9bbfdd99"},
        };
        unsigned family = 3;
        for (const auto &f : files) {
            ++step;
            FatFile item = {};
            uint8_t digest[32];
            uint8_t *buffer = step == 6 ? dtbFile : file;
            if (fat_open(&fat, f.path, &item) || item.directory || item.size != f.size ||
                item.size > (step == 6 ? sizeof(dtbFile) : sizeof(file)) ||
                fat_read(&fat, &item, 0, buffer, item.size) || !hash(buffer, item.size, digest)) return false;
            family &= (same(digest, f.stock) ? 1u : 0u) | (same(digest, f.hyper ? f.hyper : f.stock) ? 2u : 0u);
            if (!family) return false;
            if (step >= 5 && !geometry(step == 6, family, f.size)) return false;
        }
        matched = family;
        return family == 1 || family == 2;
    }

    static bool same(const uint8_t *digest, const char *hex) {
        const char digits[] = "0123456789abcdef";
        for (unsigned i = 0; i < 32; ++i)
            if (digits[digest[i] >> 4] != hex[2 * i] || digits[digest[i] & 15] != hex[2 * i + 1]) return false;
        return true;
    }
};
} // namespace nx_modem
