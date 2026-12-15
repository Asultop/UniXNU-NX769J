// SPDX-License-Identifier: BSD-2-Clause-Patent
// RAM-only register file. No SMMU mapping, device or platform calls.
#include "../GmuHandoff.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

using namespace nx_gpu::gmu;
using Result = HandoffResult;

namespace {
alignas(PageBytes) PrivateImage image;
uint8_t bytes[FirmwareBytes];
const Firmware fw = {bytes, sizeof(bytes)};
uint64_t regs[0x40000 / 4];
uint64_t physical(const void *p) {
    const auto offset = reinterpret_cast<uintptr_t>(p) - reinterpret_cast<uintptr_t>(&image);
    assert(offset < 149 * 4096 && !(offset & 4095));
    return 0xb00000000ull + ((offset / 4096 * 43 + 9) % 149) * 0x5000;
}
void prepare() {
    assert(stage(fw, image.backing, StageBytes, image.staged) == Status::Ok);
    assert(stageTcm(fw, image.staged, image.tcm) == Status::Ok);
    for (size_t i = 0; i < 143; ++i) image.pages[i] = physical(image.backing + i * 4096);
    for (size_t i = 0; i < 6; ++i) image.tables[i] = physical(image.words + i * 512);
    assert(buildTables(image.staged, image.frames(), image.words, TableBytes) == Status::Ok);
    assert(bindRuntime(fw, image, physical) == Status::Ok);
}

struct Bus {
    Handoff owner;
    // Deliberately reserve a non-first slot and bank, as a software owner can.
    Lease grant = {42, 5, 0, 17, 7, 7};
    bool supply = true, stopped = true, exclusive = true, timeout = false;
    unsigned reads = 0, writes = 0, delays = 0, polls = 0, fences = 0;
    unsigned fail = 0, revoke = 0, losePower = 0, failRead = 0;
    enum Fault { Dropped, Posted, Foreign, SilentDrop } fault = Dropped;
    ggp_report power = {};
    struct Store { unsigned offset; uint64_t value; } log[16] = {};
    Bus() {
        assert(owner.empty() && !owner.takePrivate() && owner.hold(image) && !owner.hold(image));
        memset(regs, 0, sizeof(regs));
        for (unsigned i = 0; i < 24; ++i) regs[0xc00 / 4 + i] = 0x20000;
        power.stage = GGP_OBSERVED;
        power.valid_fields = 0x1f7f;
        power.cfg = power.memnoc = 3;
        power.dvm = power.smmu_clock = 1;
        power.cx = 0xf822f800;
        power.cx_hw = 0xa800010a;
        power.scr0 = 0x2f0406;
        power.id0 = 0x4c017e18;
        power.id1 = 0x40000016;
        power.id2 = 0x5511;
    }
    unsigned cb() const { return 0x20000 + 0x1000 * grant.bank; }
    uint64_t &at(unsigned off) { return regs[(cb() + off) / 4]; }
    static Bus &get(void *p) { return *static_cast<Bus *>(p); }
    bool store(unsigned off, uint64_t v, bool wide) {
        assert(!owner.takePrivate() && supply && exclusive && stopped && writes < 16);
        assert(off < 0x40000 && !(off & 3));
        if (wide) assert(off == cb() + 0x20 || off == cb() + 0x28);
        else assert(off == 0x1000 + 4 * grant.bank || off == 0x1800 + 4 * grant.bank ||
                    off == cb() + 4 || off == cb() + 0x10 || off == cb() + 0x30 ||
                    off == cb() + 0x38 || off == cb() + 0x610 || off == cb() + 0x7f0);
        log[writes++] = {off, v};
        if (revoke == writes) ++grant.generation;
        if (losePower == writes) supply = false;
        if (fail == writes && (fault == Dropped || fault == SilentDrop)) return fault == SilentDrop;
        if (off == cb() + 0x7f0) {
            assert(v == 0xffffffff && log[writes - 2].offset == cb() + 0x610);
            polls = timeout ? 101 : 2;
        } else if (off == cb() + 0x610) {
            assert(v == grant.asid && at(0) == 0);
        } else {
            regs[off / 4] = (fail == writes && fault == Foreign) ? 0x98765000 : v;
        }
        return writes != fail;
    }
    ContextIo io() {
        return {this,
            [](void *p, const Lease &l, const PrivateImage &im) {
                Bus &b = get(p);
                const auto &g = b.grant;
                assert(!b.owner.takePrivate());
                return b.exclusive && &im == &image && l.generation == g.generation && l.sid == g.sid &&
                       l.mask == g.mask && l.slot == g.slot && l.bank == g.bank && l.asid == g.asid;
            },
            [](void *p, ggp_report &s) { s = get(p).power; return get(p).supply; },
            [](void *p) { return get(p).stopped; },
            [](void *p, uint32_t off, uint32_t &v) {
                Bus &b = get(p);
                assert(off < 0x40000 && !(off & 3) && off != b.cb() + 0x20 && off != b.cb() + 0x28);
                if (++b.reads == b.failRead) return false;
                v = uint32_t(regs[off / 4]);
                if (off == b.cb() + 0x7f4 && b.polls) { v = 1; --b.polls; }
                return true;
            },
            [](void *p, uint32_t off, uint64_t &v) {
                Bus &b = get(p);
                assert(off == b.cb() + 0x20 || off == b.cb() + 0x28);
                if (++b.reads == b.failRead) return false;
                v = regs[off / 4];
                return true;
            },
            [](void *p, uint32_t off, uint32_t v) { return get(p).store(off, v, false); },
            [](void *p, uint32_t off, uint64_t v) { return get(p).store(off, v, true); },
            [](void *p) { ++get(p).fences; },
            [](void *p, unsigned us) { assert(us == 10); ++get(p).delays; }};
    }
    Result install() { return owner.install(fw, physical, grant, io()); }
    void refused() {
        assert(install() == Result::Refused && !writes && !fences);
        assert(owner.takePrivate() == &image && !owner.takePrivate());
    }
    void retained(unsigned count) {
        assert(!owner.takePrivate() && !owner.empty() && !owner.hold(image));
        assert(owner.retire() == Result::Retained && install() == Result::Retained);
        assert(writes == count && fences >= writes && !owner.takePrivate());
    }
};

void noLease() {
    Bus b;
    assert(b.owner.retire() == Result::Refused);
    assert(b.owner.install(fw, physical, b.grant, {}) == Result::Refused);
    auto reject = [&](Lease l) {
        auto check = [](const void *) -> uint64_t { assert(false); return 0; };
        assert(b.owner.install(fw, check, l, b.io()) == Result::Refused && !b.reads && !b.writes);
    };
    for (unsigned i = 0; i < 8; ++i) {
        const Lease saved = b.grant;
        if (i == 0) b.grant.generation = 0;
        if (i == 1) b.grant.sid = 2;
        if (i == 2) b.grant.mask = 1;
        if (i == 3) b.grant.slot = 24;
        if (i == 4) b.grant.bank = b.grant.asid = 0;
        if (i == 5) b.grant.bank = b.grant.asid = 1;
        if (i == 6) b.grant.bank = b.grant.asid = 22;
        if (i == 7) b.grant.asid = 0x750;
        reject(b.grant);
        b.grant = saved;
    }
    Lease stale = b.grant;
    --stale.generation;
    reject(stale);
    b.exclusive = false; reject(b.grant); b.exclusive = true;
    b.stopped = false; reject(b.grant); b.stopped = true;
    b.supply = false; reject(b.grant); b.supply = true;
    b.power.fault = 1; reject(b.grant); b.power.fault = 0;
    b.power.smmu_clock = 0; reject(b.grant);
    assert(b.owner.takePrivate() == &image);
    puts("PASS no owner, stale generation, contested SID/bank/ASID and closed gates");
}

void coldChecks() {
    { Bus b; regs[0x85c / 4] = 0x80010004; b.refused(); } // Masked SID 5 alias.
    { Bus b; regs[0x800 / 4] = 5; b.refused(); } // Invalid but retained.
    { Bus b; regs[0xc24 / 4] = 0x307; b.refused(); }
    { Bus b; regs[0x35000 / 4] = 1; b.refused(); }
    { Bus b; b.at(0x20) = physical(image.words); b.refused(); }
    { Bus b; b.at(0x28) = uint64_t(7) << 48; b.refused(); }
    { Bus b; b.at(4) = 1; b.refused(); }
    { Bus b; b.at(0x58) = 2; b.refused(); }
    { Bus b; b.at(0x7f4) = 1; b.refused(); }
    { Bus b; b.failRead = 141; b.refused(); }
    { Bus b; image.tables[0] ^= 4096; b.refused(); image.tables[0] ^= 4096; }
    { Bus b; image.words[0] ^= 4; b.refused(); image.words[0] ^= 4; }
    { Bus b; image.backing[0] ^= 1; b.refused(); image.backing[0] ^= 1; }
    { Bus b; image.runtime.ttbr0Base ^= 4096; b.refused(); image.runtime.ttbr0Base ^= 4096; }
    { Bus b; image.runtime.log.value ^= 1; b.refused(); image.runtime.log.value ^= 1; }
    { Bus b; image.runtime.performance.words[49] ^= 1; b.refused(); image.runtime.performance.words[49] ^= 1; }
    { Bus b; image.runtime.acd.words[2] ^= 1; b.refused(); image.runtime.acd.words[2] ^= 1; }
    { Bus b; image.runtime.lowest.performance ^= 1; b.refused(); image.runtime.lowest.performance ^= 1; }
    Bus b;
    unsigned n = 0;
    assert(!b.owner.verify(fw, [&](const void *p) -> uint64_t {
        assert(!b.owner.takePrivate());
        return ++n == 149 ? 0 : physical(p);
    }));
    assert(n == 149 && b.owner.verify(fw, physical) && b.owner.takePrivate() == &image);
    puts("PASS masked and retained streams, busy banks, stale root, image and boot words");
}

void roundTrip(unsigned bank) {
    Bus b;
    b.grant.bank = b.grant.asid = bank;
    assert(b.install() == Result::Installed && !b.owner.takePrivate());
    assert(b.install() == Result::Refused && !b.owner.takePrivate());
    assert(b.writes == 10 && b.delays == 2 && b.fences == 11);
    const uint64_t tag = uint64_t(bank) << 48;
    assert(b.at(0) == 0 && b.at(4) == 0x32b && regs[0x1000 / 4 + bank] == 0x1f300);
    assert(regs[0x1800 / 4 + bank] == 1 && b.at(0x10) == 0x38011 && b.at(0x30) == 0x80802019);
    assert(b.at(0x38) == 0xff44 && !b.at(0x3c) && b.at(0x28) == tag);
    assert(b.at(0x20) == (tag | physical(image.words)) && b.log[7].offset == b.cb() + 0x20);
    assert(b.owner.retire() == Result::Retired && !b.at(0x20) && !b.at(0x28));
    assert(b.writes == 14 && b.delays == 4 && b.fences == 16);
    assert(b.log[10].offset == b.cb() + 0x20 && b.log[11].offset == b.cb() + 0x28);
    assert(b.owner.takePrivate() == &image && !b.owner.takePrivate());
}

void failures() {
    for (unsigned i = 1; i <= 8; ++i) {
        const Bus::Fault faults[] = {Bus::Dropped, Bus::Posted, Bus::SilentDrop};
        for (auto f : faults) {
            Bus b;
            b.fail = i; b.fault = f;
            assert(b.install() == Result::RolledBack && !b.at(0x20) && !b.at(0x28));
            assert(b.owner.takePrivate() == &image);
        }
    }
    for (unsigned i = 1; i <= 14; ++i) {
        for (unsigned mode = 0; mode < 3; ++mode) {
            Bus b;
            if (mode == 0) b.losePower = i;
            if (mode == 1) b.revoke = i;
            if (mode == 2) { b.fault = Bus::Foreign; b.fail = i; }
            auto result = b.install();
            if (i > 10) { assert(result == Result::Installed); result = b.owner.retire(); }
            assert(result == Result::Retained);
            b.retained(i);
        }
    }
    { Bus b; b.timeout = true; assert(b.install() == Result::Retained && b.delays == 99); b.retained(10); }
    for (unsigned i = 0; i < 7; ++i) {
        Bus b;
        assert(b.install() == Result::Installed);
        if (i == 0) b.at(0x20) ^= 4096;
        if (i == 1) b.at(0x58) = 1;
        if (i == 2) b.stopped = false;
        if (i == 3) regs[0x800 / 4] = 0x80000005;
        if (i == 4) b.failRead = b.reads + 1;
        if (i == 5) b.power.scr0 ^= 1;
        if (i == 6) b.timeout = true;
        assert(b.owner.retire() == Result::Retained);
        b.retained(i == 6 ? 14 : 10);
    }
    puts("PASS 24 confirmed rollbacks, 42 store-boundary faults, retirement drift and bounded sync");
}
} // namespace

int main(int argc, char **argv) {
    if (argc == 1) { noLease(); return 0; }
    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file && fread(bytes, 1, sizeof(bytes), file) == sizeof(bytes));
    assert(fgetc(file) == EOF && !ferror(file) && fclose(file) == 0);
    prepare();
    coldChecks();
    roundTrip(2); roundTrip(7); roundTrip(21);
    puts("PASS disabled CB2/7/21, 36-bit TTBRs, ASID invalidation and verified retirement");
    failures();
    return 0;
}
