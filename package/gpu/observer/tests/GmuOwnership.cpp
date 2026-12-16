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
    assert(r.retainedSmr == 1 && r.retainedCb == 4);
    // RAM47: Busy with no valid stream, nonfault route or enabled bank.
    // Distinguish exhausted stream slots from retained disabled banks.
    for (auto &v : data.control) v = 2;
    data.control[0] = data.control[1] = 0x100;
    assert(run() == Status::Busy && r.slot == None && r.bank == None);
    assert(!r.valid && !r.nonfault && !r.active && r.retainedCb == 0x3ffffc);
    assert(r.cbAll == 2 && r.cbAny == 2 && r.smrAll == 0 && r.smrAny == 1);
    for (unsigned i = 2; i < Banks; ++i) data.control[i] = 0x2102 | (i << 16);
    assert(run() == Status::Busy && r.reads == 140 && r.bank == None);
    for (unsigned i = 2; i < Banks; ++i) assert(r.controls[i-2] == data.control[i]);
    for (auto &v : data.control) v = 2;
    data.control[2] = 0;
    for (auto &v : data.smr) v = 4;
    data.smr[23] = 6;
    assert(run() == Status::Busy && r.slot == None && r.bank == None);
    assert(r.retainedSmr == 0xffffff && r.smrAll == 4 && r.smrAny == 6);
    assert(r.retainedCb == 0x3ffff8 && !r.cbAll && r.cbAny == 2);
    change = 140;
    assert(run() == Status::Changed && !r.retainedSmr && !r.retainedCb);
    for (auto value : r.controls) assert(!value);
    assert(!r.smrAny && !r.smrAll && !r.cbAny && !r.cbAll);
}
