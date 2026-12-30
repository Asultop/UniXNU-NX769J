// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J-only ABI. online=1 selects the EFI read service, online=2 the exclusive XNU read owner.
#ifndef NX769J_RESIDENT_H
#define NX769J_RESIDENT_H
#include <stdint.h>
#include <stddef.h>
#define NX_SERVICE_MAGIC 0x3136434953584eULL
#define NX_UNIXNU_FIRST 115613440ULL
#define NX_UNIXNU_BLOCKS 8388608ULL
#define NX_READ_BLOCKS 32u
#define NX_BLOCK_BYTES 4096u
struct nx_resident_page {
    uint64_t magic;
    uint32_t version, size;
    uint64_t base, span, actual, blocks;
    uint32_t paints, online;
    uint32_t display_request, display_ack;
    uint32_t cpu0_release_requested;
    int32_t cpu0_off_failed;
    uint8_t pad0[56];
    uint32_t request, count;
    uint64_t lba;
    uint8_t pad1[112];
    uint32_t answer, status;
    uint8_t pad2[120];
    uint32_t stop;
    uint8_t pad3[124];
    uint8_t data[NX_READ_BLOCKS * NX_BLOCK_BYTES];
};
#ifdef __cplusplus
#define NX_OFFSET_ASSERT static_assert
#else
#define NX_OFFSET_ASSERT _Static_assert
#endif
NX_OFFSET_ASSERT(offsetof(struct nx_resident_page,request)==128,"request ABI");
NX_OFFSET_ASSERT(offsetof(struct nx_resident_page,display_request)==56,"display ABI");
NX_OFFSET_ASSERT(offsetof(struct nx_resident_page,answer)==256,"answer ABI");
NX_OFFSET_ASSERT(offsetof(struct nx_resident_page,stop)==384,"return ABI");
NX_OFFSET_ASSERT(offsetof(struct nx_resident_page,data)==512,"transfer ABI");
#undef NX_OFFSET_ASSERT
#endif
