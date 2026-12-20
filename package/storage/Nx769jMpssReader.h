// SPDX-License-Identifier: BSD-2-Clause-Patent
// One-shot read access to the NX769J LUN 4 modem_a FAT. Keep this budget
// and its GPT checks independent of the much smaller ADSP reader.
#pragma once
#include <string.h>
#include "Nx769jModemPolicy.h"
#include "../baseband/Nx769jMpss.h"

namespace nx_mpss {
constexpr uint32_t Block = 4096, Last = 917503, Backup = 917499;
constexpr uint32_t MaxBlocks = 40960, MaxCommands = 8192, MaxCalls = 65536;

struct Reader {
    // Only this class chooses the LUN, start sector and transfer size.
    using Read = bool (*)(void *, uint32_t, uint32_t, uint32_t, void *);
    using Hash = bool (*)(const void *, size_t, uint8_t *);
    enum class Phase { Cold, Primary, BackupTable, Volume, Mounted, Streaming, Closed };
    Phase phase;
    uint32_t blocks, commands, calls;

    bool mount(void *context, Read read) {
        if (phase != Phase::Cold || !read) return false;
        context_ = context;
        read_ = read;
        phase = Phase::Primary;
        if (!transfer(1, 1, header_) ||
            houji_fw_gpt_bytes(header_, Block) != nx_modem::EntryBytes ||
            !transfer(2, 3, entries_) || !nx_modem::partition(header_, entries_)) return false;
        phase = Phase::BackupTable;
        // Only the header locations and CRC differ. Compare the disk GUID,
        // usable bounds, entry geometry and table CRC, then the actual table.
        if (!transfer(Last, 1, page_) || memcmp(header_, page_, 16) ||
            houji_fw_le32(page_ + 16) != houji_fw_crc32(page_, 92, 1) ||
            houji_fw_le32(page_ + 20) != 0 || houji_fw_le64(page_ + 24) != Last ||
            houji_fw_le64(page_ + 32) != 1 || houji_fw_le64(page_ + 72) != Backup ||
            memcmp(header_ + 40, page_ + 40, 32) || memcmp(header_ + 80, page_ + 80, 12)) return false;
        for (unsigned i = 0; i < nx_modem::EntryBytes / Block; ++i) {
            if (!transfer(Backup + i, 1, page_) || memcmp(page_, entries_ + Block * i, Block)) return false;
        }
        phase = Phase::Volume;
        cached_ = 0;
        if (fat_mount(&fat_, nx_modem::Bytes, readBytes, this) ||
            fat_.fat32 || fat_.sector_bytes != Block || fat_.cluster_bytes != 4 * Block) return false;
        phase = Phase::Mounted;
        return true;
    }

    nx769j_mpss_result inventory(nx769j_mpss_workspace *work, Hash hash) {
        if (phase != Phase::Mounted || !hash || !work) return NxMpssInput;
        phase = Phase::Streaming;
        const nx769j_mpss_source source{&fat_, fat_open, fat_read_run, hash};
        const auto result = nx769j_mpss_inventory(&source, work);
        phase = Phase::Closed;
        read_ = nullptr;
        return result;
    }

    nx769j_mpss_result stage(nx769j_mpss_workspace *work, uint8_t *memory, size_t bytes, Hash hash) {
        if (phase != Phase::Mounted || !hash || !work || !memory || bytes != NX769J_MPSS_STAGE_BYTES)
            return NxMpssInput;
        phase = Phase::Streaming;
        const nx769j_mpss_source source{&fat_, fat_open, fat_read_run, hash};
        const auto result = nx769j_mpss_stage(&source, work, memory, bytes);
        phase = Phase::Closed;
        read_ = nullptr;
        return result;
    }

private:
    Read read_;
    void *context_;
    uint32_t cached_;
    FatVolume fat_;
    uint8_t header_[Block], entries_[nx_modem::EntryBytes], page_[Block];

    bool transfer(uint32_t lba, unsigned count, void *dst) {
        if (!read_ || !dst || !count || count > nx_modem::RunBlocks ||
            commands >= MaxCommands || blocks > MaxBlocks - count) return false;
        switch (phase) {
        case Phase::Primary:
            if (!((lba == 1 && count == 1) || (lba == 2 && count == 3))) return false;
            break;
        case Phase::BackupTable:
            if (count != 1 || !(lba == Last || (lba >= Backup && lba < Backup + 3))) return false;
            break;
        case Phase::Volume:
            if (lba != nx_modem::First || count != 1) return false;
            break;
        case Phase::Streaming:
            if (lba < nx_modem::First || lba - nx_modem::First >= nx_modem::Blocks ||
                count > nx_modem::Blocks - (lba - nx_modem::First)) return false;
            break;
        default: return false;
        }
        blocks += count;
        ++commands;
        return read_(context_, 4, lba, count, dst);
    }

    static int readBytes(void *ctx, uint64_t offset, void *to, size_t length) {
        auto &s = *static_cast<Reader *>(ctx);
        if (!to || !length || offset >= nx_modem::Bytes || length > nx_modem::Bytes - offset ||
            length > nx_modem::RunBytes || s.calls >= MaxCalls) return 1;
        ++s.calls;
        auto *out = static_cast<uint8_t *>(to);
        while (length) {
            const uint32_t lba = nx_modem::First + uint32_t(offset / Block);
            const unsigned at = offset % Block;
            size_t n;
            if (!at && length >= Block) {
                const unsigned count = unsigned(length / Block);
                if (!s.transfer(lba, count, out)) return 1;
                n = size_t(count) * Block;
            } else {
                if (s.cached_ != lba) {
                    s.cached_ = 0;
                    if (!s.transfer(lba, 1, s.page_)) return 1;
                    s.cached_ = lba;
                }
                n = length < Block - at ? length : Block - at;
                memcpy(out, s.page_ + at, n);
            }
            offset += n;
            out += n;
            length -= n;
        }
        return 0;
    }
};
} // namespace nx_mpss
