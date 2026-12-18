// SPDX-License-Identifier: BSD-2-Clause-Patent
// A private host page and register fixture. Dsm.inc replaces only native
// register bindings and the secure-monitor instruction.
#include "../../firmware/charger/owner/NxMpssRecord.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <initializer_list>

namespace {
constexpr uint64_t Epoch = 0x10000002aull, Low = NX_MPSS_HEAP_LIMIT - 0x5000, Page = Low + 0x4000;
alignas(4096) uint32_t memory[0x6000 / 4];
uint32_t *const page = memory + 0x4000 / 4;
NX_MPSS_RECORD record;
enum Fault {
    Good, NoGrant, NotHlos, Active, Unsupported, InfoFault, Busy, Interrupted, Resume,
    Revoke, Stale, Damage, Denied, Unknown, ReclaimDenied, ReclaimUnknown,
    RollbackDenied, RollbackUnknown, Transient
};
struct Fixture {
    Fault fault;
    unsigned fail, info, count, retries, sleeps, attest;
    char trace[16];
    bool revoked;
} f;
unsigned cases;

bool owns(void *ctx, uint64_t epoch) {
    assert(ctx == &f && epoch == Epoch);
    if (f.fault == Transient && f.count == 1 && ++f.retries == 2) return false;
    return f.fault != NoGrant && !f.revoked;
}
bool initial(void *ctx, uint64_t epoch) {
    assert(owns(ctx, epoch) && !f.attest++ && !f.info && !f.count);
    return f.fault != NotHlos;
}
bool quiesced(void *ctx, uint64_t epoch) {
    assert(ctx == &f && epoch == Epoch && !f.revoked);
    return f.fault != Active;
}
void IOSleep(unsigned delay) {
    assert(delay == 30 && (f.fault == Busy || f.fault == Resume));
    ++f.sleeps;
}

void simulate(uint64_t &x0, uint64_t &x1, uint64_t x2, uint64_t x3, uint64_t x4,
              uint64_t x5, uint64_t &x6, uint64_t x7) {
    assert(f.attest == 1 && owns(&f, Epoch) && quiesced(&f, Epoch) && !x7);
    if (!f.info) {
        assert(x0 == 0x42000601 && x1 == 1 && x2 == 0x02000c16 && !(x3 | x4 | x5 | x6));
        ++f.info;
        x0 = f.fault == InfoFault ? 2 : 0;
        x1 = f.fault != Unsupported;
        return;
    }
    bool resume = (f.fault == Resume && f.retries == 1) || (f.fault == Interrupted && f.retries);
    assert(x0 == (resume ? 1 : 0x42000c16) && x1 == 0x1117 && x2 == Page + 64 &&
           x3 == 16 && x4 == Page && x5 == Page + 192 && x6 == (resume ? 0x102030405ull : 0));
    unsigned id = page[16] == 0x86b00000 ? 0 : page[16] == 0x8b400000 ? 1 : 2;
    const uint64_t physical[] = {0x86b00000, 0x8b400000, 0x84800000};
    const uint64_t bytes[] = {0x4900000, 0x800000, 0x200000};
    const bool give = page[0] == 3;
    uint64_t expected[32]{};
    expected[0] = give ? 3 : 15;
    expected[8] = physical[id];
    expected[9] = bytes[id];
    expected[16] = (6ull << 32) | (give ? 15 : 3);
    expected[24] = 4;
    expected[25] = Page + 128;
    expected[26] = 24;
    assert(!memcmp(page, expected, sizeof(expected)));
    if (f.fault == Interrupted || (f.fault == Resume && !f.retries)) {
        ++f.retries;
        x0 = 1;
        x6 = 0x102030405ull;
        return;
    }
    if (f.fault == Busy || (f.fault == Resume && f.retries == 1)) {
        ++f.retries;
        x0 = uint64_t(-12);
        return;
    }
    assert(f.count < sizeof(f.trace) - 1);
    f.trace[f.count++] = char((give ? '1' : 'a') + id);
    x0 = x1 = 0;
    if (f.count == 3 && (f.fault == RollbackDenied || f.fault == RollbackUnknown)) x1 = 1;
    if (f.count == f.fail) {
        if (f.fault == Denied || f.fault == ReclaimDenied || f.fault == RollbackDenied) x1 = 1;
        if (f.fault == Unknown || f.fault == ReclaimUnknown || f.fault == RollbackUnknown) x0 = 2;
        if (f.fault == Damage) page[17] ^= 1;
        if (f.fault == Stale) record.Generation += 1ull << 32;
        if (f.fault == Revoke) f.revoked = true;
    }
}
} // namespace

#include "Dsm.inc"

namespace {
using namespace nx_mpss;
DsmGrant reset(Fault fault, unsigned fail = 0) {
    ++cases;
    f = {};
    f.fault = fault;
    f.fail = fail;
    memset(memory, 0x5a, sizeof(memory));
    record = {NX_MPSS_TAG, 0, 0, 0, 0};
    assert(NxMpssPublish(&record, Epoch, Low, NX_MPSS_REGIONS));
    return {&f, Epoch, Low, Page, page, owns, initial, quiesced};
}
void guard() {
    for (unsigned i = 0; i < sizeof(memory) / 4; ++i)
        if (i < 4096 || i >= 4096 + (f.count || f.retries ? 64 : 0))
            assert(memory[i] == 0x5a5a5a5a);
}
void invalid(unsigned index) {
    auto g = reset(Good);
    switch (index) {
    case 0: g.generation = 0; break;
    case 1: g.generation ^= 1ull << 32; break;
    case 2: g.metadata -= 4096; g.physical -= 4096; break;
    case 3: g.physical = Low; break;
    case 4: g.physical += 4096; break;
    case 5: g.physical += 1ull << 32; break;
    case 6: g.page = nullptr; break;
    case 7: ++g.page; break;
    case 8: g.owns = nullptr; break;
    case 9: g.initialHlos = nullptr; break;
    case 10: g.quiesced = nullptr; break;
    case 11: record.Mask ^= 1; break;
    case 12: record.Tag ^= 1; break;
    case 13: record.Published = 0; break;
    case 14: record.Metadata = g.metadata = Low + 4096; g.physical += 4096; break;
    case 15: record.Metadata = g.metadata = 0x8bc00000; g.physical = g.metadata + 0x4000; break;
    default: assert(false);
    }
    Dsm d;
    assert(!d.assign(g, record) && !d.pinned() && !d.uncertain() && d.reclaim());
    assert(!f.info && !f.count && !f.attest);
    guard();
}
void test(Fault fault, unsigned fail, const char *trace, unsigned mask, bool uncertain) {
    auto grant = reset(fault, fail);
    Dsm d;
    const bool assigned = fault == Good || fault == Resume ||
                          fault == ReclaimDenied || fault == ReclaimUnknown;
    assert(d.assign(grant, record) == assigned);
    if (assigned) assert(d.mask() == 7 && d.pinned() && !d.uncertain() && !strcmp(f.trace, "123"));
    assert(!d.assign(grant, record));
    const bool clean = !mask && !uncertain;
    assert(d.reclaim() == clean && d.reclaim() == clean && !d.assign(grant, record));
    assert(d.mask() == mask && d.uncertain() == uncertain && d.pinned() == !clean);
    assert(!strcmp(f.trace, trace));
    if (fault == Busy) assert(f.sleeps == 3 && f.retries == 4);
    if (fault == Interrupted) assert(!f.sleeps && f.retries == 128);
    if (fault == Resume) assert(f.sleeps == 1 && f.retries == 2);
    if (fault == Active || fault == NoGrant || fault == NotHlos) assert(!f.info);
    else assert(f.info == 1);
    guard();
}
} // namespace

int main() {
    for (unsigned i = 0; i < 16; ++i) invalid(i);
    test(Good, 0, "123cba", 0, false);
    test(Resume, 0, "123cba", 0, false);
    for (Fault fault : {NoGrant, NotHlos, Active, Unsupported}) test(fault, 0, "", 0, false);
    for (Fault fault : {InfoFault, Busy, Interrupted}) test(fault, 0, "", 0, true);
    test(Denied, 1, "1", 0, false);
    test(Denied, 2, "12a", 0, false);
    test(Denied, 3, "123ba", 0, false);
    test(RollbackDenied, 4, "123b", 3, false);
    test(RollbackUnknown, 5, "123ba", 1, true);
    test(Transient, 0, "1", 1, false);
    test(Unknown, 1, "1", 0, true);
    test(Unknown, 2, "12", 1, true);
    test(Unknown, 3, "123", 3, true);
    for (Fault fault : {Revoke, Stale, Damage}) test(fault, 2, "12", 1, true);
    for (Fault fault : {ReclaimDenied, ReclaimUnknown}) {
        test(fault, 4, "123c", 7, fault == ReclaimUnknown);
        test(fault, 5, "123cb", 3, fault == ReclaimUnknown);
        test(fault, 6, "123cba", 1, fault == ReclaimUnknown);
    }
    printf("PASS: DSM/QLink SCM, %u cases\n", cases);
}
