// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Tsens.h"
#include <cassert>
#include <cstdio>

using namespace nx769j_tsens;

int main()
{
    assert(decode(0) == Missing && decode(0xffffffff) == Missing && decode(Valid | 0xfff) == -1);
    assert(decode(Valid | 0xe70) == -400 && decode(Valid | 0xe6f) == Missing);
    assert(decode(Valid | 1500) == 1500 && decode(Valid | 1501) == Missing);
    assert(decode(Valid | (1u << 18) | 362) == 362);
    constexpr unsigned starts[] = {0x10b0, 0xcc, 0x10a4, 0xb4, 0x20a4};
    constexpr unsigned sizes[] = {2, 4, 3, 6, 8};
    for (unsigned id = 0; id < Groups; ++id) {
        unsigned reads = 0, retries = 0;
        auto status = [&](unsigned offset) {
            assert(offset == starts[id] + 4 * reads);
            return Valid | (500 - reads++);
        };
        assert(hottest(id, status, retries) == 500);
        assert(reads == sizes[id] && retries == 0);
    }
    unsigned count = 0, retries = 0;
    auto transient = [&](unsigned) { return ++count < 3 ? 0u : Valid | 550u; };
    assert(hottest(0, transient, retries) == 550 && retries == 2 && count == 4);
    auto partial = [](unsigned offset) { return offset == 0x10b0 ? Valid | 330u : 0u; };
    assert(hottest(0, partial, retries) == Missing && retries == 4);
    assert(hottest(Groups, partial, retries) == Missing && retries == 4);
    Limit a{};
    assert(a.update(18, 300) == 17);
    assert(a.update(18, 700) == 17 && a.update(18, 700) == 16);
    for (int i = 0; i < 20; ++i) a.update(18, 720);
    assert(a.row == 10);
    assert(a.update(18, 760) == 10 && a.update(18, 760) == 8 && a.update(18, 820) == 4);
    Limit trip{};
    assert(trip.update(18, 300) == 17);
    assert(trip.update(18, PolicyTrip) == 17);
    assert(trip.update(18, PolicyTrip) == 13);
    assert(trip.update(18, PeakTrip) == 0);
    ThermalStop guard{};
    constexpr uint64_t dt = 100000000;
    assert(!guard.update(899,true,false,dt));
    assert(!guard.update(849,true,false,dt) && guard.active);
    assert(!guard.update(829,true,false,dt) && !guard.active);
    assert(guard.update(900,true,false,dt));
    guard = {};
    for (int n=0; n<10; ++n) assert(!guard.update(850,true,false,dt));
    assert(guard.update(850,true,false,dt));
    guard = {};
    assert(!guard.update(850,true,false,dt));
    assert(guard.update(Missing,false,false,dt));
    guard = {};
    assert(guard.update(850,true,true,dt));
    assert(a.update(18, 1050) == 0);
    for (int i = 0; i < 7; ++i) assert(a.update(18, 659) == 0);
    assert(a.update(18, 660) == 0);
    for (int i = 0; i < 8; ++i) a.update(18, 659);
    assert(a.row == 1 && a.update(18, Missing) == 0);
    for (unsigned rows = 1; rows <= 40; ++rows) {
        Limit b{};
        assert(b.update(rows, Missing) == 0 && b.update(rows, 350) == 0);
        for (unsigned n = 0; n < 400; ++n) assert(b.update(rows, 400) < rows);
        assert(b.row == rows - 1);
        for (unsigned n = 0; n < 400; ++n) assert(b.update(rows, 750) < rows);
        for (unsigned n = 0; n < 40; ++n) assert(b.update(rows, 800) < rows);
        assert(b.row == 0);
    }
    std::puts("PASS SM8650 TSENS groups, retries, limits and recovery");
}
