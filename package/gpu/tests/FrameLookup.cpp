// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host setup + lookup microbenchmark. No mapping walks or cache operations.
#include "../FrameLookup.h"
#include "../FrameProbe.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <random>
#include <type_traits>

namespace {
using namespace nx769j_frame;
struct Entry { uint64_t vm_handle; uint32_t lo, pages; uint8_t access; uint64_t tag; };
struct Batch { unsigned count; Entry entries[160]; uint64_t keys[128]; };
static_assert(sizeof(Entry) == 32);
Batch data[32];
volatile uint64_t sink;

template<class Index>
__attribute__((noinline)) uint64_t visit(const Batch &m, unsigned tracked, unsigned probes) {
    Index idx(m, tracked);
    uint64_t result = 0;
    for (unsigned j = 0; j < probes; ++j) {
        const uint64_t key = m.keys[j];
        unsigned i;
        if constexpr (!std::is_same_v<Index, ManifestIndex>) i = idx.first(key, m);
        else i = idx.first(key);
        for (; i < m.count; i = idx.next(i)) {
            const auto &e = m.entries[i];
            if (e.vm_handle == key) result += (i + 1ull) * e.pages + e.tag;
        }
    }
    return result;
}
}

template<class Candidate>
void run() {
    std::mt19937_64 rng(769);
    using Clock = std::chrono::steady_clock;
    using Shape = std::array<unsigned,4>;
    printf("entries,tracked,probes,colliding,frame07_ns,%s_ns,wins_of_11\n",
           std::is_same_v<Candidate, FrameProbe> ? "frame09" : "frame08");
    for (auto shape : {Shape{5,8,8,0}, {8,8,8,0}, {32,32,0,0}, {32,32,2,0},
                       {32,32,32,0}, {80,64,4,0}, {160,128,128,0}, {160,128,1,0}, {160,128,128,1}}) {
        const unsigned n = shape[0], t = shape[1], p = shape[2];
        for (auto &m : data) {
            m.count = n;
            auto collision = [](uint64_t k) {
                const uint64_t h = (k << 16) | (k << 32);
                assert(ManifestIndex::bucket(h) == 0 && FrameProbe::bucket(h) == 0);
                return h;
            };
            for (unsigned i = 0; i < n; ++i)
                m.entries[i] = {shape[3] ? collision(i+1) : rng(),0,unsigned(i+1),1,rng()};
            for (unsigned i = 0; i < p; ++i)
                m.keys[i] = i & 1 ? (shape[3] ? collision(n+i+1) : rng()) : m.entries[rng()%n].vm_handle;
            assert(visit<Candidate>(m,t,p) == visit<ManifestIndex>(m,t,p));
        }
        const unsigned loops = std::max(1000u, 4000000u / (n * std::max(p,1u)));
        auto measure = [&](auto fn) {
            uint64_t sum = 0;
            const auto start = Clock::now();
            for (unsigned i = 0; i < loops; ++i) sum += fn(data[i%32],t,p);
            sink = sum;
            return std::chrono::duration<double,std::nano>(Clock::now()-start).count()/loops;
        };
        std::array<double,11> a{}, b{};
        unsigned wins = 0;
        measure(visit<Candidate>);
        measure(visit<ManifestIndex>);
        for (unsigned j = 0; j < a.size(); ++j) {
            if (j & 1) a[j] = measure(visit<ManifestIndex>);
            b[j] = measure(visit<Candidate>);
            if (!(j & 1)) a[j] = measure(visit<ManifestIndex>);
            wins += b[j] < a[j];
        }
        std::sort(a.begin(),a.end());
        std::sort(b.begin(),b.end());
        printf("%u,%u,%u,%u,%.2f,%.2f,%u\n",n,t,p,shape[3],a[5],b[5],wins);
    }
}

int main(int argc, char **argv) {
    if (argc == 1) run<FrameLookup>();
    else if (argc == 2 && !__builtin_strcmp(argv[1], "--frame09")) run<FrameProbe>();
    else return 2;
}
