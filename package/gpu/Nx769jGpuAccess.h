// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>
#include <stddef.h>

// Method 19, ABI 2. The legacy list describes imports only. The negotiated
// conversion extension adds the complete set of owned roots and one IB.
namespace nx769j_access {
constexpr unsigned Max = 60;
constexpr unsigned Method = 19, PacketBytes = 4080, Capability = 8;
constexpr uint32_t Owned = 1u << 24;
constexpr uint32_t Render = 1u << 25;
constexpr unsigned RenderMax = 384;
constexpr uint32_t Read = 1u << 30, Write = 1u << 31, Pages = Read - 1;
struct Range {
    uint64_t handle;
    uint32_t offset, access;
    uint64_t start() const { return uint64_t(offset) << 12; }
    uint64_t length() const { return uint64_t(access & Pages) << 12; }
    bool valid(uint64_t bytes) const {
        return handle && (access & (Read | Write)) && length() &&
               start() < bytes && length() <= bytes - start();
    }
};
static_assert(sizeof(Range) == 16);

// Only accept complete, unaliased handles for a single scanout dispatch.
// The frontend holds shader, descriptor, private-memory and LUT leases.
// Every range includes the whole mapping, including the PM4 upload arena.
struct Scanout {
    unsigned inputs=0, outputs=0, commands=0, roots=0;
    bool include(const Range &r,uint64_t bytes,bool imported,bool command) {
        if(!r.valid(bytes) || r.offset || r.length()!=bytes || !(r.access&Read))return false;
        if(command) {
            if(imported || (r.access&Write))return false;
            ++commands;
        } else if(imported) {
            if(bytes==8960ull*2480)++inputs;
            else if(bytes==2703ull*4096 && (r.access&Write))++outputs;
            else return false;
        } else ++roots;
        return true;
    }
    bool valid() const {
        return inputs==1 && outputs==1 && commands==1 && roots>=2;
    }
};

// The prefix of the 128 IB records is still the original command list.
// The first spare word contains "NXRM" and the number of sorted, unique
// owned roots. IB backing stores come from the actual prefix, including
// the IB2 blocks appended by the PM4 uploader.
struct RenderSet {
    uint64_t handles[RenderMax];
    unsigned count;

    template<class IB, size_t Slots, class Lookup>
    bool resolve(const IB (&buffers)[Slots],unsigned commands,Lookup lookup) {
        static_assert(Slots==128 && sizeof(IB)==24);
        count=0;
        if(!commands || commands>=Slots)return false;
        const uint64_t tag=buffers[commands].handle;
        const unsigned roots=uint32_t(tag);
        if((tag>>32)!=0x4e58524d || !roots || roots>=(Slots-commands)*3 ||
           commands+roots>RenderMax)return false;
        unsigned used=0;
        uint64_t previous=0;
        for(unsigned i=1;i<=roots;++i) {
            const auto &b=buffers[commands+i/3];
            const uint64_t raw=i%3==1?b.iova:i%3==2?b.bytes:b.handle;
            if(raw<=previous || !lookup(raw,handles[used]))return false;
            previous=raw;
            ++used;
        }
        for(unsigned i=0;i<commands;++i) {
            uint64_t ib=0;
            if(!lookup(buffers[i].handle,ib))return false;
            unsigned j=0;
            while(j<used && handles[j]!=ib)++j;
            if(j==used)handles[used++]=ib;
        }
        count=used;
        return true;
    }
};

struct Plan {
    Range entries[Max];
    unsigned count;
    bool complete;
    bool owned;
    RenderSet render;

    // Resolve handles while holding the client/VM lock. Never carry a
    // userspace handle or a movable mapping pointer across a fence.
    template<class Resolve>
    bool resolve(uint32_t flags, unsigned size, const Range *input, Resolve lookup) {
        count = 0;
        complete = false;
        owned = false;
        render.count = 0;
        if ((flags & ~Owned) != 3 || size > Max || (size && !input)) return false;
        if ((flags & Owned) && size < 5) return false;
        for (unsigned i = 0; i < size; ++i) {
            Range r = input[i];
            if (!lookup(r)) return false;
            // Coalesce only overlapping/adjacent spans of the same access.
            // Never invalidate an unlisted gap between two independent ranges.
            unsigned j = 0;
            while (j < count) {
                const auto &prior = entries[j];
                if ((flags & Owned) && prior.handle==r.handle) return false;
                if (prior.handle != r.handle || ((prior.access ^ r.access) & ~Pages) ||
                    r.start() > prior.start() + prior.length() ||
                    prior.start() > r.start() + r.length()) { ++j; continue; }
                const uint64_t a = prior.start() + prior.length(), b = r.start() + r.length();
                if (prior.offset < r.offset) r.offset = prior.offset;
                const uint64_t pages = ((a > b ? a : b) - r.start()) >> 12;
                if (!pages || pages > Pages) return false;
                r.access = (r.access & ~Pages) | uint32_t(pages);
                entries[j] = entries[--count];
                j = 0;
            }
            entries[count++] = r;
        }
        owned = (flags & Owned) != 0;
        complete = true;
        return true;
    }
};

// One-based links survive growth of the VM's mapping array. Only map and
// unmap update this list. No allocation or high-water scan during a submit.
struct Link { uint32_t prev, next; };
struct List {
    uint32_t head;
    template<class Slot> void add(uint32_t index, Slot slot) {
        slot(index) = {0,head};
        if (head) slot(head-1).prev = index+1;
        head = index+1;
    }
    template<class Slot> bool remove(uint32_t index, Slot slot) {
        const auto link = slot(index);
        if ((link.prev ? slot(link.prev-1).next : head) != index+1 ||
            (link.next && slot(link.next-1).prev != index+1)) return false;
        if (link.prev) slot(link.prev-1).next = link.next;
        else head = link.next;
        if (link.next) slot(link.next-1).prev = link.prev;
        slot(index) = {};
        return true;
    }
};
}
