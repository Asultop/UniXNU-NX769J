// SPDX-License-Identifier: BSD-2-Clause-Patent
// Reuse the TCS2 model above. No hardware access in this fixture.
#include "../Nx769jSensor.h"
struct Window { unsigned cfg=0, io=0, writes=0; bool dropLatch=false; };
static unsigned rd(const Window &w, unsigned at) {
    assert(at==0 || at==4 || at==0x1014);
    return at==4 ? w.io : w.cfg;
}
static void wr(Window &w, unsigned at, unsigned v) {
    assert(at==0 || at==4);
    ++w.writes;
    if (at==0) w.cfg=v;
    else if (!w.dropLatch) w.io=(w.io & 1u) | (v & 2u); // sampled input is read-only
}
static void upd(Window &w, unsigned at, unsigned mask, unsigned v) {
    wr(w,at,(rd(w,at)&~mask)|(v&mask));
}
static bool cciQuiescent() { return true; }
static bool cbcrEnable(Window &, unsigned, bool) { return true; }
static void IOSleep(unsigned) {}
static constexpr unsigned kCamMclk2Cbcr=2, kCamMclk4Cbcr=4;
static uint32_t gStarted;
static bool ownerLive, captureAllowed, revokeOnPhy, revokeOnProxy;
static struct {
    nx769j::CameraGrant grant{};
    nx769j::CameraOwner owner{};
    uint32_t ldoAddr[3]{0x40400, 0x40500, 0x40600};
    uint32_t arcAddr[5]{}, arcNom[5]{};
    bool fault = false;
    unsigned held = 0;
    unsigned pll2Mode = 0x80000001u;
    Window gpio[12]{}, camcc{}, csiphy1{}, csiphy4{};
} gCam;
static unsigned millivolts[] = {1800, 1104, 880, 1200};
static bool enabled[] = {false, false, false, true};
static bool unstable, noReady, wrongType, shortRead;
static unsigned passes, delays;
static Bus tcs;
static void IODelay(unsigned us) { assert(us == 100); ++delays; }
static unsigned nx769j_spmi_window(unsigned ppid, unsigned reg, uint8_t *data, unsigned n) {
    const unsigned i = ppid == 0xc44 ? 0 : ppid == 0xc40 ? 1 : ppid == 0x8c2 ? 2 : 3;
    if ((revokeOnPhy && i==2) || (revokeOnProxy && i==3)) ownerLive=false;
    assert(i != 3 || ppid == 0x8c3);
    if (shortRead) return n - 1;
    switch (reg) {
        case 4: *data = wrongType ? 5 : 4; break;
        case 8: *data = enabled[i] && !noReady ? 128 : 0; break;
        case 0x40:
            assert(n == 2);
            data[0] = uint8_t(millivolts[i] + (unstable && (++passes & 1)));
            data[1] = uint8_t(millivolts[i] >> 8);
            break;
        case 0x46: *data = enabled[i] ? 128 : 0; break;
        default: assert(false);
    }
    return n;
}
struct CameraRsc {
    unsigned read(unsigned at) { return tcs.read(at); }
    void delay() { tcs.delay(); }
    void write(unsigned at, unsigned value) {
        tcs.write(at, value);
        if (at != Bus::ctl || !(value & (1u << 24))) return;
        for (unsigned cmd : {Bus::slot + 0x38, Bus::slot + 0x50}) {
            const unsigned addr = tcs.at(cmd), i = (addr - 0x40400) >> 8;
            assert(i < 3 && (addr & 255) <= 4);
            if (addr & 4) enabled[i] = tcs.at(cmd + 4);
            else millivolts[i] = tcs.at(cmd + 4);
        }
    }
};
#include "CameraRuntime.inc"

static void checkAdmission() {
    constexpr unsigned both=nx769j::CameraOwner::kResetPins;
    auto reset = [&]() {
        gCam={};
        gStarted=0;
        tcs=Bus{};
        ownerLive=captureAllowed=true;
        revokeOnPhy=revokeOnProxy=noReady=false;
        gCam.gpio[5]=gCam.gpio[9]={0x801,3,0};
        gCam.owner.supplies(nx769j_spmi_window);
        gCam.owner.cold([](unsigned i){return i<2 ? 1u : 0x80000000u;},
            [](unsigned i,unsigned off){return rd(gCam.gpio[i],off);});
        assert(gCam.owner.supplyMask==15 && gCam.owner.resetClaimable==both);
    };
    nx769j::CameraGrant handoff{};
    handoff.owned=[](const uint32_t *,const uint32_t *,bool capture) {
        return ownerLive && (!capture || captureAllowed);
    };
    handoff.prior[0]={0x40400,1800,0}; handoff.prior[1]={0x40500,1104,0};
    reset();
    assert(!authorizeCameraResets(false) && !gCam.owner.resetAuthorized && !gCam.grant.owned);
    assert(!nx769j_camera_grant({}) && nx769j_camera_grant(handoff));
    assert(!nx769j_camera_grant(handoff));
    ownerLive=false;
    assert(!authorizeCameraResets(false) && !gCam.owner.resetAuthorized);
    ownerLive=true;
    assert(authorizeCameraResets(false) && gCam.owner.resetAuthorized==both);
    assert(!authorizeCameraResets(true) && !gCam.owner.resetAuthorized);
    assert(!tcs.writes && !gCam.gpio[5].writes && !gCam.gpio[9].writes);
    handoff.prior[2]={0x40600,880,0};
    auto capture = [&] {
        reset();
        assert(nx769j_camera_grant(handoff));
        captureAllowed=false;
        assert(!authorizeCameraResets(true) && !gCam.owner.resetAuthorized);
        captureAllowed=true;
        assert(authorizeCameraResets(true) && cameraOwned(true));
    };
    capture();
    auto &rear=gCam.gpio[5];
    rear.cfg ^= 0x1000; // eGPIO changed since inspection
    assert(!setGpioOut(5,false) && !rear.writes);
    rear.cfg ^= 0x1000;
    rear.io ^= 2;
    assert(!setGpioOut(5,false) && !rear.writes);
    for (bool back : {false,true}) {
        capture();
        auto &pin=gCam.gpio[back?5:9];
        allowLock=false; // capture power rejected after reset went low
        assert(!powerSensor(back,true,true));
        allowLock=true;
        assert(pin.writes && pin.cfg==0x801 && pin.io==3 && !gCam.owner.resetHeld && !tcs.writes);
        capture();
        gCam.csiphy1.cfg=1;
        assert(!powerSensor(back,true,true) && tcs.triggers==2 && !gCam.held && !enabled[2]);
        assert(pin.cfg==0x801 && pin.io==3 && !gCam.owner.resetHeld);
    }
    capture();
    assert(setGpioOut(5,false));
    rear.cfg &= ~0x1000u;
    const auto lostWrites=rear.writes;
    assert(!setGpioOut(5,true) && !restoreSensorReset(5,true));
    assert(gCam.fault && gCam.owner.resetHeld && rear.writes==lostWrites);
    capture();
    assert(setGpioOut(5,false));
    rear.dropLatch=true;
    assert(!restoreSensorReset(5,true) && gCam.owner.resetHeld && (rear.cfg&0x1000));
    rear.dropLatch=false;
    assert(restoreSensorReset(5,true) && !gCam.owner.resetHeld && rear.cfg==0x801 && rear.io==3);
    capture();
    revokeOnProxy=true;
    assert(!powerSensor(true,true,true) && !tcs.writes && !rear.writes && !gCam.owner.resetHeld);
    capture();
    revokeOnPhy=true; // lose authorization while sampling the prior PMIC setpoint
    assert(!powerSensor(true,true,true) && !tcs.writes && gCam.fault && gCam.owner.resetHeld);
    assert((rear.cfg&0x1800)==0x1800 && !(rear.io&2));
    capture();
    tcs.fault=Bus::Timeout;
    assert(!powerSensor(true,true,true) && gCam.fault && gCam.owner.resetHeld);
    assert(appsDrv2.owned(Drv2::Camera) && !(rear.io&2));
}

static void checkOwner() {
    uint32_t db[64]{};
    db[1] = 0x0c0330db;
    db[2] = 5;
    db[3] = (1u << 16) | 48;
    db[36] = 0x314d4d;
    db[40] = 0x5002c;
    db[41] = 8;
    db[48] = 2350000;
    db[49] = (4u << 16) | 64;
    constexpr char name[9] = "MM1";
    assert(nx769j::cameraResource(db, name, 3, 0x5002c));
    assert(!nx769j::cameraResource(db, name, 4, 0x5002c));
    db[49] ^= 1;
    assert(!nx769j::cameraResource(db, name, 3, 0x5002c));
    db[49] ^= 1;
    db[3] += 1u << 16;
    db[42] = db[36];
    db[46] = db[40];
    db[47] = db[41];
    assert(!nx769j::cameraResource(db, name, 3, 0x5002c));
    constexpr char vio[9] = "ldom5";
    db[2] = 4;
    db[3] = (1u << 16) | 48;
    db[36] = 0x6d6f646c;
    db[37] = 0x35;
    db[41] = 0;
    for (unsigned off : {0u, 4u, 8u, 12u}) {
        db[40] = 0x40400u + off;
        assert(nx769j::cameraResource(db, vio, 5, db[40]) == (off == 0));
    }
    auto &o = gCam.owner;
    auto sample = [&]() { o.supplies(nx769j_spmi_window); };
    for (bool *flag : {&shortRead, &wrongType, &unstable}) {
        *flag = true;
        sample();
        assert(!o.supplyMask && !o.ready(false));
        *flag = false;
    }
    enabled[3] = false;
    sample();
    assert(o.supplyMask == 7 && !o.ready(false) && !o.ready(true));
    enabled[3] = true;
    enabled[1] = true;
    sample();
    assert(!o.ready(false) && o.supplyMask == 13);
    enabled[1] = false;
    sample();
    unsigned gcc[6] = {1, 1, 0x80000000, 0x80000000, 0x80000000, 0x80000000};
    unsigned pins[12][2]{};
    auto cold = [&]() {
        o.cold([&](unsigned i) { return gcc[i]; },
               [&](unsigned i, unsigned at) { return pins[i][at / 4]; });
    };
    gcc[4] = 1;
    pins[9][0] = 0x800;
    pins[5][0] = 0x200;
    pins[5][1] = 2;
    pins[0][0] = 8;
    cold();
    assert(o.gccBusy == 16 && o.pinsBusy == 0x1 && o.resetClaimable == 0x220 && !o.ready(false));
    gcc[4] = 0x80000000;
    pins[9][0] = 0x1800;
    pins[5][1] = 0;
    pins[0][0] = 4;
    cold();
    assert(o.pinsBusy == 0 && o.resetClaimable == 0x220 && !o.ready(false));
    assert(o.authorizeResets(1u << nx769j::CameraOwner::kRearResetPin));
    assert(!o.ready(false));
    assert(o.authorizeResets(1u << nx769j::CameraOwner::kFrontResetPin));
    assert(o.ready(true) && !setVrmLdo(0, true) && !tcs.writes);

    // GPIO3/GPIO7 may be high reset outputs. Taking APPS eGPIO ownership is
    // temporary and must restore the exact cfg/io pair.
    pins[5][0] = 0x801;
    pins[5][1] = 2;
    pins[9][0] = 0x801;
    pins[9][1] = 2;
    cold();
    assert(!o.resetAuthorized && o.authorizeResets());
    auto pinRead = [&](unsigned i, unsigned at) { return pins[i][at / 4]; };
    auto pinWrite = [&](unsigned i, unsigned at, unsigned value) {
        pins[i][at / 4] = value;
        return true;
    };
    assert(o.acquireReset(nx769j::CameraOwner::kRearResetPin,
                          [&](unsigned at) { return pinRead(5, at); },
                          [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    assert(pins[5][0] == 0x1801 && o.resetClaimed(nx769j::CameraOwner::kRearResetPin));
    assert(o.releaseReset(nx769j::CameraOwner::kRearResetPin,
                          [&](unsigned at) { return pinRead(5, at); },
                          [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    assert(pins[5][0] == 0x801 && pins[5][1] == 2 &&
           !o.resetClaimed(nx769j::CameraOwner::kRearResetPin));

    // Alternate functions, eGPIO bit 12 without bit 11, or a pin changed after
    // inspection remain fail-closed.
    pins[5][0] = 0x806;
    pins[9][0] = 0x1000;
    cold();
    assert((o.pinsBusy & 0x220) == 0x220);
    assert(!o.acquireReset(nx769j::CameraOwner::kRearResetPin,
                           [&](unsigned at) { return pinRead(5, at); },
                           [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    pins[5][0] = 0x800;
    pins[9][0] = 0x1800;
    cold();
    assert((o.resetClaimable & 0x220) == 0x220);
    assert(!o.resetAuthorized && o.authorizeResets());
    pins[5][0] = 0x804;
    assert(!o.acquireReset(nx769j::CameraOwner::kRearResetPin,
                           [&](unsigned at) { return pinRead(5, at); },
                           [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    pins[5][0] = 0x800;
    assert(o.acquireReset(nx769j::CameraOwner::kRearResetPin,
                           [&](unsigned at) { return pinRead(5, at); },
                           [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    assert(o.releaseReset(nx769j::CameraOwner::kRearResetPin,
                          [&](unsigned at) { return pinRead(5, at); },
                          [&](unsigned at, unsigned value) { return pinWrite(5, at, value); }));
    pins[5][0] = 0x801;
    pins[5][1] = 2;
    cold();
    assert(!o.resetAuthorized && o.authorizeResets());
    unsigned failWrites = 1;
    assert(!o.acquireReset(nx769j::CameraOwner::kRearResetPin,
                           [&](unsigned at) { return pinRead(5, at); },
                           [&](unsigned at, unsigned value) {
                               if (failWrites && at == 0) {
                                   --failWrites;
                                   return false;
                               }
                               return pinWrite(5, at, value);
                           }));
    assert(pins[5][0] == 0x801 && pins[5][1] == 2 &&
           !o.resetClaimed(nx769j::CameraOwner::kRearResetPin));
    assert(o.ready(true));
    gCam.grant.owned = [](const uint32_t *, const uint32_t *, bool) { return true; };
    assert(!setVrmLdo(0, true) && !tcs.writes);
    gCam.grant.exclusiveFixed = [](const uint32_t *) { return false; };
    assert(!setVrmLdo(0, true) && !tcs.writes);
    gCam.grant.exclusiveFixed = [](const uint32_t *a) { return a[0] == 0x40400 && a[1] == 0x40500; };
    assert(!setVrmLdo(2, true) && !tcs.writes);
    gCam.grant.prior[0] = {0x40400, 1800, 0};
    assert(!setVrmLdo(0, true) && !tcs.writes);
    gCam.grant.prior[0] = {};
    gCam.grant.prior[2] = {0x40600, 880, 0};
    for (unsigned i : {0u, 1u, 2u}) {
        assert(setVrmLdo(i, true) && enabled[i] && gCam.held == (1u << i));
        assert(!setVrmLdo(i, true));
        assert(setVrmLdo(i, false) && !enabled[i] && !gCam.held);
    }
    assert(millivolts[0] == 1800 && millivolts[1] == 1104 && millivolts[2] == 880);
    for (unsigned previous : {880u, 888u, 896u, 904u, 912u}) {
        for (unsigned programmed : {880u, 888u, 896u, 904u, 912u}) {
            gCam.grant.prior[2].mv = previous;
            millivolts[2] = programmed;
            assert(setVrmLdo(2, true));
            assert(millivolts[2] == (previous > programmed ? previous : programmed));
            assert(setVrmLdo(2, false) && millivolts[2] == previous && !enabled[2]);
        }
    }
    gCam.grant.prior[2].mv = 880;
    for (unsigned invalid : {0u, 879u, 913u}) {
        millivolts[2] = invalid;
        assert(!setVrmLdo(2, true) && !enabled[2] && !gCam.held);
    }
    assert(tcs.triggers == 56);
    millivolts[2] = 880;
    noReady = true;
    assert(!setVrmLdo(2, true) && gCam.fault && !gCam.held && delays == 20);
    assert(!enabled[2] && millivolts[2] == 880 && tcs.triggers == 58 && !locked);
    assert(nx769j::cameraMm1 == 0x60000001 && nx769j::cameraMm0 == (0x60000000 | (851 << 14) | 1702));
    checkAdmission();
}
