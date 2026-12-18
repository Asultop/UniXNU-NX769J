// SPDX-License-Identifier: BSD-2-Clause-Patent
// One WCN7850 endpoint, serialized by the wireless worker. The owner supplies
// live mappings, firmware buffers and width-preserving PCI config operations.
#pragma once
#include "nw_abi.h"

namespace nx_wifi::transport {
struct Nx769jWifiRail { char key[9]; unsigned microvolts; };
struct Nx769jWifiPhyWord { unsigned offset, value, delay; };
#include "Nx769jWifiProfile.inc"

struct Blob { const uint8_t *data; size_t bytes; };
struct Resources {
    int (*read)(int, int, uint32_t *);
    int (*write)(int, int, uint32_t);
    void *bar;
    uint32_t barAddress, barBytes;
    void *arena;
    uint32_t arenaIova, arenaBytes;
    uint32_t requester, stream, itsDevice;
    uint32_t doorbellIova, firstEvent;
    int irqBase;
    Blob amss, m3, board, regdb;
    bool polling = false; // MSI writes terminate in a private page instead of the ITS.
};

// nw_abi has no context parameter. Bind once per boot, before starting the
// worker. All pointers remain owned by the caller until the worker stops.
struct Binding {
    Resources resources;
    uint32_t express, msi, msiIdentity;
    bool wideMsi() const { return (msiIdentity & 0x00800000u) != 0; }
    bool vectorMasks() const { return (msiIdentity & 0x01000000u) != 0; }
    uint32_t dataOffset() const { return msi + (wideMsi() ? 12 : 8); }
    bool targetReady(bool beforeEnable) const {
        uint32_t lo, hi, data, mask, pending;
        auto read = resources.read;
        return !read(msi + 4, 4, &lo) && lo == resources.doorbellIova &&
               (!wideMsi() || (!read(msi + 8, 4, &hi) && !hi)) &&
               !read(dataOffset(), 2, &data) && data == resources.firstEvent &&
               (!vectorMasks() || (!read(dataOffset() + 4, 4, &mask) && !mask &&
                                    (!beforeEnable || (!read(dataOffset() + 8, 4, &pending) && !pending))));
    }
};
inline Binding active{};

inline bool contains(uint32_t base, uint32_t length, uint32_t address, uint32_t bytes) {
    return bytes && bytes <= length && address >= base && address - base <= length - bytes;
}

inline bool separate(const void *a, size_t an, const void *b, size_t bn) {
    if (uintptr_t(a) > UINTPTR_MAX - an || uintptr_t(b) > UINTPTR_MAX - bn) return false;
    return uintptr_t(a) + an <= uintptr_t(b) || uintptr_t(b) + bn <= uintptr_t(a);
}

inline bool valid(const Resources &r) {
    if (!r.read || !r.write || !r.bar || !r.arena ||
        r.requester != rid || r.stream != sid || r.itsDevice != its_device ||
        r.barBytes != 0x200000 || (r.barAddress & (r.barBytes - 1)) ||
        !contains(memory_base, memory_bytes, r.barAddress, r.barBytes) ||
        ((r.arenaIova | r.arenaBytes | uintptr_t(r.arena)) & 4095) ||
        !contains(dma_base, dma_bytes, r.arenaIova, r.arenaBytes) ||
        !separate(r.arena, r.arenaBytes, r.bar, r.barBytes) ||
        r.irqBase <= 0 || r.irqBase > INT32_MAX - 31 || (r.firstEvent & 31) || r.firstEvent > 0xffe0 ||
        // The last 64 KiB of the geometry are Kiwi's smmu_iova_ipa.
        // Require an exclusive page from the CNSS DMA pool for MSI.
        (r.polling && (r.firstEvent || r.irqBase != 1000 || (r.doorbellIova & (msi_bytes - 1)))) ||
        (r.doorbellIova & 3) || !contains(dma_base, dma_bytes, r.doorbellIova, 4))
        return false;
    // The link owner supplies the translated address. Never place its page
    // in the packet allocator, even if it falls within the DMA address pool.
    const uint32_t page = r.doorbellIova & ~(msi_bytes - 1);
    if (page < r.arenaIova + r.arenaBytes && page + msi_bytes > r.arenaIova) return false;
    const Blob firmware[] = {r.amss, r.m3, r.board, r.regdb};
    for (const Blob &f : firmware)
        if (!f.data || !f.bytes || f.bytes > 32u * 1024 * 1024 ||
            !separate(f.data, f.bytes, r.arena, r.arenaBytes) ||
            !separate(f.data, f.bytes, r.bar, r.barBytes)) return false;
    return true;
}

// 17cb:1107 exposes a 64-bit BAR and independently a 32-bit MSI address
// with mask bits (control 0x015b in Android). Accept only a disabled MSI
// capability with 32 vectors. Keep the previously supported 64-bit layout.
inline bool discover(Binding &b) {
    auto read = b.resources.read;
    uint32_t id, status, header, bar, upper, cap;
    if (read(0, 4, &id) || id != 0x110717cb ||
        read(4, 4, &status) || (status & 0x100006) != 0x100002 ||
        read(0xe, 1, &header) || (header & 0x7f) ||
        read(0x10, 4, &bar) || (bar & ~15u) != b.resources.barAddress ||
        (bar & 7) != 4 || read(0x14, 4, &upper) || upper || read(0x34, 1, &cap))
        return false;
    uint64_t visited = 0;
    while (cap) {
        if (cap < 0x40 || cap > 0xfc || (cap & 3)) return false;
        const uint64_t bit = uint64_t(1) << (cap / 4);
        if (visited & bit) return false;
        visited |= bit;
        uint32_t word;
        if (read(cap, 4, &word) || word == UINT32_MAX) return false;
        if ((word & 0xff) == 0x05) {
            if (b.msi || ((word >> 16) & 0xf) != 0xa) return false;
            b.msi = cap;
            b.msiIdentity = word & ~0x00710000u;
            if ((!b.wideMsi() && !b.vectorMasks()) ||
                b.dataOffset() + (b.vectorMasks() ? 12u : 4u) > 256) return false;
        } else if ((word & 0xff) == 0x10) {
            if (b.express || cap > 0xec) return false;
            b.express = cap;
        }
        cap = (word >> 8) & 0xff;
    }
    if (!b.msi || !b.express) return false;
    // Reject any other capability inside the registers accessed by the shim.
    const unsigned words = (b.dataOffset() - b.msi) / 4 + (b.vectorMasks() ? 3 : 1);
    const uint64_t msiTail = (uint64_t(1) << words) - 2;
    return !(visited & ((msiTail << (b.msi / 4)) |
                         (uint64_t(0x1e) << (b.express / 4))));
}

inline bool configOffset(uint32_t &off, int width) {
    if (!active.express || (width != 1 && width != 2 && width != 4)) return false;
    if (off & 0x80000000u) {
        off &= 0x7fffffffu;
        if (off > 0x14u - width) return false;
        off += active.express;
    }
    return !(off & (width - 1)) && off <= 4096u - width;
}

inline int configRead(int off, int width, uint32_t *out) {
    uint32_t at = off;
    if (!out || !configOffset(at, width)) return -1;
    return active.resources.read(at, width, out);
}

inline int configWrite(int off, int width, uint32_t value) {
    uint32_t at = off;
    if (!configOffset(at, width)) return -1;
    // Leave PCI command, BAR assignment and bus mastering to the link owner.
    const auto &r = active.resources;
    if (contains(active.msi, active.dataOffset() + 4 - active.msi, at, width)) {
        if (width != 4) return -1;
        uint32_t prior;
        if (r.read(active.msi, 4, &prior) || (prior & ~0x710000u) != active.msiIdentity ||
            (at != active.msi && (prior & 0x10000u))) return -1;
        switch (at - active.msi) {
            case 0: {
                if (((prior ^ value) & ~0x710000u) ||
                    ((value >> 20) & 7) > 5) return -1;
                // Check the actual endpoint readback. Never arm an old
                // target, an incomplete event block or a masked vector.
                if ((value & 0x10000u) && ((value & 0x700000u) != 0x500000u ||
                                          !active.targetReady(true))) return -1;
                break;
            }
            case 4: if (value != r.doorbellIova) return -1; break;
            case 8:
            case 12:
                if (at == active.dataOffset()) {
                    if (value != r.firstEvent) return -1;
                    // The component supplies a dword. Only the low half is data.
                    return r.write(at, 2, value);
                }
                if (value || !active.wideMsi() || at != active.msi + 8) return -1;
                break;
            default: return -1;
        }
    } else if (width != 2 || (at != active.express + 8 && at != active.express + 16)) {
        return -1;
    }
    return r.write(at, width, value);
}

inline int msiTarget(uint32_t *lo, uint32_t *hi, uint32_t *data) {
    if (!active.msi || !lo || !hi || !data) return -1;
    *lo = active.resources.doorbellIova;
    *hi = 0;
    *data = active.resources.firstEvent;
    return 0;
}

inline uint64_t dmaMap(void *p, size_t n, int) {
    const auto &r = active.resources;
    const uintptr_t offset = uintptr_t(p) - uintptr_t(r.arena);
    if (!n || n > r.arenaBytes || offset > r.arenaBytes - n) return 0;
    return r.arenaIova + offset;
}

inline int firmwareGet(const char *path, const uint8_t **data, size_t *bytes) {
    if (!data || !bytes) return -1;
    *data = nullptr;
    *bytes = 0;
    if (!path || !active.msi) return -1;
    const char *base = path;
    for (const char *p = path; *p; ++p) if (*p == '/') base = p + 1;
    const auto &r = active.resources;
    const struct { const char *name; Blob blob; } files[] = {
        {"amss.bin", r.amss}, {"m3.bin", r.m3}, {"board.bin", r.board}, {"regdb.bin", r.regdb}
    };
    for (const auto &f : files) {
        const char *a = base, *b = f.name;
        while (*a && *a == *b) { ++a; ++b; }
        if (*a || *b) continue;
        *data = f.blob.data;
        *bytes = f.blob.bytes;
        return 0;
    }
    return -1;
}

inline bool bind(const Resources &r, nw_board &board, lx_platform &platform) {
    Binding candidate{r, 0, 0, 0};
    if (active.msi || !valid(r) || !discover(candidate)) return false;
    active = candidate;
    board.bar = r.bar;
    board.bar_len = r.barBytes;
    board.device_id = 0x1107;
    board.msi_cap = uint16_t(candidate.msi);
    board.irq_base = r.irqBase;
    board.cfg_read = configRead;
    board.cfg_write = configWrite;
    board.msi_target = msiTarget;
    platform.dma_map = dmaMap;
    platform.fw_get = firmwareGet;
    return true;
}
} // namespace nx_wifi::transport
