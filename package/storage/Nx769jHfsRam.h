// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jHfsShadow.h"
#if !defined(NX769J_HFS_16G) || !defined(NX769J_HFS_SHADOW)
#error "Installed Data requires a 16 GiB RAM shadow"
#endif

// The caller holds the RamBlock gate. No flush, discard or write operation
// exists on the lower interface. Offsets and partial writes are byte based.
namespace nx_hfs_ram {
template<class Reader>
bool lower(Reader read, uint64_t first, uint32_t count, void *dst) {
    return dst && count && count <= 32 && first < NX_HFS_BLOCKS &&
        count <= NX_HFS_BLOCKS - first &&
        read(0, NX_HFS_FIRST + first, count, dst);
}

template<class Reader, class Buffer>
uint64_t transfer(nx_shadow::Disk &disk, Reader read, Buffer &buffer, uint8_t *scratch,
                  bool write, uint64_t off, uint64_t len) {
    if (!scratch || !len || off >= NX_HFS_BYTES || len > NX_HFS_BYTES - off) return 0;
    const uint64_t end = (off + len + 4095) >> 12;
    if (write && !disk.reserve(off >> 12, uint32_t(end - (off >> 12)))) return 0;
    auto clean = [&](uint64_t b, uint32_t n, void *p) { return lower(read,b,n,p); };
    uint64_t done = 0;
    while (done < len) {
        const uint64_t block = off >> 12, skip = off & 4095;
        const uint64_t room = 32 * 4096 - skip;
        const uint64_t bytes = len - done < room ? len - done : room;
        const uint32_t n = uint32_t((skip + bytes + 4095) >> 12);
        if ((!write || skip || bytes != n * 4096ULL) && !disk.read(block,n,scratch,clean)) break;
        if (write) {
            if (buffer.read(done,scratch+skip,bytes) != bytes || !disk.write(block,n,scratch)) break;
        } else if (buffer.copy(done,scratch+skip,bytes) != bytes) break;
        done += bytes;
        off += bytes;
    }
    return done;
}
}
