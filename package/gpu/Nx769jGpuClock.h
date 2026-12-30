// SPDX-License-Identifier: BSD-2-Clause-Patent
// CP cycles and XO time belong to a single retired, unreplayed A750 job.
#pragma once
#include <stdint.h>

namespace nx769j_clock {
constexpr unsigned Slots=64, Offset=1536, Bytes=Slots*16, Limit=16;
constexpr unsigned Control=0x500, Selector=0x8d0, Counter=0x300;
static_assert(Offset+Bytes<=4096);

struct Probe {
    uint64_t epoch=0, oldStart=0, oldEnd=0, oldXoStart=0, oldXoEnd=0;
    uint32_t gesture=0, fence=0, select=UINT32_MAX, control=UINT32_MAX;
};
struct Bin {
    uint64_t ticks,cycles;
    unsigned count;
};
struct Report {
    uint32_t gesture, attempts, armed, select, control;
    Bin levels[3];
};

// A single power thread sets epochs. Each transition invalidates the
// previous epoch even if the same level is acknowledged again later.
// No GPU client waits for the statistics or holds this gate across I/O.
class Meter {
    uint64_t active, serial;
    unsigned gate;
    Report window;
    bool claim() {
        unsigned idle=0;
        return __atomic_compare_exchange_n(&gate,&idle,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED);
    }
    void release() { __atomic_store_n(&gate,0u,__ATOMIC_RELEASE); }
    uint64_t epoch() const { return __atomic_load_n(&active,__ATOMIC_ACQUIRE); }
public:
    bool wanted() const { return epoch()!=0; }
    void invalidate() { __atomic_store_n(&active,0ull,__ATOMIC_RELEASE); }
    bool tick(uint32_t gesture, unsigned level, Report &out) {
        if (level!=1 && level!=6 && level!=11) gesture=0;
        if (!gesture || gesture!=window.gesture || unsigned(epoch()&255)!=level) invalidate();
        if (!claim()) return false;
        const bool finish=window.gesture && gesture!=window.gesture;
        if (finish) { out=window; window={}; }
        if (gesture && !epoch()) {
            if (!window.gesture) {
                window.gesture=gesture;
                window.select=window.control=UINT32_MAX;
            }
            __atomic_store_n(&active,(++serial<<8)|level,__ATOMIC_RELEASE);
        }
        release();
        return finish;
    }
    bool reserve(Probe &p) {
        const uint64_t token=epoch();
        if (!token || !claim()) return false;
        const bool take=token==epoch() && window.gesture && window.attempts<Limit;
        if (take) {
            ++window.attempts;
            p={};
            p.gesture=window.gesture;
            p.epoch=token;
        }
        release();
        return take;
    }
    void record(const Probe &p, uint64_t ticks, uint64_t cycles) {
        if (!p.epoch || !claim()) return;
        if (window.gesture==p.gesture) {
            if (p.fence) ++window.armed;
            if (p.control!=UINT32_MAX || p.select!=UINT32_MAX) {
                window.select=p.select;
                window.control=p.control;
            }
            if (p.epoch==epoch() && p.fence && p.control==1 && !p.select &&
                ticks>=9600 && ticks<=960000 && cycles && cycles<=64*ticks) {
                const unsigned level=unsigned(p.epoch&255);
                auto &v=window.levels[level==1?0:level==6?1:2];
                ++v.count; v.cycles+=cycles; v.ticks+=ticks;
            }
        }
        release();
    }
};
extern Meter meter;
} // namespace nx769j_clock
