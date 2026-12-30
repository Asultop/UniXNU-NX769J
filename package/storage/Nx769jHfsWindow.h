// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Absolute 4 KiB sectors on LUN0. No GPT entry is created for this window.
#define NX_HFS_FIRST 119807744ULL
#define NX_HFS_ORIGINAL_BLOCKS 786432ULL
#define NX_HFS_GROWN_BLOCKS 4194304ULL
#ifdef NX769J_HFS_16G
#if NX769J_HFS_16G != 1 || defined(NX_HFS_HOST_GEOMETRY) || \
    defined(NX769J_HFS_EXPLICIT_D) || defined(NX769J_HFS_SESSION_TRIAL) || \
    defined(NX769J_HFS_LS_REBUILD) || defined(NX769J_HFS_LS_ARCHIVE) || \
    defined(NX769J_HFS_PERSONA_ARCHIVE) || defined(NX769J_HFS_BV4_PROBE)
#error "Invalid 16 GiB HFSX profile"
#endif
#define NX_HFS_BLOCKS NX_HFS_GROWN_BLOCKS
#else
#define NX_HFS_BLOCKS NX_HFS_ORIGINAL_BLOCKS
#endif
#define NX_HFS_BYTES (NX_HFS_BLOCKS * 4096ULL)

// Admission still reads the original volume and both of its headers. Only
// the volatile disk can have more sectors than the admitted physical base.
#if defined(NX769J_HFS_SHADOW_GROW)
#if NX769J_HFS_SHADOW_GROW != 1 || !defined(NX769J_HFS_SHADOW) || NX769J_HFS_SHADOW != 1 || \
    defined(NX769J_HFS_16G) || defined(NX_HFS_HOST_GEOMETRY) || defined(NX769J_HFS_EXPLICIT_D) || \
    defined(NX769J_HFS_SESSION_TRIAL) || defined(NX769J_HFS_LS_REBUILD) || \
    defined(NX769J_HFS_LS_ARCHIVE) || defined(NX769J_HFS_PERSONA_ARCHIVE) || \
    defined(NX769J_HFS_BV4_PROBE) || defined(NX769J_CALENDAR_CACHE) || \
    (defined(NX769J_WIDGET_LS_SHADOW) && NX769J_WIDGET_LS_SHADOW != 1)
#error "Shadow growth requires the original ordinary read-only HFSX base"
#endif
#define NX_HFS_MEDIA_BLOCKS NX_HFS_GROWN_BLOCKS
#else
#define NX_HFS_MEDIA_BLOCKS NX_HFS_BLOCKS
#endif

#ifdef __cplusplus
namespace nx_hfs {
// Only the hosted fixture accepts both geometries in one binary.
template<uint64_t Blocks>
constexpr uint64_t checkedBlocks() {
#if defined(NX_HFS_HOST_GEOMETRY) && !defined(KERNEL) && __STDC_HOSTED__
    static_assert(Blocks==NX_HFS_BLOCKS || Blocks==NX_HFS_GROWN_BLOCKS, "unexpected host HFSX geometry");
#else
    static_assert(Blocks==NX_HFS_BLOCKS, "only the resident HFSX geometry is permitted");
#endif
    return Blocks;
}

inline uint32_t be32(const uint8_t *p) {
    return uint32_t(p[0])<<24 | uint32_t(p[1])<<16 | uint32_t(p[2])<<8 | p[3];
}
inline uint64_t be64(const uint8_t *p) {
    return uint64_t(be32(p))<<32 | be32(p+4);
}
// Accept a dirty journal for native replay. Never initialize a blank volume.
// FinderInfo words 6 and 7 identify the exact HFSX seed across mounts.
template<uint64_t Count=NX_HFS_BLOCKS>
inline bool header(const uint8_t *p, uint32_t high, uint32_t low) {
    constexpr uint64_t Blocks=checkedBlocks<Count>();
    if (!p || !(high|low) || be32(p)!=0x48580005 || !(be32(p+4)&0x2000) ||
        !be32(p+12) || be32(p+12)>=Blocks-1 || be32(p+40)!=4096 ||
        be32(p+44)!=Blocks || be32(p+48)>Blocks) return false;
    return be32(p+104)==high && be32(p+108)==low;
}

struct Journal {
    uint32_t info, first, blocks, sector;
    bool dirty;
};

// JournalInfoBlock is packed and big-endian. Only an initialized internal
// journal is valid. Exclude both volume header blocks and the JIB itself.
template<uint64_t Count=NX_HFS_BLOCKS>
inline bool journalInfo(const uint8_t *p, Journal &j) {
    constexpr uint64_t Blocks=checkedBlocks<Count>();
    constexpr uint64_t volumeBytes=Blocks*4096ULL;
    if (!p || be32(p)!=1 || !j.info || j.info>=Blocks-1) return false;
    const uint64_t offset=be64(p+36), bytes=be64(p+44);
    // journal_open requires at least 4096 / sizeof(block_info) sectors
    // for this 4 KiB device. Check before narrowing either 64-bit value.
    if ((offset|bytes)%4096 || offset<4096 || offset>=volumeBytes-4096 ||
        bytes<1024*1024 || bytes>1024*1024*1024 || bytes>volumeBytes-4096-offset)
        return false;
    j.first=uint32_t(offset/4096);
    j.blocks=uint32_t(bytes/4096);
    return j.info<j.first || j.info>=j.first+j.blocks;
}

// Check all eight inline extents of each volume-header metadata fork.
// The alternate header may have older counters and a different writer.
template<uint64_t Count=NX_HFS_BLOCKS>
inline bool separate(const uint8_t *vh, const Journal &j) {
    constexpr uint64_t Blocks=checkedBlocks<Count>();
    for (unsigned fork=112;fork<512;fork+=80) {
        for (unsigned i=fork+16;i<fork+80;i+=8) {
            const uint32_t start=be32(vh+i), count=be32(vh+i+4);
            if (!count) continue;
            if (!start || start>=Blocks-1 || count>Blocks-1-start ||
                (start<=j.info && j.info<start+count) ||
                (start<j.first+j.blocks && j.first<start+count)) return false;
        }
    }
    return true;
}

// JNLx is native-endian. Its checksum covers the first 44 bytes with
// the checksum field cleared, excluding the mutable sequence number.
inline bool journalHeader(const uint8_t *p, Journal &j) {
    if (!p) return false;
    const bool big=be32(p)==0x4a4e4c78;
    auto word=[&](unsigned n) {
        return big ? be32(p+n) : __builtin_bswap32(be32(p+n));
    };
    auto wide=[&](unsigned n) {
        return big ? be64(p+n) : __builtin_bswap64(be64(p+n));
    };
    uint32_t sum=0;
    for (unsigned i=0;i<44;++i)
        sum=(sum<<8) ^ (sum+((i>=36 && i<40)?0:p[i]));
    const uint64_t start=wide(8),end=wide(16),size=wide(24);
    const uint32_t list=word(32), sector=word(40);
    // A 3 MiB transaction buffer at 512 bytes per sector needs at most
    // 96 KiB of 16-byte block_info entries. The seed uses that maximum.
    if (word(0)!=0x4a4e4c78 || word(4)!=0x12345678 || word(36)!=~sum ||
        size!=uint64_t(j.blocks)*4096 || sector<512 || sector>4096 || (sector&(sector-1)) ||
        list<sector || list%sector || list>96*1024 || list>size-sector ||
        start<sector || start>size || end<sector || end>size || (start|end)%512) return false;
    // journal_open converts the seed's 512-byte header to 4096 after
    // replay. Either endpoint at size wraps to the first data sector.
    j.sector=sector;
    j.dirty=(start==size?sector:start)!=(end==size?sector:end);
    return true;
}

#ifdef NX769J_HFS_16G
// Both headers must describe the resized R291b volume. Only the allocation
// file and journal placement are fixed. Normal catalog growth is allowed.
inline bool grownHeader(const uint8_t *vh) {
    if (be32(vh+16)!=3881100154U || be64(vh+104)!=0x145e162485db3cbdULL ||
        be64(vh+112)!=NX_HFS_GROWN_BLOCKS/8 || be32(vh+124)!=128 ||
        be32(vh+128)!=1 || be32(vh+132)!=24 ||
        be32(vh+136)!=4755 || be32(vh+140)!=104) return false;
    for (unsigned field=144;field<192;field+=4)
        if (be32(vh+field)) return false;
    return true;
}

template<class Read>
inline bool grownBitmap(Read read, uint8_t *page) {
    // The first bitmap page covers the headers, journal and both bitmap
    // extents. The final bit reserves the alternate header at the disk end.
    if (!read(1,page)) return false;
    auto used=[page](unsigned n) { return (page[n/8] & (0x80u>>(n%8))) != 0; };
    for (unsigned i=0;i<2074;++i) if (!used(i)) return false;
    for (unsigned i=4755;i<4859;++i) if (!used(i)) return false;
    return read(4858,page) && (page[4095]&1);
}
#endif

template<uint64_t Count=NX_HFS_BLOCKS, class Read>
inline const char *checkJournal(Read read, uint8_t *scratch, unsigned capacity,
                                uint32_t high, uint32_t low, Journal &j) {
    constexpr uint64_t Blocks=checkedBlocks<Count>();
    if (!scratch || capacity<3*4096) return "scratch";
    uint8_t *primary=scratch+1024, *alternate=scratch+8192-1024, *page=scratch+8192;
    if (!read(0,scratch) || !header<Blocks>(primary,high,low)) return "primary";
    j.info=be32(primary+12);
    if (!read(Blocks-1,scratch+4096) || !header<Blocks>(alternate,high,low) ||
        be32(alternate+12)!=j.info) return "alternate";
    if (!read(j.info,page) || !journalInfo<Blocks>(page,j)) return "journal info";
    if (!separate<Blocks>(primary,j) || !separate<Blocks>(alternate,j)) return "journal overlap";
    if (!read(j.first,page) || !journalHeader(page,j)) return "journal header";
    // Only HFSJ selects early replay. Late initialization can reset the
    // log even if the primary claims a clean unmount. The alternate may lag.
    if (j.dirty && be32(primary+8)!=0x4846534a) return "journal writer";
#ifdef NX769J_HFS_16G
    if (j.info!=25 || j.first!=26 || j.blocks!=2048 ||
        !grownHeader(primary) || !grownHeader(alternate)) return "grown metadata";
    if (!grownBitmap(read,page)) return "grown bitmap";
#endif
    return nullptr;
}
}
#endif
