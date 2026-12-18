// SPDX-License-Identifier: BSD-2-Clause-Patent
// No device access. The shared SMMU planner runs against this register model.
#include "../WifiPlatformDma.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <map>

namespace {
using namespace nx_wifi::platform;
struct Registers {
    std::map<uint32_t, uint32_t> reg;
    unsigned updates{}, fail{}, waited{}, maps{}, failMap{};
    bool stuck{}, held{true};
    bool bandwidth{}, d0{}, denyBandwidth{}, denyD0{}, denyDrop{};
    unsigned drops{};

    Registers() {
        reg[gcc + 4] = 0x22f801;
        reg[gcc + 0x1000] = 0x222801;
        reg[perst + 0x1004] = reg[perst + 0x2004] = 1;
        reg[vote + 0x14c] = 0xffff;
        reg[vote] = 0x8123;
        reg[vote + 8] = 0x400;
        for (unsigned i = 2; i < 8; ++i) reg[gcc + nx_wifi::Offsets[i]] = high;
    }

    bool owned() const { return held; }
    bool map(uint32_t pa, unsigned length) {
        assert((pa == vote && length == 4096) || (pa == gcc && length == 8192) ||
               (pa == wlan && length == 0x4000) || (pa == perst && length == 0x3000));
        return ++maps != failMap;
    }
    bool takeBandwidth() {
        assert(!bandwidth && !d0 && (reg[gcc + 4] & high) && (reg[gcc + 0x1000] & high));
        assert(!(reg[vote + 8] & 0x3f));
        bandwidth = !denyBandwidth;
        return bandwidth;
    }
    bool enterD0() {
        assert(bandwidth && !d0 && (reg[vote + 8] & 0x3f) == 0x3f && (reg[ref] & 1));
        d0 = !denyD0;
        return d0;
    }
    bool dropBandwidth() {
        assert((reg[gcc + 4] & high) && (reg[gcc + 0x1000] & high));
        assert(!(reg[vote + 8] & 0x3f) && !(reg[ref] & 1));
        if (denyDrop) return false;
        ++drops;
        bandwidth = d0 = false;
        return true;
    }
    uint32_t read(uint32_t pa) { return held ? reg[pa] : UINT32_MAX; }
    void delay(unsigned us) { waited += us; }
    bool write(uint32_t pa, uint32_t bits) {
        assert(pa == gcc + 0x58 || pa == gcc + 0x74);
        reg[pa] = stuck ? bits : bits & ~1u;
        return true;
    }
    bool update(uint32_t pa, uint32_t mask, uint32_t value) {
        assert(pa < wlan + 0x1000 || pa >= perst);
        if (!held || ++updates == fail) return false;
        reg[pa] = (reg[pa] & ~mask) | value;
        if (pa == gcc + 4 || pa == gcc + 0x1000)
            reg[pa] = (reg[pa] & ~high) | (value ? 0 : high);
        if (pa == vote + 8)
            for (unsigned i = 2; i < 8; ++i)
                reg[gcc + nx_wifi::Offsets[i]] = value & 0x3f ? 0 : high;
        return true;
    }
};

void testAdmission() {
    static uint32_t db[nx_radio::CmdDbSize / 4]{};
    db[1] = QCOM_CMD_DB_MAGIC;
    db[2] = 4;
    db[3] = (8 << 16) | (24 * 8);
    db[6] = (24 * 8 << 16) | 5;
    db[7] = (5 << 16) | (24 * 13);
    for (unsigned i = 0; i < 13; ++i) {
        auto *entry = db + 36 + 6 * i;
        if (i < 8) {
            std::memcpy(entry, nx_radio::supplies[i].key, 8);
            entry[4] = 0x41000 + i * 0x100;
        } else {
            std::memcpy(entry, nx_wifi::crm::detail::path[i - 8].name, 8);
            entry[4] = 0x51000 + (i - 8) * 4;
            entry[5] = ((i - 8) * 8 << 16) | 8;
            db[36 + 6 * 13 + (i - 8) * 2] = 1600;
            db[36 + 6 * 13 + (i - 8) * 2 + 1] = 16;
        }
    }
    Commands plan{};
    assert(plan.resolve(db, sizeof(db)));
    assert(plan.vrm[7] == 0x41700 && plan.bcm[4] == 0x51010);
    assert(!plan.resolve(nullptr, sizeof(db)) && !plan.vrm[0] && !plan.bcm[0]);
    assert(!plan.resolve(db, sizeof(db) - 4));
    for (unsigned i = 0; i < 13; ++i) {
        auto &address = db[40 + 6 * i];
        const auto saved = address;
        address = i < 8 ? (i ? 0x41004 : 0x51000) : (i == 8 ? 0x41000 : 0x51000);
        assert(!plan.resolve(db, sizeof(db)));
        address = saved;
    }
    struct Authority {
        bool owned, authenticated;
        unsigned calls;
    } auth{};
    nx_wifi::crm::Grant grant{&auth,
        [](void *p) { return static_cast<Authority *>(p)->owned; },
        [](void *p, const nx_wifi::crm::Baseline &, const uint8_t *copy, size_t bytes) {
            auto &a = *static_cast<Authority *>(p);
            assert(a.owned && copy == reinterpret_cast<const uint8_t *>(db) && bytes == sizeof(db));
            ++a.calls;
            return a.authenticated;
        }, {}};
    const char *reason{};
    Port port{};
    for (unsigned stage = 0; stage <= 9; ++stage) {
        Registers io;
        auth = {stage != 0, stage != 1, 0};
        if (stage >= 2 && stage <= 5) io.failMap = stage - 1;
        if (stage == 6) io.reg[wlan + 0x1004] = 2; // BT_EN latch
        if (stage == 7) io.reg[perst] = 0x200;
        if (stage == 8) io.reg[vote + 8] |= 1;
        assert(port.admit(io, grant, db, reason) == (stage == 9));
        assert(!io.updates && !io.bandwidth && !io.d0 && auth.calls == unsigned(stage != 0));
        assert(io.maps == (stage < 2 ? 0 : io.failMap ? io.failMap : 4));
    }
    std::puts("admission: 13 command addresses, 13 invalid routes and 10 cold admission cases");
}

void testPort() {
    const char *reason{};
    unsigned successUpdates = 0;
    for (unsigned i = 0; !i || i <= successUpdates; ++i) {
        Registers io;
        Port p{};
        assert(p.cold(io));
        io.fail = i;
        const bool enabled = p.enable(io, reason);
        assert(enabled == (i == 0));
        if (enabled) {
            assert(io.bandwidth && io.d0);
            successUpdates = io.updates;
            assert(io.waited == 144000);
            assert(io.read(wlan) == 0x3c3 && io.read(wlan + 4) == 2);
            assert(io.read(perst) == 0x201 && !io.read(perst + 4));
            assert(io.read(perst + 0x1000) == 7 && io.read(perst + 0x2000) == 3);
            assert(io.read(gcc + 0x70) == 2 && io.read(gcc + 0x5c) == 0x605);
            io.reg[gcc + 0x70] = 0;
            io.reg[perst + 4] |= 2;
        }
        // Another client claimed an unrelated bit while the worker ran.
        io.reg[vote + 8] |= 0x800;
        assert(p.quiesce(io));
        assert(!(io.read(perst + 4) & 2) && !(io.read(wlan + 4) & 2));
        assert(p.restore(io));
        assert(!io.bandwidth && !io.d0 && io.drops <= 1);
        assert(io.read(vote) == 0x8123 && io.read(vote + 8) == 0xc00);
        assert(io.read(vote + 0x14c) == 0xffff && !io.read(ref) && p.cold(io));
    }
    assert(successUpdates >= 20);
    for (unsigned denied=0; denied<3; ++denied) {
        Port port{};
        Registers model;
        model.denyBandwidth = denied == 0;
        model.denyD0 = denied == 1;
        model.denyDrop = denied == 2;
        assert(port.enable(model, reason) == model.denyDrop);
        assert(port.quiesce(model));
        if (model.denyDrop) {
            assert(!port.restore(model) && model.bandwidth && model.d0);
            assert(model.reg[gcc + 4] & high);
            model.denyDrop = false;
        }
        assert(port.restore(model) && !model.bandwidth && !model.d0 && model.drops == 1);
        assert(port.cold(model));
    }
    Registers io;
    Port p{};
    io.reg[wlan + 0x1004] = 1;
    assert(!p.cold(io) && !io.updates);
    io.reg[wlan + 0x1004] = 0;
    io.reg[gcc + 4] = high;
    assert(!p.cold(io) && !io.updates);
    io = Registers{};
    io.stuck = true;
    assert(!p.enable(io, reason) && io.waited == 160000);
    assert(p.quiesce(io) && !p.restore(io));
    io = Registers{};
    p = {};
    assert(p.enable(io, reason));
    io.held = false;
    assert(!p.quiesce(io));
    std::printf("port: %u injected update failures and cold/timeout/ownership checks\n", successUpdates);
}

void testAccess() {
    for (unsigned w : {1u, 2u, 4u}) {
        assert(accessible(0x60101000 - w, w, true));
        assert(accessible(0x60000004, w, false));
        assert(!accessible(0x60101000, w, false));
        assert(!accessible(0x15000000, w, true));
        assert(!accessible(vote, w, true));
        assert(!accessible(bar, w, false));
        assert(!accessible(wlan + 4, w, true));
        assert(!accessible(wlan + 0x1004, w, true));
    }
    assert(!accessible(0x60100001, 2, true) && !accessible(0x60100000, 8, true));
    assert(!accessible(0x60100000, 0, false) && !accessible(0x1c08000, 4, true));
    assert(accessible(gcc + 0x70, 4, true) && accessible(perst + 4, 4, true));
    assert(!accessible(gcc + 4, 4, true) && !accessible(0x60000f28, 4, true));
    assert(accessible(0x60000f28, 4, false) && accessible(0x1c02c00, 4, true));
    Vectors v{0x1401, 32, 32, 0x17150040, 1000};
    assert(validVectors(v));
    v.device = 0x1400;
    assert(!validVectors(v));
    v.device = 0x1401;
    v.firstEvent = 33;
    assert(!validVectors(v));
    v.firstEvent = 0;
    v.count = 31;
    assert(!validVectors(v));
    v.count = 32;
    v.irqBase = INT32_MAX;
    assert(!validVectors(v));
    v.irqBase = 101;
    v.translatorPa = 0x17150044;
    assert(!validVectors(v));
}

void testTables() {
    static uint64_t words[tableBytes / 8];
    uint64_t root{};
    auto page = [](bool table, unsigned off) -> uint64_t {
        return (table ? 0x180000000ull : 0x200000000ull) + 2 * off;
    };
    const Msi its{{0x1401, 32, 32, 0x17150040, 1111}, 0};
    assert(its.valid(false) && !its.valid(true));
    assert(build(words, page, root, its) && root == page(true, 0));
    auto walk = [&](uint32_t va) -> uint64_t {
        unsigned at = 0;
        for (unsigned shift : {30u, 21u}) {
            const uint64_t entry = words[at + ((va >> shift) & 511)];
            if (!entry) return 0;
            assert((entry & 4095) == 3);
            at = unsigned(((entry & ~4095ull) - root) / 16);
            assert(at < tableBytes / 8);
        }
        return words[at + ((va >> 12) & 511)];
    };
    assert(!walk(pool - 4096) && !walk(msiPage + 4096));
    for (unsigned off = 0; off < arenaBytes; off += 4096)
        assert(walk(pool + off) == (page(false, off) | (3ull << 53) | 0xf43));
    for (unsigned va = pool + arenaBytes; va < msiPage; va += 4096) assert(!walk(va));
    assert(walk(msiPage) == ((3ull << 53) | 0x17150f47));
    nx_wifi::transport::Resources r{};
    its.publish(r, msiPage);
    assert(!r.polling && r.doorbellIova == 0xaffff040 && r.firstEvent == 32 && r.irqBase == 1111);
    const Msi polling{{}, 0x301234000ull};
    assert(!polling.valid(false) && polling.valid(true));
    assert(build(words, page, root, polling));
    polling.publish(r, msiPage);
    assert(r.polling && r.doorbellIova == 0xaffff000 && !r.firstEvent && r.irqBase == 1000);
    assert(walk(msiPage) == ((3ull << 53) | polling.sink | 0xf43));
    assert(!walk(msiPage - 4096) && !walk(msiPage + 4096));
    for (unsigned off = 0; off < arenaBytes; off += 4096)
        assert(walk(pool + off) == (page(false, off) | (3ull << 53) | 0xf43));
    assert(!build(words, page, root, Msi{its.vectors, polling.sink}));
    assert(!build(words, page, root, Msi{{}, translator & ~4095u}));
    assert(!build(words, page, root, Msi{{}, page(true, 0)}));
    assert(!build(words, page, root, Msi{{}, page(true, 8192)}));
    assert(!build(words, page, root, Msi{{}, page(false, arenaBytes - 4096)}));
    for (uint64_t bad : {0ull, 4097ull, 1ull << 36}) {
        assert(!build(words, page, root, Msi{{}, bad}));
        assert(!build(words, [&](bool t, unsigned off) { return t ? page(t, off) : bad; }, root, its));
        assert(!build(words, [&](bool t, unsigned off) { return t ? bad : page(t, off); }, root, its));
    }
}

struct Smmu {
    std::map<unsigned, uint32_t> reg;
    unsigned writes{}, block{};
    Smmu() {
        reg[0] = 1u << 10;
        reg[0x20] = (1u << 30) | (1u << 27) | 16;
        reg[0x24] = 0x40000008;
        reg[0x28] = 0x1111;
        reg[0x800] = high | 0x60;
        reg[0xc00] = 1;
        reg[0x21000] = 1;
        reg[0x21024] = 1u << 16;
        reg[0x1004] = 0x1f300;
        reg[0x1804] = 1;
    }
    sm8650_apps_smmu_io io() {
        return {this,
            [](void *c, uint32_t off) { return static_cast<Smmu *>(c)->reg[off]; },
            [](void *c, uint32_t off, uint32_t v) {
                auto &m = *static_cast<Smmu *>(c);
                assert(off != 0x800 && off != 0xc00 && off != 0x1004 && off != 0x1804);
                assert(off < 0x21000 || off >= 0x22000);
                ++m.writes;
                if (off != m.block) m.reg[off] = v;
            }};
    }
};

void testTranslation() {
    auto delay = [](unsigned us) { assert(us == 1); };
    constexpr uint64_t root = 0x180000000ull;
    for (unsigned scenario = 0; scenario < 8; ++scenario) {
        Smmu m;
        Translation dma{};
        if (scenario == 1) m.reg[0x804] = high | 0x1401;
        if (scenario == 2) m.reg[0x804] = high | 0x11400;
        if (scenario == 3) m.reg[0] = 0;
        if (scenario == 4) m.block = 0x804;
        if (scenario == 5) m.reg[0x227f4] = 1;
        bool active = dma.attach(m.io(), root, delay);
        assert(active == (!scenario || scenario >= 6));
        if (scenario >= 1 && scenario <= 3) assert(!m.writes);
        if (active) {
            assert(dma.domain.asid == 2 && dma.domain.bank == 2 && m.reg[0x804] == 0x80001401);
            assert(m.reg[0xc04] == 2 && m.reg[0x22024] == 0x20001);
            if (scenario == 6) m.reg[0x22058] = 2;
            if (scenario == 7) m.reg[0x804] = high | 0x423;
        }
        assert(dma.detach(m.io(), delay) == (scenario < 5));
        if (!scenario || scenario == 4)
            assert(!m.reg[0x804] && m.reg[0xc04] == (2u << 16) && !m.reg[0x22000] &&
                   !m.reg[0x1008] && !m.reg[0x1808]);
        if (scenario == 7) assert(m.reg[0x804] == (high | 0x423));
    }
}
} // namespace

int main() {
    testAdmission();
    testAccess();
    testPort();
    testTables();
    testTranslation();
    std::puts("platform: MMIO, ITS, private polling sink, 65536 IOVA pages and 8 SMMU scenarios passed");
}
