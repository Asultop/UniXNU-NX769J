// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board policy for a supervised TSENS source. Never use the estimated SOC
// or junction temperature as a substitute for a battery thermistor.
#pragma once
#include <stdint.h>

namespace nx_fan_route {
// The GMU worker owns consecutive heartbeat observations. The key sampler
// consumes one request per new hot heartbeat. A request only asks for a
// fresh power sample. It cannot start the fan or authorize a GPU vote.
struct TouchHeat {
    uint32_t generation = 0, beat = 0;
    uint64_t last = 0, request = 0;

    void observe(uint64_t ms, uint32_t gen, uint32_t heartbeat, bool blocked) {
        if (!blocked || !ms || !heartbeat || heartbeat == UINT32_MAX) {
            last = beat = 0;
            __atomic_store_n(&request,0ull,__ATOMIC_RELEASE);
            return;
        }
        if (last && ms >= last && ms-last <= 200 && gen == generation && heartbeat == beat)
            return;
        const bool pair = last && ms > last && ms-last <= 200 &&
            gen == generation && heartbeat == beat+1;
        generation = gen;
        beat = heartbeat;
        last = ms;
        const uint64_t token = pair ? (uint64_t(gen) << 32) | uint32_t(ms) : 0;
        __atomic_store_n(&request,token,__ATOMIC_RELEASE);
    }

    bool current(uint64_t ms, uint32_t gen) const {
        const auto token = __atomic_load_n(&request,__ATOMIC_ACQUIRE);
        return token && uint32_t(token >> 32) == gen && uint32_t(ms)-uint32_t(token) <= 150;
    }

    // The key thread alone consumes requests. Leave the live heartbeat
    // visible for revalidation after the read and on the cooling thread.
    uint64_t older = 0, previous = 0, consumed = 0, first = 0;
    uint32_t firstGeneration = 0;
    bool take(uint64_t ms, uint64_t sample, uint32_t &gen, bool tail = false) {
        const uint64_t token = __atomic_load_n(&request,__ATOMIC_ACQUIRE);
        const uint64_t stamp = sample >> 16;
        const unsigned mv = unsigned(sample & 0xffff);
        if (!token || token == consumed || uint32_t(ms)-uint32_t(token)>150 || !stamp || ms < stamp ||
            ms-stamp < 250 || ms-stamp > 6500 || mv <= 3600 || mv > 4650 ||
            (previous && (ms <= previous || ms-previous < 250))) return false;
        if (older && ms-older < 5500) return false;
        if (tail && (sample != first || firstGeneration != uint32_t(token >> 32))) return false;
        consumed = token;
        first = 0;
        older = previous;
        previous = ms;
        gen = uint32_t(token >> 32);
        return true;
    }

    // Only a valid extra read during touch can open a second read in
    // the animation. Bind every extra read to its own controller deadline.
    // An old extra read must never look like a regular sample during an update.
    uint64_t periodic = 0, extra = 0, expires = 0;
    uint32_t observer = 0;
    void measured(uint64_t sample, uint32_t gen, uint64_t deadlineNs, bool tail) {
        if (!deadlineNs) {
            __atomic_store_n(&periodic,sample,__ATOMIC_RELEASE);
            return;
        }
        const unsigned mv = unsigned(sample & 0xffff);
        if (!tail && mv > 3600 && mv <= 4650) {
            first = sample;
            firstGeneration = gen;
        }
        __atomic_store_n(&extra,0ull,__ATOMIC_RELEASE);
        __atomic_store_n(&observer,gen,__ATOMIC_RELEASE);
        __atomic_store_n(&expires,deadlineNs,__ATOMIC_RELEASE);
        __atomic_store_n(&extra,sample,__ATOMIC_RELEASE);
    }
    bool mayStart(uint64_t sample, uint32_t gen, int peak, uint64_t ns) const {
        if (!sample) return false;
        if (sample == __atomic_load_n(&periodic,__ATOMIC_ACQUIRE)) return true;
        return sample == __atomic_load_n(&extra,__ATOMIC_ACQUIRE) &&
            gen == __atomic_load_n(&observer,__ATOMIC_ACQUIRE) &&
            peak >= 450 && peak < 550 && ns < __atomic_load_n(&expires,__ATOMIC_ACQUIRE) &&
            current(ns/1000000,gen) && sample == __atomic_load_n(&extra,__ATOMIC_ACQUIRE);
    }
};

// Only a writer collision permits one more bounded read. A coherent
// negative result (including disconnect or fault) is final.
template<class Result, class Read, class Pause>
inline Result sampleOnceMore(Result publishing, Read read, Pause pause, unsigned &retries)
{
    const Result first = read();
    if (first != publishing || !pause()) return first;
    ++retries;
    return read();
}

struct Policy {
    unsigned hot = 0;
    uint64_t last = 0, stopped = 0;
    bool running = false, broken = false;

    // The GPU worker reads only this permanent fault latch. All remaining
    // policy state belongs to the serialized cooling thread.
    bool failed() const { return __atomic_load_n(&broken, __ATOMIC_ACQUIRE); }

    bool poll(uint64_t ms, int peak, unsigned mv, bool valid) {
        const bool gap = last && (ms <= last || ms - last > 8500);
        last = ms;
        if (failed() || !valid || !ms || gap || peak <= 0 || peak >= 650 || mv <= 3600 || mv > 4650) {
            hot = 0;
            if (running) stopped = ms;
            return running = false;
        }
        if (running) {
            if (peak <= 420) {
                running = false;
                hot = 0;
                stopped = ms;
            }
            return running;
        }
        if (peak < 450 || (stopped && (ms < stopped || ms - stopped < 20000))) {
            hot = 0;
            return false;
        }
        if (hot < 2) ++hot;
        return running = hot == 2;
    }

    void fail() {
        running = false;
        __atomic_store_n(&broken, true, __ATOMIC_RELEASE);
        hot = 0;
    }
};
}
