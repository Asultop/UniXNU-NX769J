// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiPlatformPort.h"
#include "../drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650AppsSmmu.h"

namespace nx_wifi::platform {
// The entire IOVA pool belongs to this SID. Use the lower half for packets
// and the last 4 KiB for a private sink or GITS_TRANSLATER. IPA stays empty.
constexpr uint32_t pool = transport::dma_base, arenaBytes = 128u << 20;
constexpr uint32_t msiPage = pool + transport::dma_bytes - 4096;
constexpr uint32_t leaves = arenaBytes >> 21, tableBytes = (3 + leaves) * 4096;
static_assert(pool == 0xa0000000 && msiPage == 0xaffff000 && transport::msi_bytes == 4096);

template<class Physical>
bool build(uint64_t *words, Physical physical, uint64_t &root, const Msi &msi) {
    // The XNU pages need not be physically contiguous. Derive every 4 KiB
    // subpage from the wired descriptors. Reject addresses beyond 36 bits.
    if (!words || !msi.valid(msi.sink != 0)) return false;
    auto page = [&](uint64_t pa) {
        return pa && pa != msi.page() && !(pa & 4095) && pa < (1ull << 36);
    };
    __builtin_memset(words, 0, tableBytes);
    root = physical(true, 0);
    if (!page(root)) return false;
    for (unsigned i = 1; i < tableBytes / 4096; ++i) {
        const uint64_t pa = physical(true, i * 4096);
        if (!page(pa)) return false;
        if (i == 1) words[pool >> 30] = pa | 3;
        else {
            const unsigned va = i == 2 + leaves ? msiPage : pool + ((i - 2) << 21);
            words[512 + ((va >> 21) & 511)] = pa | 3;
        }
    }
    // Non-global, XN, AF, inner shareable, RW. AttrIdx 0 is normal NC.
    // AttrIdx 1 is Device-nGnRnE for GITS_TRANSLATER only. The wired
    // polling sink has the same normal NC attributes as the arena.
    constexpr uint64_t attrs = (3ull << 53) | 0xf43;
    for (unsigned off = 0; off < arenaBytes; off += 4096) {
        const uint64_t pa = physical(false, off);
        if (!page(pa)) return false;
        words[1024 + off / 4096] = pa | attrs;
    }
    words[tableBytes / 8 - 1] = msi.page() | attrs | (msi.sink ? 0 : 4);
    return true;
}

// Called only under the shared apps SMMU lock, with the endpoint reset.
// Refuse a live stream or stale bank. Failed rollback pins all memory.
struct Translation {
    sm8650_apps_smmu_domain domain;
    uint32_t cb;
    bool touched, attempted;
    static constexpr uint32_t faults = 0xc00001fe, active = 0x61;
    static constexpr unsigned offsets[] = {0x10, 0x30, 0x20, 0x24, 0x28, 0x2c, 0x38, 0x3c};
    uint32_t saved[8], installed[8], oldControl;

    static bool set(const sm8650_apps_smmu_io &io, uint32_t at, uint32_t value) {
        io.write(io.context, at, value);
        return io.read(io.context, at) == value;
    }

    bool flush(const sm8650_apps_smmu_io &io, void (*delay)(unsigned)) {
        io.write(io.context, cb + 0x610, domain.asid);
        io.write(io.context, cb + 0x7f0, 0);
        for (unsigned i = 0; i < 1000; ++i) {
            if (!(io.read(io.context, cb + 0x7f4) & 1)) return true;
            delay(1);
        }
        return false;
    }

    bool attach(const sm8650_apps_smmu_io &io, uint64_t root, void (*delay)(unsigned)) {
        constexpr uint16_t sid = transport::sid;
        if (touched || !root || (root & 4095) || root >= (1ull << 36) ||
            (io.read(io.context, 0) & 9) || sm8650_apps_smmu_pick(&io, &sid, 1, &domain)) return false;
        const uint32_t ps = (domain.id2 >> 4) & 15;
        if (ps < 1 || ps > 5 || !(domain.id2 & 15) || (domain.id2 & 15) > 5) return false;
        cb = (domain.pages + domain.bank) * 4096;
        oldControl = io.read(io.context, cb);
        if ((oldControl & 1) || (io.read(io.context, cb + 0x58) & faults)) return false;
        const uint32_t next[] = {ps | (7u << 15), 32u | (1u << 23),
                                 uint32_t(root), uint32_t(root >> 32) | (domain.asid << 16),
                                 0, 0, 0x44, 0};
        for (unsigned i = 0; i < 8; ++i) {
            saved[i] = io.read(io.context, cb + offsets[i]);
            if (saved[i] == UINT32_MAX) return false;
            installed[i] = next[i];
        }
        touched = true;
        if (!set(io, 0x1800 + 4 * domain.bank, 1) ||
            !set(io, 0x1000 + 4 * domain.bank, 0x1f300)) return false;
        for (unsigned i = 0; i < 8; ++i)
            if (!set(io, cb + offsets[i], installed[i])) return false;
        if (!flush(io, delay) || !set(io, cb, active) ||
            (io.read(io.context, cb + 0x58) & faults)) return false;
        attempted = true;
        return !sm8650_apps_smmu_route(&io, &domain) && healthy(io);
    }

    bool healthy(const sm8650_apps_smmu_io &io) const {
        const unsigned slot = domain.slots[0];
        return domain.routed && io.read(io.context, 0x800 + slot * 4) == (high | transport::sid) &&
               io.read(io.context, 0xc00 + slot * 4) == domain.bank &&
               io.read(io.context, cb) == active && !(io.read(io.context, cb + 0x58) & faults);
    }

    bool detach(const sm8650_apps_smmu_io &io, void (*delay)(unsigned)) {
        if (!touched) return true;
        if (domain.routed) {
            if (!healthy(io)) return false;
            for (unsigned i = 0; i < 8; ++i)
                if (io.read(io.context, cb + offsets[i]) != installed[i]) return false;
            sm8650_apps_smmu_unroute(&io, &domain);
        }
        const unsigned slot = domain.slots[0];
        if (attempted && (io.read(io.context, 0x800 + slot * 4) ||
                          io.read(io.context, 0xc00 + slot * 4) != (2u << 16))) return false;
        if (!set(io, cb, oldControl) || !flush(io, delay)) return false;
        for (unsigned i = 0; i < 8; ++i)
            if (!set(io, cb + offsets[i], saved[i])) return false;
        if (!set(io, 0x1000 + 4 * domain.bank, 0) ||
            !set(io, 0x1800 + 4 * domain.bank, 0)) return false;
        touched = false;
        return true;
    }
};
} // namespace nx_wifi::platform
