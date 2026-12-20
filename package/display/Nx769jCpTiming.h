// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

// The ring writes a 64-bit CP_ALWAYS_ON_COUNTER pair around each framed
// submission. Its 19.2 MHz interval ends before the final BV rendezvous.
// This measures CP processing, not complete display or shader execution.
namespace nx769j_cp {
struct Record {
    uint64_t sequence;
    uint32_t pid, fence, us;
};
struct Slots {
    Record values[64]{};
    // GPU retirement is serialized by the driver. A display reader can
    // race a later wrap, so use an atomic sequence token on both sides.
    void put(uint64_t sequence,uint32_t pid,uint32_t fence,uint32_t latest,
             uint32_t status,uint64_t begin,uint64_t end) {
        if(!sequence || !pid || !fence)return;
        Record &r=values[fence & 63];
        __atomic_store_n(&r.sequence,0ull,__ATOMIC_SEQ_CST);
        if(status!=31 || latest-fence>=64 || !begin || end<=begin ||
           end-begin>192000000ull)return;
        const uint32_t us=uint32_t(((end-begin)*5+48)/96);
        if(!us)return;
        __atomic_store_n(&r.pid,pid,__ATOMIC_RELAXED);
        __atomic_store_n(&r.fence,fence,__ATOMIC_RELAXED);
        __atomic_store_n(&r.us,us,__ATOMIC_RELAXED);
        __atomic_store_n(&r.sequence,sequence,__ATOMIC_RELEASE);
    }
    uint32_t get(uint64_t seq,uint32_t pid,uint32_t fence) const {
        if(!seq || !pid || !fence)return 0;
        const Record &r=values[fence & 63];
        if(__atomic_load_n(&r.sequence,__ATOMIC_ACQUIRE)!=seq)return 0;
        const uint32_t us=__atomic_load_n(&r.us,__ATOMIC_RELAXED);
        const uint32_t owner=__atomic_load_n(&r.pid,__ATOMIC_RELAXED);
        const uint32_t ticket=__atomic_load_n(&r.fence,__ATOMIC_RELAXED);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        return ticket==fence && owner==pid && __atomic_load_n(&r.sequence,__ATOMIC_ACQUIRE)==seq ? us:0;
    }
};
}
