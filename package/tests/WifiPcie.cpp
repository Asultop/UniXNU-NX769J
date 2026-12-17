// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../WifiPcie.h"
#include "../WifiRadio.h"
#include "../WifiStreams.h"
#include <cassert>
#include <initializer_list>
#include <cstring>
using namespace nx_wifi;

static void radio() {
    using namespace nx_radio;
    static_assert(Gcc == 0x11e000 && Length == 0x52a8);
    const unsigned offsets[] = {0x754, 0x528c, 0x5290, 0x5294, 0x52a4};
    for (unsigned mask = 0; mask < 32; ++mask) {
        unsigned count = 0;
        Clocks clocks{};
        auto read = [&](unsigned offset) {
            unsigned i = count++ % 5;
            assert(offset == offsets[i] && offset + 4 <= Length);
            return 2u | (((mask >> i) & 1) << 31);
        };
        assert(inspectClocks(read, clocks) == Status::Stable && clocks.off == mask);
        assert(count == 10 && clocks.reads == count && clocks.se == (2u | ((mask & 1) << 31)));
    }
    Clocks r{};
    assert(inspectClocks([](unsigned) { return 0u; }, r) == Status::Invalid && !r.se && !r.off);
    for (unsigned bad = 1; bad <= 10; ++bad) {
        unsigned n = 0;
        assert(inspectClocks([&](unsigned) { return ++n == bad ? UINT32_MAX : 1u; }, r) == Status::Invalid);
        assert(r.reads == bad && !r.se && !r.off);
        if (bad <= 5) continue;
        n = 0;
        assert(inspectClocks([&](unsigned) { return ++n == bad ? 2u : 1u; }, r) == Status::Changed);
        assert(r.reads == bad && !r.se && !r.off);
    }
    // Byte-for-byte copy of the AOP command database layout QcomRpmh.c parses:
    // header at 0, slave records at 8, entries at 144, aux data after them.
    static uint8_t bytes[nx_radio::CmdDbSize];
    const char keys[][9] = {"ldob15", "ldoc3", "ldok6", "smpc1", "smpc3", "smpc6", "smpc2", "smpi4"};
    auto put32 = [](uint8_t *p, uint32_t v) {
        p[0] = uint8_t(v); p[1] = uint8_t(v >> 8); p[2] = uint8_t(v >> 16); p[3] = uint8_t(v >> 24);
    };
    auto put16 = [](uint8_t *p, uint16_t v) { p[0] = uint8_t(v); p[1] = uint8_t(v >> 8); };
    auto reset = [&]() {
        std::memset(bytes, 0, sizeof(bytes));
        put32(bytes + 4, QCOM_CMD_DB_MAGIC);
        put16(bytes + 8, 1);          // slave id
        put16(bytes + 8 + 2, 0);      // heads offset from 144
        put16(bytes + 8 + 4, 8 * 24); // aux data after the 8 entries
        put16(bytes + 8 + 6, 8);      // entry count
        auto ent = bytes + 144;
        for (unsigned i = 0; i < 8; ++i) {
            std::memcpy(ent + 24 * i, keys[i], 8);
            put32(ent + 24 * i + 16, 0x41000 + i * 0x100);
            put16(ent + 24 * i + 20, 2);   // one voltage level
            put16(ent + 24 * i + 22, 2 * i);
            put16(bytes + 144 + 8 * 24 + 2 * i, 16 + 8 * i);
        }
    };
    auto ent = bytes + 144;
    reset();
    assert(identify(bytes, sizeof(bytes)) == 255);
    QcomRpmhResource rail{};
    assert(qcom_cmd_db_find(bytes, sizeof(bytes), "smpc3", &rail) == QcomRpmhOk);
    assert(rail.address == 0x41400 && rail.level_count == 1 && rail.levels[0] == 48);
    put32(ent + 24 * 1 + 16, 0x41000);
    assert(identify(bytes, sizeof(bytes)) == 252);  // Reject both aliases.
    reset();
    put32(ent + 16, 0x41001);
    assert(identify(bytes, sizeof(bytes)) == 254);  // Unaligned address.
    reset();
    std::memset(ent + 24 * 4, 0, 8);                // smpc3 not found.
    assert(identify(bytes, sizeof(bytes)) == 239);
    reset();
    put32(ent + 24 * 2 + 16, 0);
    assert(identify(bytes, sizeof(bytes)) == 251);  // Zero address is corrupt.
    reset();
    put32(bytes + 4, 0);
    assert(!identify(bytes, sizeof(bytes)));
    reset();
    put16(bytes + 8 + 2, 0x1000);                  // Heads past the buffer.
    assert(!identify(bytes, sizeof(bytes)));
    reset();
    assert(!identify(bytes, 100));
    assert(!identify(nullptr, sizeof(bytes)));
    QcomRpmhResource cleared{};
    assert(qcom_cmd_db_find(bytes, sizeof(bytes), "123456789", &cleared) == QcomRpmhArgument);
    assert(!cleared.address && !cleared.level_count);
    assert(qcom_rpmh_level_index(nullptr, 1, nullptr) == QcomRpmhArgument);
    uint32_t level = UINT32_MAX;
    assert(qcom_rpmh_level_index(&rail, 0, &level) == QcomRpmhOk && level == 0);
    QcomRpmhWrite writes[16]{};
    const QcomRscLayout layout = qcom_rsc_layout(0x00030200);
    const uint32_t addresses[] = {0x41000, 0x41004};
    const uint32_t values[] = {42, 1};
    assert(!qcom_rpmh_active_request(nullptr, 0, addresses, values, 2, writes, 16));
    assert(!qcom_rpmh_active_request(&layout, 32, addresses, values, 2, writes, 16));
    assert(!qcom_rpmh_active_request(&layout, 0, addresses, values, 2, writes, 8));
    const unsigned count = qcom_rpmh_active_request(&layout, 0, addresses, values, 2, writes, 16);
    assert(count == 12 && writes[0].offset == layout.control && writes[0].value == 0 &&
           writes[1].offset == layout.irq_clear && writes[1].value == 1 &&
           writes[2].offset == layout.cmd_msgid && writes[3].value == 0x41000 &&
           writes[6].offset == layout.cmd_stride + layout.cmd_addr &&
           writes[count-1].offset == layout.control && writes[count-1].value == ((1u << 16) | (1u << 24)));
    assert(qcom_rpmh_finish(&layout, 0, writes, 2) == 0);
    assert(qcom_rpmh_finish(nullptr, 0, writes, 16) == 0);
    assert(qcom_rpmh_finish(&layout, 32, writes, 16) == 0);
    assert(qcom_rpmh_finish(&layout, 1, writes, 16) == 3 && writes[1].value == 0 && writes[2].value == 0);
}


static void pinSurvey() {
    using namespace nx_radio;
    static_assert(PinsBase + RadioFirst * PinStride == 0xf110000 && RadioSize == 0x3008);
    static_assert(PinsBase + PcieFirst * PinStride == 0xf15e000 && PcieSize == 0x2008);
    constexpr unsigned pins[] = {16, 17, 18, 19, 94, 95, 96};
    Pins out{};
    for (unsigned fail = 0; fail <= 42; ++fail) {
        unsigned n = 0;
        auto read = [&](unsigned pin, unsigned reg) -> uint32_t {
            unsigned i = n % 14 / 2;
            assert(pin == pins[i] && reg == 4 * (n % 2));
            ++n;
            if (fail == n) return UINT32_MAX;
            uint32_t value = reg ? (i & 3) : ((i << 2) | ((i & 1) << 9) | 3);
            return n + 14 == fail && fail > 28 ? value ^ 1 : value;
        };
        auto status = inspectPins(read, out);
        if (!fail) {
            assert(status == Status::Stable && out.reads == 28 && out.mux == 0x6543210);
            assert(out.oe == 0x2a && out.input == 0x2a && out.latch == 0x4c);
        } else {
            assert(status == (fail <= 28 ? Status::Invalid : Status::Changed));
            assert(out.reads == (fail <= 28 ? fail : fail - 14));
            assert(!out.mux && !out.oe && !out.input && !out.latch);
        }
    }
    assert(inspectPins([](unsigned, unsigned) { return 0u; }, out) == Status::Stable && out.reads == 28);
}

#ifdef NX_TEST_SHENG_UFS
#include <vector>
#include "SmmuTakeover.h"
static void plannerTrace() {
    for (unsigned scenario = 0; scenario < 4; ++scenario) {
        uint32_t words[0xd0000/4] = {};
        words[8] = 0x4800006b; words[9] = 0x60000047; words[10] = 0x1333;
        auto smr = words + 0x800 / 4, route = words + 0xc00 / 4;
        smr[0] = 0x80011400; route[0] = 1u << 16;
        smr[1] = 0x80001401; route[1] = 2u << 16;
        smr[2] = 0x80000423; route[2] = 5;
        smr[5] = 0x800004a0; route[5] = 2u << 16;
        if (scenario == 1) { smr[3] = 0x80000040; route[3] = 70; } // Retry on bank 69.
        if (scenario == 2) {
            smr[106] = 0x80000060; route[106] = 70; words[0x1000/4+70] = 0x10000;
        }
        if (scenario == 3) { smr[4] = 0x80010060; route[4] = 70; } // UFS conflict.
        std::vector<unsigned> plain, observed;
        nx_radio::Streams trace{};
        auto before = planUfsSmmu(0x60, 0x8c90a8000, 4096, [&](unsigned reg) {
            plain.push_back(reg); return words[reg/4];
        });
        auto plan = planUfsSmmu(0x60, 0x8c90a8000, 4096, [&](unsigned reg) {
            observed.push_back(reg); uint32_t value = words[reg/4]; trace.observe(reg, value); return value;
        });
        assert(plain == observed && plan.slot == before.slot && plan.bank == before.bank && plan.reuse == before.reuse);
        assert(bool(plan.error) == bool(before.error));
        if (scenario == 3) {
            assert(plan.error && !trace.complete(plan.slot, plan.bank, plan.reuse));
            continue;
        }
        assert(!plan.error && plan.slot == 106 && plan.bank == (scenario == 1 ? 69u : 70u));
        assert(!configureUfsSmmu(plan, 0x60, [&](unsigned reg) { return words[reg/4]; },
                                 [&](unsigned reg, unsigned value) { words[reg/4] = value; }));
        assert(trace.complete(plan.slot, plan.bank, plan.reuse));
        assert(trace.groups == 107 && trace.valid == (scenario ? 5u : 4u));
        assert(trace.ipa.hits == 1 && trace.ipa.slot == 5 && trace.ipa.type == 2 && !trace.ipa.bank);
        assert(trace.usb.hits == (scenario == 1));
        if (scenario == 1) assert(trace.usb.slot == 3 && trace.usb.bank == 70 && !trace.usb.type);
        assert(trace.matches == 7 && trace.masked == 3 && trace.multiple == 2);
        assert(trace.context == 4 && trace.bypass == 3 && trace.fault == 2);
    }
}
#endif

static void streamSurvey() {
    using nx_radio::Streams;
    Streams t{};
    auto start = [&] { t.observe(0x20, 0x48000002); t.observe(0x24, 71); };
    start(); t.observe(0x800, 0x80001401); t.observe(0xc00, 5);
    assert(!t.complete(1, 70, false));
    t.observe(0x804, 0); assert(t.complete(1, 70, false) && t.matches == 2 && t.context == 2);
    start(); t.observe(0x800, 0); t.observe(0x804, 0x80000060); t.observe(0xc04, 70);
    assert(t.complete(1, 70, true) && !t.matches && !t.complete(1, 69, true) && !t.complete(1, 70, false));
    for (unsigned bad : {71u, 0x30000u, UINT32_MAX}) {
        start(); t.observe(0x800, 0x80000423); t.observe(0xc00, bad); t.observe(0x804, 0);
        assert(!t.complete(1, 70, false));
    }
    start(); t.observe(0x800, 0x80010041); t.observe(0xc00, 0x100ff);
    t.observe(0x804, 0x80000040); t.observe(0xc04, 4);
    assert(t.usb.hits == 2 && t.usb.mask == 1 && t.usb.type == 1 && !t.usb.bank && !t.usb.slot);
    assert(!t.matches && !t.ipa.hits);
    start(); t.observe(0x800, 0x800004a0); t.observe(0xc00, 71); assert(t.bad && !t.usb.hits);
    start(); t.observe(0x800, 0x80001401); t.observe(0xc04, 5); assert(t.bad);
    start(); t.observe(0x804, 0); assert(t.bad);
    t.observe(0x20, 0x48000081); assert(t.bad);
#ifdef NX_TEST_SHENG_UFS
    plannerTrace();
#endif
}

int main() {
    streamSurvey();
    pinSurvey();
    radio();
    constexpr unsigned allowed[] = {4, 4096, 32, 44, 56, 60, 72, 28, 84};
    static_assert(Count == 9 && Base == 0x16b000 && Size == 4100);
    Report r = {};
    unsigned fail = 0, changed = 0;
    auto run = [&]() {
        unsigned n = 0;
        auto read = [&](unsigned off) -> uint32_t {
            assert(off == allowed[n % Count] && off + 4 <= Size);
            ++n;
            if (fail == n) return UINT32_MAX;
            uint32_t value = off == 4 ? 0x80000001u : off == 4096 ? 1u : 0x80000000u;
            return n == changed ? value ^ 1 : value;
        };
        return inspect(read, r);
    };
    assert(run() == Status::Stable && r.reads == 18 && r.core == 0x80000001 && r.phy == 1 && r.off == 127);
    for (fail = 1; fail <= 18; ++fail)
        assert(run() == Status::Invalid && r.reads == fail && !r.core && !r.phy && !r.off);
    fail = 0;
    for (changed = 10; changed <= 18; ++changed)
        assert(run() == Status::Changed && r.reads == changed && !r.core && !r.phy && !r.off);
    assert(inspect([](unsigned) { return 0u; }, r) == Status::Invalid);
    for (unsigned i = 2; i < Count; ++i) {
        assert(inspect([&](unsigned off) { return off == allowed[i] ? 0x80000000u : 0u; }, r) == Status::Stable);
        assert(r.off == (1u << (i - 2)));
    }
}
