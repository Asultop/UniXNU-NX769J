// SPDX-License-Identifier: BSD-2-Clause-Patent
// clang -c package/QcomRpmh.c -o "$TMPDIR/rpmh.o"
// clang++ -std=c++17 -Wall -Wextra -Werror package/camera/tests/CameraPower.cpp "$TMPDIR/rpmh.o" -o "$TMPDIR/camera-power"
// GCC on the host spells the optional provider attribute "weak".
#if defined(__GNUC__) && !defined(__clang__)
#define weak_import weak
#endif
#include "../PadPlatformLock.h"
#include "../Nx769jCameraOwner.h"
#if defined(__GNUC__) && !defined(__clang__)
#undef weak_import
#endif
#include <array>
#include <cassert>
#include <cstdio>

namespace nx769j_power { Drv2 appsDrv2{}; }
using nx769j_power::appsDrv2;
using nx769j_power::Drv2;
static bool allowLock = true, locked;
extern "C" bool sm8650_apps_smmu_lock() {
    assert(!locked);
    return locked = allowLock;
}
extern "C" void sm8650_apps_smmu_unlock() {
    assert(locked);
    locked = false;
}

struct Bus {
    static constexpr unsigned tcs = 0xd00, slot = tcs + 2 * 672, ctl = slot + 0x24;
    std::array<unsigned, 0x1800 / 4> words{};
    unsigned writes = 0, delays = 0, triggers = 0, clears = 0;
    enum Fault { None, Timeout, Partial, Foreign, Lost, Dropped, BadRestore } fault = None;
    unsigned &at(unsigned offset) { return words.at(offset / 4); }
    Bus() {
        at(0) = 0x30200;
        for (unsigned i = 0; i < 3; ++i) at(tcs + i * 672 + 0x28) = 1;
        at(tcs) = 0x83;
        at(ctl) = 1u << 16;
        at(slot + 0x20) = 0xe;
        for (unsigned i : {0x34, 0x38, 0x3c, 0x4c, 0x50, 0x54}) at(slot + i) = 0x12340000 | i;
    }
    unsigned read(unsigned offset) { return at(offset); }
    void write(unsigned offset, unsigned value) {
        assert(locked && appsDrv2.owned(Drv2::Camera));
        assert(offset == tcs || offset == tcs + 8 || (offset >= slot + 0x20 && offset <= slot + 0x54));
        ++writes;
        if (offset == tcs + 8) {
            assert(triggers && value == 4 && at(tcs + 4) == 4 && !at(ctl) && !at(ctl + 8));
            ++clears;
            at(tcs + 4) = 0;
            return;
        }
        if (fault == Dropped && offset == slot + 0x4c) return;
        if (fault == BadRestore && clears && offset == slot + 0x38) return;
        at(offset) = value;
        if (offset != ctl || !(value & (1u << 24))) return;
        assert(at(slot + 0x20) == 3 && at(slot + 0x2c) == 3 && at(tcs) == 0x87);
        assert(at(slot + 0x34) == 0x10108 && at(slot + 0x4c) == 0x10108);
        ++triggers;
        if (fault == Lost) assert(appsDrv2.release(Drv2::Camera));
        if (fault == Timeout) return;
        at(tcs + 4) = fault == Foreign ? 5 : 4;
        at(slot + 0x40) = 0x10100;
        at(slot + 0x58) = fault == Partial ? 0x100 : 0x10101;
    }
    void delay() { ++delays; }
};

static bool issue(Bus &bus) {
    nx769j::CameraVotes<Bus> votes{bus};
    const bool ok = votes.issue({0x40400, 0x40404}, {1800, 1});
    assert(!locked);
    return ok;
}

static void checkVotes() {
    Bus bus;
    const auto initial = bus.words;
    allowLock = false;
    assert(!issue(bus) && !bus.writes && appsDrv2.owned(Drv2::Free));
    allowLock = true;
    for (auto owner : {Drv2::Touch, Drv2::Adsp, Drv2::Wcn, Drv2::Camera}) {
        assert(appsDrv2.acquire(owner));
        assert(!issue(bus) && !bus.writes && appsDrv2.owned(owner));
        assert(appsDrv2.release(owner));
    }
    assert(appsDrv2.acquire(Drv2::Adsp));
    { PadPlatformGuard guard(PadPlatformResource::AppsSmmu); assert(guard && locked); }
    assert(!locked && appsDrv2.release(Drv2::Adsp));
    for (unsigned offset : {0u, Bus::tcs, Bus::tcs + 4, Bus::ctl, Bus::ctl - 4,
                            Bus::tcs + 0x28, Bus::tcs + 672 + 0x2c, Bus::ctl + 8}) {
        bus.at(offset) = ~0u;
        assert(!issue(bus) && !bus.writes && appsDrv2.owned(Drv2::Free));
        bus.words = initial;
    }
    assert(issue(bus) && appsDrv2.owned(Drv2::Free));
    assert(bus.triggers == 1 && bus.clears == 1 && !bus.delays);
    // Status words are supplied by hardware and never restored by software.
    bus.at(Bus::slot + 0x40) = bus.at(Bus::slot + 0x58) = 0;
    assert(bus.words == initial);
    for (auto f : {Bus::Timeout, Bus::Partial, Bus::Foreign, Bus::Lost, Bus::Dropped, Bus::BadRestore}) {
        Bus failed;
        failed.fault = f;
        assert(!issue(failed));
        if (f == Bus::Timeout || f == Bus::Partial) assert(failed.delays == 2000);
        if (f == Bus::Dropped) assert(!failed.triggers);
        if (f != Bus::BadRestore) assert(!failed.clears);
        if (f == Bus::Lost) assert(appsDrv2.owned(Drv2::Free));
        else {
            assert(appsDrv2.owned(Drv2::Camera) && !appsDrv2.acquire(Drv2::Wcn));
            assert(appsDrv2.release(Drv2::Camera)); // reset the fixture
        }
    }
}

static void checkGrant() {
    const uint32_t ldo[] = {0x40400, 0x40500, 0x40600};
    const uint32_t addresses[5]{}, floors[5]{};
    nx769j::CameraGrant grant{};
    auto ready = [&](bool capture) { return grant.ready(addresses, floors, ldo, capture); };
    assert(!ready(false));
    grant.owned = [](const uint32_t *, const uint32_t *, bool) { return true; };
    assert(!ready(false));
    grant.prior[0] = {ldo[0], 1800, 0};
    grant.prior[1] = {ldo[1], 1104, 0};
    assert(ready(false) && !ready(true));
    grant.prior[2] = {ldo[2], 880, 0};
    assert(ready(true));
    for (auto bad : {0x40404u, 0x40408u, 0x4040cu, 0x40500u, 0x140400u}) {
        const uint32_t wrong[] = {bad, ldo[1], ldo[2]};
        grant.prior[0].address = bad;
        assert(!grant.ready(addresses, floors, wrong, true));
    }
    grant.prior[0].address = ldo[0];
    assert(!grant.ready(addresses, floors, nullptr, true));
    grant.prior[2].mv = 913;
    assert(!ready(true));
    grant.prior[0].enabled = 1;
    assert(!ready(false));
    grant.prior[0] = {ldo[1], 1800, 0};
    assert(!ready(false));
}

static void checkRoutes() {
    uint32_t smr[] = {0x80000800, 0x80000820};
    uint32_t s2cr[] = {0x10000, 0x10000};
    auto read = [&](unsigned offset) {
        assert((offset & 0x3ff) < 8);
        return (offset < 0xc00 ? smr : s2cr)[(offset & 0x3ff) / 4];
    };
    assert(nx769j::ifeRoutes(2, read) == 3);
    assert(nx769j::ifeRoutes(129, read) == 0);
    assert(nx769j::ifeRoutes(1, read) == 1);
    s2cr[1] = 3;
    assert(nx769j::ifeRoutes(2, read) == 0);
    s2cr[1] = 0x10000;
    smr[0] = 0x80200800;
    assert(nx769j::ifeRoutes(1, read) == 3);
    assert(nx769j::ifeRoutes(2, read) == 0);
    smr[0] = 0x80600800;
    assert(nx769j::ifeRoutes(1, read) == 0);
}

#ifdef CAMERA_RUNTIME
#include "CameraOwner.inc"
#endif

int main() {
    checkVotes();
    checkGrant();
    checkRoutes();
#ifdef CAMERA_RUNTIME
    checkOwner();
#endif
    std::puts("Camera DRV2 transactions, power handoff and IFE route checks passed");
}
