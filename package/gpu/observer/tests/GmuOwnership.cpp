// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../GmuOwnership.h"
#include <cassert>
#include <initializer_list>
using namespace nx_gpu::ownership;

int main() {
    ggp_report s = {};
    s.stage = GGP_OBSERVED; s.valid_fields = 0x1f7f;
    s.scr0 = 0x2f0406; s.id0 = 0x4c017e18; s.id1 = 0x40000016; s.id2 = 0x5511;
    Report r = {};
    unsigned possible = 0;
    for (uint32_t i = 0; i < 0x40000; ++i) possible += allowed(i);
    assert(possible == 70 && !allowed(UINT32_MAX));
    Snapshot data = {};
    for (auto &route : data.route) route = FaultRoute;
    unsigned reads, checks, failRead = 0, failReady = 0, change = 0;
    auto run = [&]() {
        reads = checks = 0;
        auto read = [&](uint32_t off, uint32_t &value) {
            assert(allowed(off));
            if (++reads == failRead) return false;
            value = off >= Context ? data.control[(off - Context) / Stride] :
                    off >= Route ? data.route[(off - Route) / 4] : data.smr[(off - Smr) / 4];
            if (reads == change) value ^= 1;
            return true;
        };
        auto ready = [&]() { return ++checks != failReady; };
        return inspect(s, read, ready, r);
    };
    assert(run() == Status::Idle && r.slot == 0 && r.bank == 2 && r.reads == 140 && checks == 5);
    for (unsigned i = 1; i <= 140; ++i) {
        failRead = i;
        assert(run() == Status::Read && reads == i && r.slot == None && r.bank == None);
    }
    failRead = 0;
    for (unsigned i = 71; i <= 140; ++i) {
        change = i;
        assert(run() == Status::Changed && reads == i && r.bank == None);
    }
    change = 0;
    for (unsigned i = 1; i <= 5; ++i) {
        failReady = i;
        assert(run() == Status::Unavailable && checks == i && r.slot == None);
    }
    failReady = 0;
    for (uint32_t *field : {&s.scr0, &s.id0, &s.id1, &s.id2, &s.fault, &s.valid_fields}) {
        *field ^= 1;
        assert(run() == Status::Geometry && !reads && !checks);
        *field ^= 1;
    }
    data.smr[23] = 0x80010004;
    assert(run() == Status::Busy && r.valid == (1u << 23) && r.matches == r.valid && r.slot == None);
    data.smr[23] = 0x80000004;
    assert(run() == Status::Busy && !r.matches);
    data.smr[23] = 0;
    data.route[8] = 2;
    assert(run() == Status::Busy && r.nonfault == 256 && r.bank == None);
    data.route[8] = FaultRoute;
    data.control[21] = 1;
    assert(run() == Status::Busy && r.active == 1u << 21);
    data.control[21] = UINT32_MAX;
    assert(run() == Status::Read && r.reads == 70);
    data.control[21] = 0; data.control[2] = 0x1000; data.smr[0] = 1;
    assert(run() == Status::Idle && r.slot == 1 && r.bank == 3);
    for (auto &v : data.control) v = 2;
    assert(run() == Status::Busy && r.slot == None && r.bank == None);
}
