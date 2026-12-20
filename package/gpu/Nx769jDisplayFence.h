// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>
#include <stddef.h>

namespace nx769j_fence {
// The two-pipe staging path does not use directPages to install SMMU mappings.
// Borrow its 64 KiB scratch space for a single query on the display work loop.
struct Surface {
    static constexpr unsigned Slots=8192, Limit=6144, Probes=64;
    uint64_t *pages;
    static unsigned hash(uint64_t pa) {
        return unsigned(((pa>>12)*UINT64_C(11400714819323198485))>>51);
    }
    bool add(uint64_t pa) {
        if(!pa || (pa&4095))return false;
        for(unsigned n=0,i=hash(pa);n<Probes;++n,i=(i+1)&(Slots-1)) {
            if(!pages[i] || pages[i]==pa) {pages[i]=pa;return true;}
        }
        return false;
    }
    // True means the lookup was conclusive. A full probe chain is
    // neither proof of absence nor evidence of a writer.
    bool lookup(uint64_t pa,bool &overlap) const {
        for(unsigned n=0,i=hash(pa);n<Probes;++n,i=(i+1)&(Slots-1)) {
            if(!pages[i])return true;
            if(pages[i]==pa){overlap=true;return true;}
        }
        return false;
    }
    bool excludes(uint64_t pa) const {
        bool overlap=false;
        return lookup(pa,overlap) && !overlap;
    }
    // Physical order can differ from logical order. Check every writable
    // page, including a partial import starting inside the IOSurface.
    template<class Span>
    bool scan(const Span *spans,size_t count,uint64_t start,uint64_t bytes,unsigned &budget,bool &overlap) const {
        if(!spans || !count || !bytes || (start|bytes)&4095 || start>UINT64_MAX-bytes ||
           bytes/4096>budget)return false;
        size_t i=0,hi=count;
        while(i<hi) {
            const size_t mid=i+(hi-i)/2;
            if(spans[mid].offset<=start)i=mid+1;
            else hi=mid;
        }
        if(!i)return false;
        --i;
        for(uint64_t pos=start;pos<start+bytes;pos+=4096) {
            if(i==count)return false;
            const auto &s=spans[i];
            if(!s.bytes || s.offset>UINT64_MAX-s.bytes || !s.physical || ((s.offset|s.bytes|s.physical)&4095) ||
               s.physical>UINT64_MAX-s.bytes || pos<s.offset || pos-s.offset>=s.bytes)return false;
            --budget;
            if(!lookup(s.physical+(pos-s.offset),overlap))return false;
            if(pos-s.offset+4096==s.bytes) {
                ++i;
                if(pos+4096<start+bytes && (i==count || spans[i].offset!=pos+4096))return false;
            }
        }
        return true;
    }
    template<class Span>
    bool disjoint(const Span *spans,size_t count,uint64_t start,uint64_t bytes,unsigned &budget) const {
        bool overlap=false;
        return scan(spans,count,start,bytes,budget,overlap) && !overlap;
    }
};

// A positive proof only. Serialize updates under the driver lock. The
// display can read this word without touching any job, VM or ring pointer.
struct Idle {
    uint32_t retired=0;
    bool submitting=false, disabled=false;
    void clear() {__atomic_exchange_n(&retired,0u,__ATOMIC_ACQ_REL);}
    void disable() {disabled=true;clear();}
    void publish(uint32_t fence) {
        if(!submitting && !disabled)__atomic_store_n(&retired,fence,__ATOMIC_RELEASE);
    }
    uint32_t load() const {return __atomic_load_n(&retired,__ATOMIC_ACQUIRE);}
    struct Dispatch {
        Idle &state;
        explicit Dispatch(Idle &s):state(s) {state.submitting=true;state.clear();}
        ~Dispatch() {state.submitting=false;}
    };
};
}
