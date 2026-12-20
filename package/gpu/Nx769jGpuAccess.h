// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>
#include <stddef.h>

// Method 19, ABI 2 legacy entries. The list describes host imports only.
// Driver command pools and owned buffers are outside this contract.
namespace nx769j_access {
constexpr unsigned Max = 60;
constexpr unsigned Method = 19, PacketBytes = 4080, Capability = 8;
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

struct Plan {
    Range entries[Max];
    unsigned count;
    bool complete;

    // Resolve handles while holding the client/VM lock. Never carry a
    // userspace handle or a movable mapping pointer across a fence.
    template<class Resolve>
    bool resolve(uint32_t flags, unsigned size, const Range *input, Resolve lookup) {
        count = 0;
        complete = false;
        if (flags != 3 || size > Max || (size && !input)) return false;
        for (unsigned i = 0; i < size; ++i) {
            Range r = input[i];
            if (!lookup(r)) return false;
            // Coalesce only overlapping/adjacent spans of the same access.
            // Never invalidate an unlisted gap between two independent ranges.
            unsigned j = 0;
            while (j < count) {
                const auto &prior = entries[j];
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
