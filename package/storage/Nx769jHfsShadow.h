// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jHfsWindow.h"

#if defined(NX769J_HFS_SHADOW_PACK)
#if NX769J_HFS_SHADOW_PACK != 1 || !defined(NX769J_HFS_SHADOW_GROW) || \
    !defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_16G)
#error "Packing is restricted to the volatile growth profile"
#endif
#include <stddef.h>
#if defined(NX769J_HFS_PACK_HOST)
#if defined(KERNEL) || !__STDC_HOSTED__
#error "Host codec in a kernel build"
#endif
extern "C" size_t nx_pack_encode(uint8_t *, size_t, const uint8_t *, size_t, void *);
extern "C" size_t nx_pack_decode(uint8_t *, size_t, const uint8_t *, size_t, void *);
#else
extern "C" {
#include <vm/lz4.h>
}
static_assert(lz4_encode_scratch_size <= 8192 && !lz4_decode_scratch_size, "LZ4 work size");
static inline size_t nx_pack_encode(uint8_t *dst, size_t n, const uint8_t *src, size_t len, void *work) {
    return lz4raw_encode_buffer(dst,n,src,len,static_cast<lz4_hash_entry_t *>(work));
}
static inline size_t nx_pack_decode(uint8_t *dst, size_t n, const uint8_t *src, size_t len, void *work) {
    return lz4raw_decode_buffer(dst,n,src,len,work);
}
#endif
#endif

// The caller holds nx_disk_lock across the entire request, including
// reads of clean blocks. The physical base must remain read-only for this boot.
namespace nx_shadow {
struct Disk {
    static constexpr uint64_t Limit = 1ULL << 30;
    uint64_t read_blocks = 0, written_blocks = 0, base_blocks = 0;
    uint64_t dirty_blocks = 0, allocated_bytes = 0;
#ifdef NX769J_HFS_SHADOW_PACK
    uint64_t packed_pairs = 0, recycled_pages = 0, packed_total = 0;
#endif
    bool failed = false, frozen = false;

    Disk() = default;
    Disk(const Disk &) = delete;
    Disk &operator=(const Disk &) = delete;

    bool init() {
        if (failed || root) return stop();
        root = static_cast<Slot **>(allocate(Groups * sizeof(*root)));
        if (!root) return false;
        __builtin_memset(root, 0, Groups * sizeof(*root));
#ifdef NX769J_HFS_SHADOW_PACK
        work = static_cast<uint8_t *>(allocate(WorkBytes));
        if (!work) { destroy(); return false; }
#endif
        return true;
    }

    uint64_t remaining() const {
        return allocated_bytes < Limit ? Limit - allocated_bytes : 0;
    }

    // Reserve all future page tables and 8 MiB for pending metadata.
    // Count only whole new slabs plus unused slots in the current slab.
    // Buffered and concurrent writes may consume this snapshot.
    uint32_t availableBlocks() const {
        constexpr uint64_t spare = 8ULL << 20;
        const uint64_t overhead = (Groups - group_count) * Entries * sizeof(Slot) + spare;
        return root && !failed && !frozen && remaining() >= overhead ?
            uint32_t((remaining() - overhead) / (Pages * Bytes) * Pages + reusable()) : 0;
    }

    // Reserve the journal and both headers before publishing the disk.
    // Unwritten slots still read the original medium, including dirty logs.
    bool prime(const nx_hfs::Journal &journal) {
        return pin(0, 1) && pin(NX_HFS_BLOCKS - 1, 1) &&
            (NX_HFS_MEDIA_BLOCKS == NX_HFS_BLOCKS || pin(NX_HFS_MEDIA_BLOCKS - 1, 1)) &&
            pin(journal.info, 1) && pin(journal.first, journal.blocks);
    }

    // Preflight a whole BSD request, including every 128 KiB transfer.
    // A budget miss allocates nothing and freezes all subsequent writes.
    // The readable snapshot survives. Actual memory or media faults remain fatal.
    bool reserve(uint64_t block, uint32_t n) {
        if (!valid(block, n)) return stop();
        if (frozen) return false;
        const uint64_t end = block + n;
        uint64_t cost = 0, needed = 0;
        for (uint64_t index = block; index < end; ++index) {
            const Slot *group = root[index / Entries];
            if (!group && (index == block || !(index % Entries)))
                cost += Entries * sizeof(Slot);
#ifdef NX769J_HFS_SHADOW_PACK
            if (group && group[index % Entries].packed) {
                // Touching either half expands the whole pair once, even
                // when the write only updates a partial 512-byte sector.
                if (index == block || !(index & 1)) ++needed;
                continue;
            }
#endif
            if (!group || !group[index % Entries].data) ++needed;
        }
        if (needed > reusable())
            cost += ((needed - reusable() + Pages - 1) / Pages) * Pages * Bytes;
        if (cost > remaining()) {
            frozen = true;
            return false;
        }
        for (uint64_t index = block; index < end; ++index) {
            Slot *&group = root[index / Entries];
            if (!group) {
                group = static_cast<Slot *>(allocate(Entries * sizeof(*group)));
                if (!group) return false;
                __builtin_memset(group, 0, Entries * sizeof(*group));
                ++group_count;
            }
            Slot &s = group[index % Entries];
#ifdef NX769J_HFS_SHADOW_PACK
            if (s.packed) {
                Slot *pair = group + ((index % Entries) & ~1ULL);
                if (!decode(pair) || !assign(pair[1])) return false;
                __builtin_memcpy(pair[0].data, decoded(), Bytes);
                __builtin_memcpy(pair[1].data, decoded()+Bytes, Bytes);
                pair[0].packed = pair[1].packed = 0;
                --packed_pairs;
            }
#endif
            if (!s.data && !assign(s)) return false;
        }
        return true;
    }

    bool write(uint64_t block, uint32_t n, const void *src) {
        if (!src) return stop();
        if (!reserve(block, n)) return false;
        const uint8_t *in = static_cast<const uint8_t *>(src);
        for (uint32_t i = 0; i < n; ++i) {
            const uint64_t b = block + i;
            Slot &s = *lookup(b);
            __builtin_memcpy(s.data, in, Bytes);
            if (!s.dirty) ++dirty_blocks;
            s.dirty = true;
            in += Bytes;
        }
#ifdef NX769J_HFS_SHADOW_PACK
        // Only bytes from this completed transfer are candidates. Repacking
        // cannot consume a newly allocated slab or fail a successful write.
        for (uint32_t i = uint32_t(block & 1); i + 1 < n; i += 2)
            pack(lookup(block+i), static_cast<const uint8_t *>(src) + i*Bytes);
#endif
        written_blocks += n;
        return true;
    }

    template<class Read>
    bool read(uint64_t block, uint32_t n, void *dst, Read underlying) {
        if (!dst || !valid(block, n)) return stop();
        uint8_t *out = static_cast<uint8_t *>(dst);
        const uint64_t end = block + n;
        while (block < end) {
#ifdef NX769J_HFS_SHADOW_PACK
            const Slot *slot = lookup(block);
            if (slot && slot->packed) {
                if (!decode(lookup(block & ~1ULL))) return false;
                const unsigned count = !(block & 1) && end-block >= 2 ? 2 : 1;
                __builtin_memcpy(out, decoded() + (block & 1)*Bytes, count*Bytes);
                block += count;
                out += count*Bytes;
                continue;
            }
#endif
            const uint8_t *page = cached(block);
            if (page) {
                __builtin_memcpy(out, page, Bytes);
                out += Bytes;
                ++block;
            } else {
                const uint64_t first = block++;
                while (block < end && !dirty(block)) ++block;
                const uint32_t count = static_cast<uint32_t>(block - first);
                if (!underlying(first, count, out)) return stop();
                base_blocks += count;
                out += count * Bytes;
            }
        }
        read_blocks += n;
        return true;
    }

    // Only after all clients have stopped. Never discard a live journal or
    // retry against the base after a failure. Normal ownership lasts to reboot.
    void destroy() {
        failed = true;
        if (!root) return;
        for (uint64_t i = 0; i < Groups; ++i) {
            Slot *group = root[i];
            if (!group) continue;
            for (uint64_t j = 0; j < Entries; ++j) {
                if (group[j].owner) IOFreeData(group[j].data, Pages * Bytes);
            }
            IOFreeData(group, Entries * sizeof(*group));
        }
        IOFreeData(root, Groups * sizeof(*root));
#ifdef NX769J_HFS_SHADOW_PACK
        if (work) IOFreeData(work, WorkBytes);
        work = recycle = nullptr;
        recycled_pages = packed_pairs = 0;
#endif
        root = nullptr;
        slab = nullptr;
        unused = group_count = 0;
        allocated_bytes = 0;
    }

private:
    static constexpr uint64_t Bytes = 4096, Pages = 4, Entries = 256;
    static constexpr uint64_t Groups = (NX_HFS_MEDIA_BLOCKS + Entries - 1) / Entries;
    struct Slot {
        uint8_t *data;
        bool dirty, owner;
#ifdef NX769J_HFS_SHADOW_PACK
        bool pinned;
        uint16_t packed;
#endif
    };
    static_assert(sizeof(Slot) * Entries == Bytes, "one 4 KiB page table");
    Slot **root = nullptr;
    uint8_t *slab = nullptr;
    uint64_t unused = 0, group_count = 0;

    bool pin(uint64_t block, uint32_t n) {
        if (!reserve(block,n)) return false;
#ifdef NX769J_HFS_SHADOW_PACK
        for (uint32_t i=0;i<n;++i) lookup(block+i)->pinned=true;
#endif
        return true;
    }

    uint64_t reusable() const {
#ifdef NX769J_HFS_SHADOW_PACK
        return unused + recycled_pages;
#else
        return unused;
#endif
    }

    bool assign(Slot &s) {
#ifdef NX769J_HFS_SHADOW_PACK
        if (recycle) {
            s.data = recycle;
            __builtin_memcpy(&recycle, s.data, sizeof(recycle));
            --recycled_pages;
            return true;
        }
#endif
        // Only a slab's first slot owns its allocation until teardown.
        if (!unused) {
            slab = static_cast<uint8_t *>(allocate(Pages * Bytes));
            if (!slab) return false;
            unused = Pages;
            s.owner = true;
        }
        s.data = slab + (Pages - unused) * Bytes;
        --unused;
        return true;
    }

#ifdef NX769J_HFS_SHADOW_PACK
    // Work space is private to the serialized disk. The extra decode byte
    // distinguishes a valid 8 KiB page pair from truncated output.
    static constexpr size_t WorkBytes = 8 * Bytes;
    uint8_t *work = nullptr, *recycle = nullptr;
    uint8_t *codec() const {
        return reinterpret_cast<uint8_t *>((reinterpret_cast<uintptr_t>(work)+63)&~uintptr_t(63));
    }
    uint8_t *decoded() const { return codec() + 5*Bytes; }

    void pack(Slot *pair, const uint8_t *src) {
        if (pair[0].pinned || pair[1].pinned || pair[1].owner) return;
        // The codec gets enough space even for an all-literal stream.
        // Only a validated result of at most one page enters the disk.
        uint8_t *compressed = codec() + 2*Bytes;
        size_t size = nx_pack_encode(compressed,3*Bytes,src,2*Bytes,codec());
        if (!size || size>Bytes ||
            nx_pack_decode(decoded(),2*Bytes+1,compressed,size,nullptr)!=2*Bytes ||
            __builtin_memcmp(decoded(),pair[0].data,Bytes) ||
            __builtin_memcmp(decoded()+Bytes,pair[1].data,Bytes)) return;
        __builtin_memcpy(pair[0].data,compressed,size);
        __builtin_memcpy(pair[1].data,&recycle,sizeof(recycle));
        recycle = pair[1].data;
        pair[1].data = nullptr;
        pair[0].packed = pair[1].packed = uint16_t(size);
        ++recycled_pages;
        ++packed_pairs;
        ++packed_total;
    }

    bool decode(const Slot *pair) {
        if (!pair || !pair[0].data || pair[1].data || pair[1].owner ||
            !pair[0].dirty || !pair[1].dirty || !pair[0].packed ||
            pair[0].packed>Bytes || pair[0].packed!=pair[1].packed ||
            nx_pack_decode(decoded(),2*Bytes+1,pair[0].data,pair[0].packed,nullptr)!=2*Bytes)
            return stop();
        return true;
    }
#endif

    bool stop() { failed = true; return false; }
    bool valid(uint64_t b, uint32_t n) const {
        return root && !failed && n && b < NX_HFS_MEDIA_BLOCKS && n <= NX_HFS_MEDIA_BLOCKS - b;
    }
    void *allocate(uint64_t bytes) {
        void *p = bytes <= Limit - allocated_bytes ? IOMallocData(bytes) : nullptr;
        if (p) allocated_bytes += bytes;
        else failed = true;
        return p;
    }
    Slot *lookup(uint64_t b) const {
        Slot *group = root[b / Entries];
        return group ? &group[b % Entries] : nullptr;
    }
    const uint8_t *cached(uint64_t b) const {
        const Slot *s = lookup(b);
        return s && s->dirty ? s->data : nullptr;
    }
    bool dirty(uint64_t b) const {
        const Slot *s = lookup(b);
        return s && s->dirty;
    }
};
}
