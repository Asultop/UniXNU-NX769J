// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jWcnPower.h"
#include "../QcomRpmh.h"
#include "../battery/adsp/Drv2.h"
#include <cassert>
#include <cerrno>
#include <cstring>
#include <thread>
#include <vector>

namespace nx769j_power { Drv2 appsDrv2{}; }

namespace {
using namespace nx_radio;
constexpr unsigned bt = SHENG_WCN_BLUETOOTH, wlan = SHENG_WCN_WLAN;
const char *keys[] = {"ldob15", "ldoc3", "ldok6", "smpc1", "smpc3", "smpc6", "smpc2", "smpi4"};
constexpr unsigned uv[] = {1800000, 1200000, 1800000, 1316000, 916000, 1864000, 976000, 940000};
alignas(uint32_t) uint8_t db[CmdDbSize];
void word(unsigned at, uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) db[at + i] = uint8_t(value >> (8 * i));
}

struct Model {
    unsigned active = 0, failTake = 8, failDrop = 8;
    int denied = 0;
    std::vector<int> changes;
    unsigned index(const RadioSupply &rail, uint32_t address) {
        unsigned i = (address - 0x41000) / 0x100;
        assert(i < 8 && address == 0x41000 + i * 0x100);
        assert(std::strcmp(keys[i], rail.key) == 0 && uv[i] == rail.microvolts);
        return i;
    }
};
int check(void *ctx, unsigned radio, unsigned held) {
    auto &m = *static_cast<Model *>(ctx);
    assert(radio <= bt && held == m.active);
    return m.denied;
}
int take(void *ctx, const RadioSupply &rail, uint32_t address) {
    auto &m = *static_cast<Model *>(ctx);
    unsigned i = m.index(rail, address);
    assert(!(m.active & (1u << i)));
    if (m.failTake == i) return EIO;
    m.active |= 1u << i;
    m.changes.push_back(int(i + 1));
    return 0;
}
int drop(void *ctx, const RadioSupply &rail, uint32_t address) {
    auto &m = *static_cast<Model *>(ctx);
    unsigned i = m.index(rail, address);
    assert(m.active & (1u << i));
    if (m.failDrop == i) return ETIMEDOUT;
    m.active &= ~(1u << i);
    m.changes.push_back(-int(i + 1));
    return 0;
}

using nx769j_power::appsDrv2;
using nx769j_power::Drv2;
struct Rsc {
    static constexpr unsigned irq = 0xd00, pending = 0xd04, clear = 0xd08;
    static constexpr unsigned wait = 0xfc0, control = 0xfc4, enable = 0xfcc;
    static constexpr unsigned msg = 0xfd4, other = 0xfec;
    unsigned words[0x10000 / 4]{};
    unsigned &reg(unsigned off) {
        assert(!(off & 3) && off < 0x10000);
        return words[off / 4];
    }
    unsigned accesses = 0, writes = 0, delays = 0, failAt = 0;
    bool granted = true, ready = false, lose = false, badIrq = false, stuckIrq = false;
    bool session{}, accepted{true}, releaseOk{true}, loseSession{}, requireSession{}, link{};
    unsigned claims{}, releases{};
    unsigned mv[8] = {1800, 1200, 1776, 1316, 976, 1856, 852, 852};
    unsigned on[8] = {1, 1, 0, 1, 0, 0, 0, 0};
    std::vector<int> actions;
    Rsc() {
        reg(0) = 0x30200;
        reg(irq) = 0x85;
        for (unsigned slot = 0; slot < 3; ++slot) reg(0xd28 + slot * 0x2a0) = 1;
        reg(wait) = 0x10;
        reg(control) = 0x10000;
        for (unsigned off : {msg, other})
            for (unsigned i = 0; i < 12; i += 4) reg(off + i) = off + i;
    }
    void restored() {
        assert(appsDrv2.owned(Drv2::Free) && reg(irq) == 0x85 && !reg(pending));
        assert(!reg(enable) && reg(wait) == 0x10 && reg(control) == 0x10000);
        for (unsigned off : {msg, other})
            for (unsigned i = 0; i < 12; i += 4) assert(reg(off + i) == off + i);
    }
    static Rsc &access(void *ctx) {
        auto &r = *static_cast<Rsc *>(ctx);
        assert(r.granted && appsDrv2.owned(Drv2::Wcn));
        if (r.requireSession) assert(r.session);
        ++r.accesses;
        return r;
    }
    static uint32_t read(void *ctx, unsigned off) {
        Rsc &r = access(ctx);
        if (off == irq && r.badIrq && r.reg(control) == 0x10000 && r.reg(enable)) return ~0u;
        return r.reg(off);
    }
    static void delay(void *ctx, unsigned us) {
        assert(us == 10);
        ++access(ctx).delays;
    }
    static void write(void *ctx, unsigned off, uint32_t value) {
        Rsc &r = access(ctx);
        ++r.writes;
        if (off == clear) {
            assert(value == 2 && r.reg(pending) == 2 && !r.reg(enable) && !r.reg(wait));
            if (!r.stuckIrq) r.reg(pending) = 0;
            return;
        }
        assert(off == irq || off == wait || off == control || off == enable ||
               (off >= msg && off <= msg + 8) || (off >= other && off <= other + 8));
        r.reg(off) = value;
        if (off != control || !(value & 0x1000000)) return;
        assert(value == 0x1010000 && r.reg(irq) == 0x87 && !r.reg(pending));
        assert(r.reg(wait) == 3 && r.reg(enable) == 3);
        assert(r.reg(msg) == 0x10108 && r.reg(other) == 0x10108);
        const unsigned a = r.reg(msg + 4), b = r.reg(other + 4);
        const bool take = a < b;
        unsigned i = (a - 0x43000) / 0x100;
        assert(i < 8 && i != 0 && i != 1 && i != 3);
        assert(a == 0x43000 + 0x100 * i + (take ? 0 : 4));
        assert(b == 0x43000 + 0x100 * i + (take ? 4 : 0));
        assert(r.on[i] != unsigned(take));
        r.mv[i] = r.reg((take ? msg : other) + 8);
        r.on[i] = r.reg((take ? other : msg) + 8);
        assert(r.on[i] == unsigned(take) && (!take || r.mv[i] * 1000 == uv[i]));
        r.actions.push_back(take ? int(i) : -int(i));
        r.reg(pending) = 2;
        r.reg(msg + 12) = 0x10100;
        r.reg(other + 12) = r.actions.size() == r.failAt ? 0x100 : 0x10101;
        if (r.lose) r.granted = false;
        if (r.loseSession) r.session = false;
    }
};

// The active AP writer and the loader observation are independent. Only
// this host fixture publishes synthetic prior votes and a mock DRV2.
void bluetoothOwner(const char *scenario) {
    auto is = [=](const char *name) { return !std::strcmp(name, scenario); };
    Rsc r;
    WcnRsc io{&r, Rsc::read, Rsc::write, Rsc::delay};
    struct Authority {
        Rsc *r;
        WcnVote original[8]{};
        bool quiet = true, loseReady = false, loseQuiet = false;
    } authority{&r};
    NX_RAIL_REPORT report{};
    report.Tag=NX_RAIL_TAG; report.Epoch=147; report.Result=NxRailCaptured; report.Count=NX_RAIL_WORDS;
    BluetoothOwner owner{};
    owner.context=&authority;
    owner.epoch=147;
    owner.owned=[](void *ctx, uint64_t epoch, const WcnVote *votes, unsigned n) {
        const auto &m=*static_cast<Authority *>(ctx);
        return m.r->granted && epoch==147 && n==8 &&
            !std::memcmp(votes,m.original,sizeof(m.original));
    };
    owner.ready=[](void *ctx, uint64_t epoch) {
        const auto &m=*static_cast<Authority *>(ctx);
        if (m.loseReady) m.r->granted=false;
        return epoch==147 && m.r->ready;
    };
    owner.quiesced=[](void *ctx, uint64_t epoch) {
        const auto &m=*static_cast<Authority *>(ctx);
        if (m.loseQuiet) m.r->granted=false;
        return epoch==147 && m.quiet;
    };
    for (unsigned i=0; i<NX_RAIL_WORDS/2; ++i) {
        const uint32_t address=0x43000+0x100*i;
        auto &v=report.Samples[2*i], &enable=report.Samples[2*i+1];
        v.Address=address; enable.Address=address+4;
        v.State=enable.State=NxRailObserved;
        v.ActivePresent=enable.ActivePresent=1;
        if (i>=8) continue;
        word(160+24*i,address);
        v.Active=r.mv[i]; enable.Active=r.on[i];
        owner.prior[i]=authority.original[i]={address,r.mv[i],r.on[i]};
    }
    auto bind = [&](const BluetoothOwner &o, const NX_RAIL_REPORT *b) {
        return bindBluetoothOwner(o,b,io,reinterpret_cast<const uint32_t *>(db),sizeof(db));
    };
    if (is("owner-checks")) {
        BluetoothOwner bad=owner;
        bad.owned=nullptr; assert(bind(bad,&report)==EINVAL);
        bad=owner; bad.ready=nullptr; assert(bind(bad,&report)==EINVAL);
        bad=owner; bad.quiesced=nullptr; assert(bind(bad,&report)==EINVAL);
        bad=owner; bad.epoch=0; assert(bind(bad,&report)==EINVAL);
        assert(bind(owner,nullptr)==EINVAL);
        assert(bind(owner,&report)==ENXIO); // not ready
        r.ready=true; r.granted=false; assert(bind(owner,&report)==ENXIO);
        r.granted=true; authority.quiet=false; assert(bind(owner,&report)==ENXIO);
        authority.quiet=true;
        auto changed=report;
        ++changed.Epoch; assert(bind(owner,&changed)==ENXIO);
        changed=report; changed.Samples[2].Dirty=2; assert(bind(owner,&changed)==ENXIO);
        changed=report; changed.Samples[6].InFlight=1; assert(bind(owner,&changed)==ENXIO);
        changed=report; changed.Samples[0].CachedPresent=1; assert(bind(owner,&changed)==ENXIO);
        changed=report; changed.Samples[4].Active=1800; assert(bind(owner,&changed)==ENXIO);
        bad=owner; bad.prior[2].millivolts=1800;
        assert(bind(bad,&changed)==ENXIO); // matching report lacks the independent writer
        changed=report; changed.Result=NX_RAIL_PROVIDER_DENIED;
        changed.Status=NX_RAIL_EFI_ACCESS_DENIED; assert(bind(owner,&changed)==ENXIO);
        changed=report;
        for (auto &s:changed.Samples) s.Active=0; // R311 zero response
        assert(bind(owner,&changed)==ENXIO);
        word(160,0x43a00); assert(bind(owner,&report)==ENXIO);
        word(160,0x43000);
        assert(appsDrv2.acquire(Drv2::Touch) && bind(owner,&report)==EBUSY);
        assert(appsDrv2.release(Drv2::Touch));
        assert(!r.accesses && !r.writes && sheng_wcn_power_get(bt)==ENXIO);
    }
    r.ready=true;
    assert(!bind(owner,&report) && bind(owner,&report)==EBUSY);
    owner={}; // binding owns its prior vote copy
    assert(!r.accesses && sheng_wcn_power_get(wlan)==ENXIO);
    r.ready=false; assert(sheng_wcn_power_get(bt)==EBUSY && !r.accesses);
    r.ready=true; authority.quiet=false;
    assert(sheng_wcn_power_get(bt)==EBUSY && !r.accesses);
    authority.quiet=true;
    if (is("owner-stale") || is("owner-ready-loss")) {
        if (is("owner-stale")) ++report.Epoch;
        else authority.loseReady=true;
        assert(sheng_wcn_power_get(bt)!=0 && !r.accesses);
        report.Epoch=147; r.granted=true; authority.loseReady=false;
        assert(sheng_wcn_power_get(bt)==EIO && !r.accesses && !sheng_wcn_power_owners());
        return;
    }
    if (is("owner-issued-loss")) {
        r.lose=true;
        assert(sheng_wcn_power_get(bt)==EIO && r.actions==std::vector<int>({4}));
        assert(appsDrv2.owned(Drv2::Wcn) && !sheng_wcn_power_owners());
        r.granted=true;
        const auto accesses=r.accesses;
        assert(sheng_wcn_power_get(bt)==EIO && sheng_wcn_power_put(bt)==EIO && r.accesses==accesses);
        return;
    }
    assert(!sheng_wcn_power_get(bt) && sheng_wcn_power_owners()==2);
    assert(sheng_wcn_power_get(wlan)==ENXIO && r.actions==std::vector<int>({4,5,2}));
    const auto writes=r.writes;
    authority.quiet=false;
    assert(sheng_wcn_power_put(bt)==EBUSY && r.writes==writes && sheng_wcn_power_owners()==2);
    authority.quiet=true;
    if (is("owner-report-loss") || is("owner-quiet-loss")) {
        if (is("owner-report-loss")) report.Samples[14].Dirty=2;
        else authority.loseQuiet=true;
        assert(sheng_wcn_power_put(bt)==EIO && r.writes==writes && sheng_wcn_power_owners()==2);
        return;
    }
    assert(!sheng_wcn_power_put(bt) && !sheng_wcn_power_owners());
    assert(r.actions==std::vector<int>({4,5,2,-2,-5,-4}));
    r.restored();
    for (unsigned i=0;i<8;++i)
        assert(r.mv[i]==authority.original[i].millivolts && r.on[i]==authority.original[i].enabled);
}

void drv2(const char *scenario) {
    auto is = [=](const char *name) { return !std::strcmp(name, scenario); };
    Rsc r;
    WcnGrant grant{};
    grant.context = &r;
    grant.owned = [](void *p) { return static_cast<Rsc *>(p)->granted; };
    grant.ready = [](void *p, unsigned) { return static_cast<Rsc *>(p)->ready; };
    grant.wlanQualified = !is("drv2-bt");
    if (is("inherited")) { r.on[4] = 1; r.mv[4] = 916; }
    WcnRsc io{&r, Rsc::read, Rsc::write, Rsc::delay};
    for (unsigned i = 0; i < 8; ++i) {
        word(160 + 24 * i, 0x43000 + 0x100 * i);
        grant.prior[i] = {0x43000 + 0x100 * i, r.mv[i], r.on[i]};
    }
    auto bind = [&] { return bindWcnDrv2(grant, io, reinterpret_cast<uint32_t *>(db), sizeof(db)); };
    for (unsigned i : {0u, 1u, 3u}) {
        grant.prior[i].enabled = 0;
        assert(bind() == EBUSY);
        grant.prior[i].enabled = 1;
    }
    grant.prior[3].millivolts = 1256;
    assert(bind() == EBUSY);
    grant.prior[3].millivolts = 1316;
    grant.prior[6].millivolts = 0;
    assert(bind() == EINVAL);
    grant.prior[6].millivolts = 852;
    word(160, 0x43a00);
    assert(bind() == ENXIO);
    word(160, 0x43000);
    word(8, 3);
    assert(bind() == ENXIO);
    word(8, 4);
    word(12, (9u << 16) | (9 * 24));
    std::memcpy(db + 144 + 24 * 8, db + 144, 24);
    assert(bind() == ENXIO);
    word(12, (8u << 16) | (8 * 24));
    const bool exclusive = !std::strncmp(scenario, "session", 7);
    if (exclusive) {
        grant.session.context = &r;
        grant.session.claim = [](void *p) {
            auto &m = *static_cast<Rsc *>(p);
            assert(!m.session && !m.accesses);
            ++m.claims;
            m.session = true;
            return m.accepted;
        };
        assert(bind() == EINVAL);
        grant.session.owned = [](void *p) { return static_cast<Rsc *>(p)->session; };
        assert(bind() == EINVAL);
        grant.session.quiesced = [](void *p) { return !static_cast<Rsc *>(p)->link; };
        assert(bind() == EINVAL);
        grant.session.release = [](void *p) {
            auto &m = *static_cast<Rsc *>(p);
            assert(m.session && appsDrv2.owned(Drv2::Free));
            assert(!m.on[2] && !m.on[4] && !m.on[5] && !m.on[6] && !m.on[7]);
            ++m.releases;
            if (m.releaseOk) m.session = false;
            return m.releaseOk;
        };
    }
    assert(!bind() && bind() == EBUSY && !r.accesses);
    std::memset(db, 0, sizeof(db));
    auto get = sheng_wcn_power_get;
    auto put = sheng_wcn_power_put;
    assert(get(bt) == EBUSY && !r.accesses);
    r.ready = true;
    if (exclusive) {
        assert(wlanPowerReleased());
        r.requireSession = true;
        r.accepted = false;
        assert(get(wlan) == EBUSY && wlanPowerReleased() && !r.writes && !r.session);
        assert(r.claims == 1 && r.releases == 1);
        r.accepted = true;
        r.loseSession = is("session-lost");
        if (is("session-timeout")) r.failAt = 2;
        if (r.loseSession || r.failAt) {
            assert(get(wlan) == (r.loseSession ? EIO : ETIMEDOUT));
            assert(!wlanPowerReleased() && r.releases == 1 && !sheng_wcn_power_owners());
            assert(appsDrv2.owned(Drv2::Wcn) && get(bt) && put(wlan));
            return;
        }
        if (is("session-busy")) {
            r.reg(0xd24) = 1u << 24;
            assert(get(wlan) == EBUSY && !r.writes && wlanPowerReleased());
            assert(!r.session && r.releases == 2);
            return;
        }
        assert(!get(wlan) && !get(wlan) && r.claims == 2 && r.session && !wlanPowerReleased());
        assert(get(bt) == EBUSY && !put(bt) && r.session && r.releases == 1);
        r.link = true;
        const unsigned writes = r.writes;
        assert(put(wlan) == EBUSY && r.writes == writes && r.releases == 1 && r.session);
        r.link = false;
        assert(appsDrv2.acquire(Drv2::Adsp));
        assert(put(wlan) == EBUSY && r.session && r.releases == 1 && get(bt) == EBUSY);
        assert(appsDrv2.release(Drv2::Adsp));
        r.releaseOk = !is("session-release");
        assert(put(wlan) == (r.releaseOk ? 0 : EIO));
        assert(r.releases == 2 && r.session == !r.releaseOk && wlanPowerReleased() == r.releaseOk);
        if (r.releaseOk) {
            r.requireSession = false;
            assert(!get(bt) && get(wlan) == EBUSY && r.claims == 2 && wlanPowerReleased() && !put(bt));
        } else {
            assert(get(wlan) == EIO && get(bt) == EIO && put(wlan) == EIO);
        }
        r.restored();
        return;
    }
    for (auto owner : {Drv2::Touch, Drv2::Adsp}) {
        assert(appsDrv2.acquire(owner));
        assert(get(bt) == EBUSY && !r.accesses && !sheng_wcn_power_owners());
        assert(appsDrv2.release(owner));
    }
    for (unsigned at : {0u, Rsc::pending, 0xd2cu, Rsc::enable, Rsc::control, 0x126cu}) {
        unsigned old = r.reg(at);
        r.reg(at) = 0x1000001;
        assert(get(bt) == EBUSY && !r.writes && appsDrv2.owned(Drv2::Free));
        r.reg(at) = old;
    }
    r.badIrq = is("bad-irq");
    r.stuckIrq = is("stuck-irq");
    if (is("timeout") || is("lost") || is("drop-timeout") || r.badIrq || r.stuckIrq) {
        if (is("drop-timeout")) assert(!get(wlan));
        r.lose = is("lost");
        r.failAt = is("drop-timeout") ? 6 : 2;
        const int error = r.lose || r.badIrq || r.stuckIrq ? EIO : ETIMEDOUT;
        assert((is("drop-timeout") ? put(wlan) : get(wlan)) == error);
        assert(appsDrv2.owned(Drv2::Wcn) && !appsDrv2.acquire(Drv2::Touch));
        assert(r.delays == (error == EIO ? 0u : 1999u));
        if (r.badIrq) assert(r.actions.empty());
        if (r.stuckIrq) assert(r.actions.size() == 1 && r.reg(Rsc::pending) == 2);
        const unsigned accesses = r.accesses;
        r.granted = true;
        assert(get(wlan) == error && put(wlan) == error && get(bt) == error && accesses == r.accesses);
        assert(sheng_wcn_power_owners() == unsigned(is("drop-timeout")));
        return;
    }
    if (is("drv2-bt")) {
        assert(get(wlan) == ENXIO && !r.writes && !get(bt) && !put(bt));
        assert(r.actions == std::vector<int>({4, 5, 2, -2, -5, -4}));
    } else if (is("inherited")) {
        assert(!get(bt) && !get(wlan) && !put(bt) && !put(wlan));
        assert(r.actions == std::vector<int>({5, 2, 7, 6, -6, -7, -2, -5}));
    } else {
        assert(!get(wlan) && !get(bt) && !get(wlan));
        r.restored();
        assert(appsDrv2.acquire(Drv2::Adsp));
        assert(put(wlan) == EBUSY && sheng_wcn_power_owners() == 3);
        assert(appsDrv2.release(Drv2::Adsp));
        assert(!put(wlan) && !put(bt));
        assert(r.actions == std::vector<int>({7, 6, 4, 5, 2, -6, -7, -2, -5, -4}));
    }
    r.restored();
    assert(!sheng_wcn_power_owners());
    for (unsigned i = 0; i < 8; ++i)
        assert(r.on[i] == grant.prior[i].enabled && r.mv[i] == grant.prior[i].millivolts);
}
} // namespace

int main(int argc, char **argv) {
    auto get = sheng_wcn_power_get;
    auto put = sheng_wcn_power_put;
    auto owners = sheng_wcn_power_owners;
    assert(!owners() && get(2) == EINVAL && put(~0u) == EINVAL);
    assert(get(bt) == ENXIO && get(wlan) == ENXIO && !put(bt));
    Model m;
    // Deliberately interleave WLAN-only entries in the synthetic sequence.
    WcnProvider ops{&m, check, take, drop, argc == 1, {0, 1, 7, 6, 4, 5, 3, 2}};
    auto bind = [&] { return bindWcnPower(ops, db, sizeof(db)); };
    assert(bind() == ENXIO);
    word(4, QCOM_CMD_DB_MAGIC);
    word(8, 4);
    word(12, (8u << 16) | (8 * 24));
    for (unsigned i = 0; i < 8; ++i) {
        std::memcpy(db + 144 + 24 * i, keys[i], std::strlen(keys[i]));
        word(160 + 24 * i, 0x41000 + i * 0x100);
    }
    if (argc == 2 && std::strcmp(argv[1], "bt-only")) {
        if (!std::strncmp(argv[1],"owner-",6)) bluetoothOwner(argv[1]);
        else drv2(argv[1]);
        return 0;
    }
    for (unsigned bad : {0u, 0x31000u, 0x41001u, 0x41004u, 0x41008u, 0x4100cu,
                         0x41100u, 0x41104u, 0x410f8u, 0xc1000u}) {
        word(160, bad);
        assert(bind() == ENXIO && get(bt) == ENXIO);
    }
    word(160, 0x41000);
    assert(bindWcnPower(ops, db, 144) == EINVAL);
    ops.drop = nullptr;
    assert(bind() == EINVAL);
    ops.drop = drop;
    if (ops.wlan) {
        ops.wlanOrder[0] = 7;
        assert(bind() == EINVAL);
        ops.wlanOrder[0] = 8;
        assert(bind() == EINVAL);
        ops.wlanOrder[0] = 0;
    }
    assert(!bind() && bind() == EBUSY && m.changes.empty());
    std::memset(db, 0, sizeof(db));
    m.denied = EBUSY;
    assert(get(bt) == EBUSY && m.changes.empty());
    m.denied = -1;
    assert(get(bt) == EIO && m.changes.empty());
    m.denied = 0;
    assert(!get(bt) && !get(bt) && owners() == 2 && m.active == 0x3f);
    assert(!put(bt) && !put(bt) && !owners() && !m.active);
    assert(m.changes == std::vector<int>({1, 2, 5, 4, 6, 3, -3, -6, -4, -5, -2, -1}));
    if (!ops.wlan) {
        assert(get(wlan) == ENXIO && !owners() && !m.active);
        return 0;
    }
    for (unsigned radio : {bt, wlan}) {
        for (unsigned i = 0; i < (radio == bt ? 6u : 8u); ++i) {
            m.failTake = i;
            m.changes.clear();
            assert(get(radio) == EIO && !owners() && !m.active);
            for (size_t j = 0; j < m.changes.size(); ++j)
                assert(m.changes[j] == -m.changes[m.changes.size() - j - 1]);
            m.failTake = 8;
            assert(!get(radio));
            m.failDrop = i;
            assert(put(radio) == ETIMEDOUT && owners() == (1u << radio));
            assert(get(radio) == EBUSY && get(1 - radio) == EBUSY);
            m.failDrop = 8;
            assert(!put(radio) && !owners() && !m.active);
        }
    }
    // A raw provider has no endWlan callback. Failed rollback can
    // retain shared supplies even before the first WLAN-only request.
    assert(wlanPowerReleased());
    m.failTake = 7;
    m.failDrop = 1;
    assert(get(wlan) == ETIMEDOUT && !owners() && m.active == 3);
    assert(!wlanPowerReleased() && put(wlan) == ETIMEDOUT && !wlanPowerReleased());
    m.failDrop = 8;
    assert(!put(wlan) && !m.active && wlanPowerReleased());
    assert(!get(bt) && wlanPowerReleased());
    m.failTake = 6;
    m.failDrop = 7;
    assert(get(wlan) == ETIMEDOUT && owners() == 2 && m.active == 0xbf);
    assert(!wlanPowerReleased());
    assert(get(wlan) == ETIMEDOUT && !get(bt) && m.active == 0xbf && !wlanPowerReleased());
    m.failDrop = 8;
    assert(get(wlan) == EIO && owners() == 2 && m.active == 0x3f && wlanPowerReleased());
    m.failTake = 8;
    assert(!get(wlan) && owners() == 3 && m.active == 0xff);
    assert(!put(bt) && owners() == 1 && m.active == 0xff);
    assert(!put(wlan) && !owners() && !m.active);
    assert(!get(wlan) && !get(bt));
    m.failDrop = 7;
    assert(put(wlan) == ETIMEDOUT && owners() == 3 && m.active == 0xbf);
    assert(!get(bt) && put(bt) == EBUSY && get(wlan) == EBUSY);
    m.failDrop = 8;
    assert(!put(wlan) && owners() == 2 && m.active == 0x3f);
    assert(!put(bt) && !owners() && !m.active);
    auto cycle = [&](unsigned radio) {
        for (unsigned i = 0; i < 1000; ++i) {
            assert(!get(radio) && (owners() & (1u << radio)));
            assert(!put(radio));
        }
    };
    std::thread a(cycle, bt), b(cycle, wlan);
    a.join();
    b.join();
    assert(!owners() && !m.active);
}
