// SPDX-License-Identifier: BSD-2-Clause-Patent
// Reuse the TCS2 model above. Only the PMIC and delays are modeled here.
static struct {
    nx769j::CameraGrant grant{};
    nx769j::CameraOwner owner{};
    uint32_t ldoAddr[3]{0x40400, 0x40500, 0x40600};
    uint32_t arcAddr[5]{}, arcNom[5]{};
    bool fault = false;
    unsigned held = 0;
} gCam;
static unsigned millivolts[] = {1800, 1104, 880, 1200};
static bool enabled[] = {false, false, false, true};
static bool unstable, noReady, wrongType, shortRead;
static unsigned passes, delays;
static Bus tcs;
static void IODelay(unsigned us) { assert(us == 100); ++delays; }
static unsigned nx769j_spmi_window(unsigned ppid, unsigned reg, uint8_t *data, unsigned n) {
    const unsigned i = ppid == 0xc44 ? 0 : ppid == 0xc40 ? 1 : ppid == 0x8c2 ? 2 : 3;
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
    assert(o.ready(false) && !o.ready(true));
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
    assert(o.gccBusy == 16 && o.pinsBusy == 0x221 && !o.ready(false));
    gcc[4] = 0x80000000;
    pins[9][0] = 0x1800;
    pins[5][1] = 0;
    pins[0][0] = 4;
    cold();
    assert(o.ready(true) && !setVrmLdo(0, true) && !tcs.writes);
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
}
