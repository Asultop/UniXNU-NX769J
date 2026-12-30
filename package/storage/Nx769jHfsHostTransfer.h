// SPDX-License-Identifier: BSD-2-Clause-Patent
// Simulate the proposed 16–32 GiB range on a host memory disk only.
#pragma once
#if !defined(NX_HFS_HOST_GEOMETRY) || defined(KERNEL) || !__STDC_HOSTED__
#error "HFSX migration simulation is host-only"
#else
#include "Nx769jOwnerDisk.h"
#include "Nx769jHfsWindow.h"
#include "../drivers/Nx769jResident.h"

namespace nx_hfs {
namespace simulation {
constexpr uint64_t Blocks=4194304ULL;
constexpr uint64_t Bytes=Blocks*nx_owner::Page;
static_assert(NX_HFS_FIRST+Blocks==NX_UNIXNU_FIRST+NX_UNIXNU_BLOCKS,
              "simulated HFSX must end at the partition boundary");

// The fixture supplies a simulated migration record independently of the
// headers. A real migration would need its own verified source and rollback.
enum class State { Unknown, InProgress, Verified };
struct Migration {
    State state;
    uint32_t high, low;
};

template<class Medium>
class Volume {
    struct Commands {
        Medium &media;
        bool read(uint64_t block,uint32_t n,void *dst) {
            return nx_owner::detail::inRange<Blocks>(block,n) &&
                media.read4k(NX_HFS_FIRST+block,n,dst);
        }
        bool write(uint64_t block,uint32_t n,void *src) {
            return nx_owner::detail::inRange<Blocks>(block,n) &&
                media.write4k(NX_HFS_FIRST+block,n,src,true);
        }
    } commands;
    uint8_t *scratch=nullptr;
    bool failed=false;
public:
    explicit Volume(Medium &media):commands{media} {}
    Volume(const Volume &)=delete;
    Volume &operator=(const Volume &)=delete;

    // Bind a single medium only after matching both volume IDs, JIB and
    // journal. No request may retry a partially completed transfer here.
    bool admit(Migration migration,uint8_t *stage,uint64_t capacity) {
        if (scratch || failed || !stage || capacity<nx_owner::Chunk*nx_owner::Page ||
            migration.state!=State::Verified || !(migration.high|migration.low)) return false;
        Journal j{};
        auto read=[this](uint64_t block,uint8_t *dst) { return commands.read(block,1,dst); };
        if (checkJournal<Blocks>(read,stage,3*4096,migration.high,migration.low,j)) return false;
        scratch=stage;
        return true;
    }

    template<class Buffer>
    uint64_t transfer(Buffer &buffer,bool write,uint64_t offset,uint64_t bytes) {
        if (!scratch || failed || !bytes || offset>=Bytes || bytes>Bytes-offset) return 0;
        const uint64_t done=nx_owner::detail::transferBounded<Blocks>(
            commands,buffer,write,offset,bytes,scratch);
        if (done!=bytes) failed=true;
        return done;
    }
};
}
}
#endif
