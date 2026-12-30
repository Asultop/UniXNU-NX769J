// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <assert.h>
#include <stdio.h>
#define NX769J_POWER_HOST_TEST 1
#include "../drivers/Nx769jPowerAdapter.cpp"
#include "../keys/Nx769jCoolingOwner.h"

struct Cooling {
    unsigned failure, samples = 0;
    bool running = false;
    bool touch(nx_rail_sense::Sample &s) const {
        s = {155,0x9104,3200,0x8007};
        if (failure == 1) ++s.identity;
        if (failure == 2) --s.setting;
        if (failure == 3) s.control = 7;
        return true;
    }
    bool supply(unsigned &mv, nx769j_scpq::Snapshot &p) {
        ++samples;
        mv = failure == 4 ? 3600 : 3786;
        p.state = 0x87; p.usb = 0x29; p.dc = 4; p.path = 0xe2;
        p.plug = 0x20; p.usbinRt = 17; p.command = 1; p.batifRt = 0;
        if (failure == 5) p.batifRt = 2;
        if (failure == 6) p.usbinRt = 0;
        if (failure == 7) p.usbinRt = 19;
        if (failure >= 12) p.state = 0x1983;
        if (failure == 13) p.usbinRt = 19;
        if (failure == 14) mv = 3600;
        if (failure == 15) p.batifRt = 2;
        if (failure == 16) p.usbinRt = nx769j_scpq::Unknown;
        if (failure == 17 || failure == 19) { p.plug = 0; p.usbinRt = 0; p.usb = 0; }
        if (failure == 19) p.state = 0x87;
        if (failure == 18) p.path = 0xea;
        return failure != 8 || samples < 4;
    }
    bool owned() const { return running; }
    bool start(uint64_t) { running = true; return failure != 9; }
    bool stop(uint64_t) { running = false; return true; }
};

struct Fake {
    nx769j_power_snapshot s{};
    unsigned claims = 0, releases = 0;
    int claimResult = 1, releaseResult = 1, status = 1;
    bool ack = true;
    void reset() {
        *this = {};
        s.version = 1;
        s.rail_count = 2;
        s.battery_valid = s.external_valid = 1;
        s.charge_state = NX_CHARGE_CHARGING;
        s.current_ma = 500;
        s.rails[0] = {1,3200,3200,1,1};
        s.rails[1] = {2,1800,1800,1,1};
    }
    static int snapshot(void *p, nx769j_power_snapshot *out) {
        Fake &f = *static_cast<Fake *>(p);
        *out = f.s;
        return f.status;
    }
    static int claim(void *p, uint64_t deadline) {
        Fake &f = *static_cast<Fake *>(p);
        assert(deadline == 100);
        ++f.claims;
        if (f.ack) f.s.owner = NX_POWER_XNU;
        return f.claimResult;
    }
    static int release(void *p, uint64_t deadline) {
        Fake &f = *static_cast<Fake *>(p);
        assert(deadline == 120);
        ++f.releases;
        if (f.releaseResult == 1) {
            f.s = {};
            f.s.version = 1;
            f.s.owner = NX_POWER_RELEASED;
        }
        return f.releaseResult;
    }
};

int main() {
    Fake f;
    nx769j_power_backend b{&f,Fake::snapshot,Fake::claim,Fake::release};
    nx769j_power_state s{};
    const auto &ops = nx769j_driver_ops_power;
    auto step = [&](unsigned n) { return ops.advance(nullptr,n,100); };
    auto stop = [&]() { return ops.quiesce(nullptr,s.next,120); };
    auto setup = [&]() {
        f.reset();
        assert(nx769j_power_adapter_initialize(&s,&b));
        assert(!nx769j_power_adapter_initialize(&s,&b));
        assert(!step(NX_DRIVER_READY));
    };
    auto probe = [&]() {
        setup();
        assert(step(NX_DRIVER_PROBE) && !step(NX_DRIVER_PROBE));
    };
    probe();
    assert(step(NX_DRIVER_POWER) && f.claims == 1);
    assert(!step(NX_DRIVER_SERVICE) && step(NX_DRIVER_PROTOCOL));
    f.s.current_ma = 420;
    assert(step(NX_DRIVER_SERVICE));
    f.s.current_ma = 412;
    assert(step(NX_DRIVER_READY) && !step(NX_DRIVER_READY));
    assert(s.snapshot.current_ma == 412);
    assert(stop() && stop() && f.releases == 1 && s.snapshot.owner == NX_POWER_RELEASED);

    setup();
    f.s.owner = NX_POWER_ADSP;
    assert(!step(NX_DRIVER_PROBE) && stop() && !f.releases);
    setup();
    f.s.rails[1].id = 1;
    assert(!step(NX_DRIVER_PROBE) && stop() && !f.releases);
    for (unsigned i=0; i<9; ++i) {
        probe();
        if (i==0) f.status = -1;
        if (i==1) f.claimResult = -1;
        if (i==2) f.ack = false;
        if (i==3) f.s.rails[1].readback_mv = 1799;
        if (i==4) f.s.rail_count = 1;
        if (i==5) f.s.rails[0].id = 9;
        if (i==6) f.s.rails[0].requested_mv = f.s.rails[0].readback_mv = 2800;
        if (i==7) f.s.rails[1].valid = 2;
        if (i==8) f.s.current_ma = 0;
        assert(!step(NX_DRIVER_POWER) && !step(NX_DRIVER_POWER) && f.claims == 1);
        f.status = 1;
        assert(stop() && f.releases == 1);
    }
    probe();
    assert(step(NX_DRIVER_POWER) && step(NX_DRIVER_PROTOCOL) && step(NX_DRIVER_SERVICE));
    f.s.owner = NX_POWER_CHARGER;
    assert(!step(NX_DRIVER_READY));
    f.releaseResult = 0;
    assert(!stop() && !stop() && f.releases == 1 && !s.retired);
    assert(!nx769j_power_adapter_initialize(&s,&b));
    f.s = {};
    f.s.version = 1;
    f.s.owner = NX_POWER_RELEASED;
    assert(stop() && f.releases == 1);
    for (unsigned fault = 0; fault <= 18; ++fault) {
        nx769j_power::Drv2 drv{};
        drv.touchAddress = fault == 10 ? 0 : 0x41600;
        if (fault == 11) assert(drv.acquire(nx769j_power::Drv2::Adsp));
        Cooling c{fault};
        nx_cooling::Owner<Cooling> owner(c,drv);
        auto backend = owner.backend();
        assert(nx769j_power_adapter_initialize(&s,&backend));
        bool ok = step(NX_DRIVER_PROBE) && step(NX_DRIVER_POWER) && step(NX_DRIVER_PROTOCOL) &&
            step(NX_DRIVER_SERVICE) && step(NX_DRIVER_READY);
        assert(ok == (fault == 0));
        if (ok) {
            assert(c.samples == 5 && c.running && s.snapshot.owner == NX_POWER_XNU);
            assert(s.snapshot.charge_state == NX_CHARGE_NOT_CHARGING && !s.snapshot.current_ma);
        }
        assert(stop() && !c.running && s.retired);
        assert(owner.awaitingInput() == (fault == 12));
        if (owner.awaitingInput()) {
            assert(!s.attempted && c.samples == 1);
            assert(owner.beginRetry() && !owner.beginRetry());
            c.failure = 0;
            assert(nx769j_power_adapter_initialize(&s,&backend));
            assert(step(NX_DRIVER_PROBE) && !owner.awaitingInput());
            assert(step(NX_DRIVER_POWER) && step(NX_DRIVER_PROTOCOL) &&
                   step(NX_DRIVER_SERVICE) && step(NX_DRIVER_READY));
            assert(c.running && c.samples == 6 && stop() && !c.running);
        }
        assert(drv.owner == (fault == 11 ? nx769j_power::Drv2::Adsp : nx769j_power::Drv2::Free));
    }
    // Disconnect at each fresh observation in the delayed path.
    for (unsigned lost = 0; lost < 5; ++lost) {
        nx769j_power::Drv2 drv{};
        drv.touchAddress = 0x41600;
        Cooling c{12};
        nx_cooling::Owner<Cooling> owner(c, drv);
        auto backend = owner.backend();
        assert(!owner.beginRetry() && nx769j_power_adapter_initialize(&s, &backend));
        assert(!step(NX_DRIVER_PROBE) && stop() && owner.beginRetry());
        assert(nx769j_power_adapter_initialize(&s, &backend));
        const unsigned stages[] = {NX_DRIVER_PROBE, NX_DRIVER_POWER, NX_DRIVER_PROTOCOL,
                                   NX_DRIVER_SERVICE, NX_DRIVER_READY};
        for (unsigned i = 0; i <= lost; ++i) {
            c.failure = i == lost ? 19 : 0;
            assert(step(stages[i]) == (i != lost));
        }
        assert(!owner.awaitingInput() && stop() && !c.running);
    }
    puts("PASS power claim, live readback, lost owner, partial claim and late release");
}
