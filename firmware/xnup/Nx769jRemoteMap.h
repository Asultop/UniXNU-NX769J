// SPDX-License-Identifier: BSD-2-Clause-Patent
// Low reservations in the NX769J resident EFI map. This record describes
// allocation exclusion only. It cannot convey VMID or device ownership.
#pragma once
#include <stdint.h>
#include <stddef.h>
#define NX_REMOTE_PROPERTY "nx769j-remote-map"
#define NX_REMOTE_MAGIC 0x31524d4eu
#define NX_REMOTE_COUNT 16u
#define NX_REMOTE_ALL 0xffffu
struct nx_remote_record {
    uint32_t magic, descriptors, present, complete, reserved, uncached, conflict, overlap;
    uint64_t high, span, outside, outside_bytes;
};

static inline int nx_remote_valid(const struct nx_remote_record *r) {
    return r && r->magic==NX_REMOTE_MAGIC && r->descriptors && r->descriptors<=4096 &&
        r->present==NX_REMOTE_ALL && r->complete==NX_REMOTE_ALL &&
        r->reserved==NX_REMOTE_ALL && r->uncached==NX_REMOTE_ALL &&
        !r->conflict && !r->overlap && r->high>=0x100000000ULL &&
        r->span && r->span<=UINT64_MAX-r->high && r->outside>=0xb8000000ULL &&
        r->outside_bytes==(64ULL<<20) && r->outside<=0xd7cc0000ULL-r->outside_bytes &&
        !((r->high|r->span|r->outside)&4095);
}

#if defined(NX_LOADER_RESIDENT) || defined(NX_REMOTE_TEST)
struct nx_remote_range { uint32_t base, bytes; };
static const struct nx_remote_range nx_remote_ranges[NX_REMOTE_COUNT] = {
    {0x9de80000,0x80000}, {0x9df00000,0x4080000}, // ADSP DTB and firmware
    {0x81d00000,0x200000}, {0x81c60000,0x20000}, // SMEM and command database
    {0x8bc00000,0xf400000}, {0x9b000000,0x80000}, // MPSS and modem DTB
    {0x86b00000,0x4900000}, {0x8b400000,0x800000}, // DSM 1 and 2
    {0x9b080000,0x10000}, {0x9b090000,0xa000}, // IPA and IPA GSI
    {0x9b300000,0x800000}, {0x9bb00000,0x800000}, // Camera and video
    {0x9ca00000,0x1400000}, {0x9de00000,0x80000}, // CDSP and DTB
    {0x81f00000,0x20000}, {0x84800000,0x200000} // ADSP MHI and QLink
};
static inline uint64_t nx_remote_word(const uint8_t *p) {
    uint64_t value=0;
    for (unsigned i=0;i<8;++i) value|=(uint64_t)p[i]<<(i*8);
    return value;
}
static inline int nx_remote_scan(const uint8_t *map,size_t bytes,size_t stride,
    uint64_t high,uint64_t span,uint64_t outside,uint64_t outside_bytes,struct nx_remote_record *out) {
    struct nx_remote_record r={0};
    uint64_t covered[NX_REMOTE_COUNT]={0};
    if (!map || !out || !bytes || stride<40 || stride>4096 || (stride&7) ||
        bytes%stride || bytes/stride>4096 || !span || !outside_bytes ||
        high>UINT64_MAX-span || outside>UINT64_MAX-outside_bytes) return 0;
    r.high=high; r.span=span; r.outside=outside; r.outside_bytes=outside_bytes;
    r.descriptors=(uint32_t)(bytes/stride);
    r.reserved=r.uncached=NX_REMOTE_ALL;
    for (size_t at=0; at<bytes; at+=stride) {
        const uint8_t *d=map+at;
        uint64_t start=nx_remote_word(d+8), pages=nx_remote_word(d+24);
        if ((start&4095) || !pages || pages>(UINT64_MAX-start)/4096 ||
            nx_remote_word(d+16)) return 0;
        uint64_t end=start+4096*pages;
        for (unsigned i=0;i<NX_REMOTE_COUNT;++i) {
            const uint64_t lo=nx_remote_ranges[i].base, hi=lo+nx_remote_ranges[i].bytes;
            const uint32_t bit=1u<<i;
            uint64_t begin=start>lo ? start : lo, limit=end<hi ? end : hi;
            if ((high<hi && high+span>lo) || (outside<hi && outside+outside_bytes>lo))
                r.overlap|=bit;
            if (begin>=limit) continue;
            r.present|=bit;
            if ((uint32_t)nx_remote_word(d)!=0) r.reserved&=~bit;
            if ((nx_remote_word(d+32)&~0x4000ULL)!=1) r.uncached&=~bit;
            // Never let a duplicate fragment compensate for a missing page.
            if (covered[i]) for (size_t k=0;k<at;k+=stride) {
                uint64_t previous=nx_remote_word(map+k+8);
                if (previous<limit && previous+4096*nx_remote_word(map+k+24)>begin) {
                    r.conflict|=bit;
                    break;
                }
            }
            covered[i]+=limit-begin;
        }
    }
    for (unsigned i=0;i<NX_REMOTE_COUNT;++i)
        if (covered[i]==nx_remote_ranges[i].bytes && !(r.conflict&(1u<<i))) r.complete|=1u<<i;
    r.reserved&=r.complete;
    r.uncached&=r.reserved;
    r.magic=NX_REMOTE_MAGIC;
    *out=r;
    return 1;
}
#endif
