// SPDX-License-Identifier: BSD-2-Clause-Patent
// Stream hashes from the read-only firmware volume. Never map DSP memory.
#pragma once
#include "Nx769jModemReader.h"
#include "Nx769jAdspStage.h"

namespace nx_modem {
// Both pinned MDT tails have the same v7 layout. Each program has a slot,
// including the pure BSS programs and the terminal hash program.
struct SplitAudit {
    enum Status : unsigned { Ok, NotReady, Table, Directory, Chain, Metadata, Digest, Totals, Placement };
    static constexpr unsigned DigestBytes = 48, TableOffset = 0x120;
    unsigned image, program, files, bytes, hashed;
    FatFile pieces[NxAdspPrograms];

    template<class Sha384>
    Status checkImage(Reader &reader, uint8_t *buffer, Sha384 &sha, AdspStage *stage) {
        const bool dtb = image == 2;
        const uint8_t *metadata = dtb ? reader.dtbFile : reader.file;
        const uint32_t prefix = dtb ? NxAdspDtbHeaderBytes : NxAdspHeaderBytes;
        const uint32_t tail = dtb ? NxAdspDtbHashBytes : NxAdspHashBytes;
        const uint8_t *hashes = metadata + prefix;
        const auto &plan = reader.plan;
        program = 0;
        if (!reader.geometry(dtb, reader.matched, prefix + tail) ||
            nx_adsp_le32(hashes + 4) != 7 || nx_adsp_le32(hashes + 20) != plan.count * DigestBytes ||
            TableOffset + plan.count * DigestBytes > tail) return Table;
        static const uint8_t empty[DigestBytes] = {};
        // Match filenames by program number. Do not renumber across BSS.
        char dspName[] = "image/adsp.b00", dtbName[] = "image/adsp_dtb.b00";
        char *name = dtb ? dtbName : dspName;
        const unsigned digits = dtb ? sizeof(dtbName) - 3 : sizeof(dspName) - 3;
        for (program = 0; program < plan.count; ++program) {
            name[digits] = char('0' + program / 10);
            name[digits + 1] = char('0' + program % 10);
            const auto &item = plan.items[program];
            FatFile &file = pieces[program];
            file = {};
            int rc = fat_open(&reader.fat, name, &file);
            if (!item.file_size) {
                if (rc != FatNotFound) return Directory;
            } else if (rc || file.directory || file.size != item.file_size) return Directory;
            if ((!item.file_size || program == plan.count - 1) &&
                memcmp(hashes + TableOffset + program * DigestBytes, empty, DigestBytes)) return Table;
        }
        for (program = 0; program < plan.count; ++program) {
            const auto &item = plan.items[program];
            const bool terminal = program == plan.count - 1;
            uint8_t *dst = nullptr;
            if (stage && program && !terminal) {
                dst = stage->segment(dtb, item);
                if (!dst) return Placement;
            }
            if (!item.file_size) continue;
            FatFile cursor = pieces[program];
            if (!terminal) sha.start();
            while (cursor.size) {
                size_t used = 0;
                const uint32_t remaining = cursor.size;
                if (fat_read_run(&reader.fat, &cursor, buffer, RunBytes, &used) || !used ||
                    used > remaining || remaining - used != cursor.size) return Chain;
                if (!program || terminal) {
                    const uint8_t *reference = terminal ? hashes : metadata;
                    if (used != item.file_size || memcmp(buffer, reference, used)) return Metadata;
                }
                if (dst) {
                    memcpy(dst, buffer, used);
                    sha.update(dst, used);
                    dst += used;
                } else if (!terminal) sha.update(buffer, used);
            }
            if (!terminal) {
                uint8_t digest[DigestBytes];
                if (!sha.finish(digest) || memcmp(digest, hashes + TableOffset + program * DigestBytes,
                                                  DigestBytes)) return Digest;
                ++hashed;
            }
            ++files;
            bytes += item.file_size;
        }
        return Ok;
    }

    // A single pass per metadata acquisition. Retire the grant on every exit.
    template<class Sha384>
    Status run(Reader &reader, uint8_t *buffer, size_t capacity, Sha384 &sha, AdspStage *stage = nullptr) {
        image = program = files = bytes = hashed = 0;
        if (stage && !stage->begin()) return Placement;
        if (!buffer || capacity < RunBytes || reader.streaming || reader.step != 6 ||
            (reader.matched != 1 && reader.matched != 2) || reader.reads > 256 || reader.calls > 2048)
            return NotReady;
        reader.streaming = true;
        reader.cached = 0;
        Status rc = Ok;
        // FULL_ADSP names FULL_ADSP_DTB as its preimage in uefipil.cfg.
        for (image = 2; image; --image) {
            rc = checkImage(reader, buffer, sha, stage);
            if (rc != Ok) break;
        }
        reader.streaming = false;
        reader.step = 7;
        reader.cached = 0;
        if (rc != Ok) return rc;
        image = program = 0;
        if (files != 58 || hashed != 56 || bytes != reader.loaded + reader.config +
            sizeof(reader.file) + sizeof(reader.dtbFile)) return Totals;
        if (stage && !stage->finish(reader.loaded + reader.config, reader.zero)) return Placement;
        return Ok;
    }
};
} // namespace nx_modem
