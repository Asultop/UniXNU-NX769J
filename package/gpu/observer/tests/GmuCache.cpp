// SPDX-License-Identifier: BSD-2-Clause-Patent
// Verify every callback using CPU addresses only. No cache instructions.
#include "../GmuCache.h"
#include <assert.h>
#include <stdio.h>

using namespace nx_gpu::gmu;

namespace {
alignas(PageBytes) uint8_t storage[StageBytes + TableBytes + 2 * PageBytes];

void verify(const void *backing, size_t backingBytes, const void *tables, size_t tableBytes,
            unsigned line) {
    size_t cleaned = 0;
    unsigned barriers = 0;
    auto clean = [&](uintptr_t at) {
        const bool data = cleaned < StageBytes;
        assert(barriers == (data ? 1u : 2u));
        assert(cleaned < StageBytes + TableBytes);
        const uintptr_t start = reinterpret_cast<uintptr_t>(data ? backing : tables);
        assert(at == start + (data ? cleaned : cleaned - StageBytes));
        cleaned += line;
    };
    auto barrier = [&]() {
        constexpr size_t boundaries[] = {0, StageBytes, StageBytes + TableBytes};
        assert(barriers < 3 && cleaned == boundaries[barriers]);
        ++barriers;
    };
    assert(cleanImage(backing, backingBytes, tables, tableBytes, line, clean, barrier));
    assert(barriers == 3 && cleaned == StageBytes + TableBytes);
}

void reject(const void *backing, size_t backingBytes, const void *tables, size_t tableBytes,
            unsigned line = 64) {
    unsigned calls = 0;
    auto clean = [&](uintptr_t) { ++calls; };
    auto barrier = [&]() { ++calls; };
    assert(!cleanImage(backing, backingBytes, tables, tableBytes, line, clean, barrier));
    assert(calls == 0);
}
} // namespace

int main() {
    uint8_t *const data = storage;
    uint8_t *const pt = storage + StageBytes;
    for (unsigned line = 16; line <= 2048; line *= 2) {
        verify(data, StageBytes, pt, TableBytes, line);
        // Reverse address order, leave a gap, and advertise spare bytes on both sides.
        verify(storage + TableBytes + PageBytes, StageBytes + 1, storage, TableBytes + 37, line);
    }
    puts("PASS GMU cache 139+6 pages, exact addresses, no tails, three ordered barriers");

    constexpr unsigned invalid[] = {0, 1, 4, 8, 15, 24, 63, 96, 2049, 4096, UINT32_MAX};
    for (unsigned line : invalid) reject(data, StageBytes, pt, TableBytes, line);
    reject(nullptr, StageBytes, pt, TableBytes);
    reject(data, StageBytes, nullptr, TableBytes);
    reject(data, StageBytes - 1, pt, TableBytes);
    reject(data, StageBytes, pt, TableBytes - 1);
    reject(data, 0, pt, TableBytes);
    reject(data, StageBytes, pt, 0);
    reject(data + 64, StageBytes, pt + PageBytes, TableBytes);
    reject(data, StageBytes, pt + 64, TableBytes);
    reject(data, StageBytes, data, TableBytes);
    reject(data, StageBytes, pt - PageBytes, TableBytes);
    reject(storage + TableBytes - PageBytes, StageBytes, storage, TableBytes);
    reject(data, StageBytes + 1, pt, TableBytes); // Only the spare capacity overlaps.
    reject(storage + TableBytes, StageBytes, storage, TableBytes + 1);
    const void *lastPage = reinterpret_cast<const void *>(UINTPTR_MAX - (PageBytes - 1));
    reject(lastPage, StageBytes, pt, TableBytes);
    reject(data, StageBytes, lastPage, TableBytes);
    reject(data, SIZE_MAX, pt, TableBytes);
    reject(data, StageBytes, pt, SIZE_MAX);
    puts("PASS GMU cache invalid line, size, base, overlap and wrap rejected before callbacks");
    return 0;
}
