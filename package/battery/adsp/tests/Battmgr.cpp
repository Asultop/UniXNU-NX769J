// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Battmgr.h"
#include <cassert>
#include <cstring>

using nx769j_power::Battmgr;
using Result = Battmgr::Result;

// NX769J wire IDs and signed raw units from docs/official-vendor-drivers.md.
static constexpr struct {
    Battmgr::Field field;
    uint8_t opcode, property;
    int32_t value;
} readings[] = {
    {Battmgr::Capacity,    0x30,  4,       0},
    {Battmgr::Present,     0x30,  2,       1},
    {Battmgr::Status,      0x30,  0,       2},
    {Battmgr::UsbOnline,   0x32,  0,       0},
    {Battmgr::Voltage,     0x30,  7, 4045000},
    {Battmgr::Temperature, 0x30, 12,    -125},
    {Battmgr::Current,     0x30,  9, -643000},
    {Battmgr::Charge,      0x30, 14,   30000},
    {Battmgr::Full,        0x30, 17, 4900000},
    {Battmgr::Design,      0x30, 16, 5000000},
    {Battmgr::Cycles,      0x30, 15,     597},
};
static_assert(sizeof(readings) / sizeof(*readings) == Battmgr::Fields);

static void request(Battmgr &b, unsigned i, uint64_t now, uint64_t gen = 1) {
    uint8_t out[24];
    std::memset(out, 0xff, sizeof(out));
    const uint8_t expected[24] = {0x0a, 0x80, 0, 0, 1, 0, 0, 0, readings[i].opcode,
                                 0, 0, 0, 0, 0, 0, 0, readings[i].property};
    assert(b.request(gen, now, out, sizeof(out)) == 24);
    assert(!std::memcmp(out, expected, sizeof(out)));
    assert(!b.request(gen, now, out, sizeof(out)));
}

static Result answer(Battmgr &b, unsigned i, uint64_t now, uint64_t gen, int32_t value, uint8_t error = 0) {
    const uint32_t v = uint32_t(value);
    const uint8_t data[24] = {0x0a, 0x80, 0, 0, 1, 0, 0, 0, readings[i].opcode, 0, 0, 0,
                              readings[i].property, 0, 0, 0, uint8_t(v), uint8_t(v >> 8),
                              uint8_t(v >> 16), uint8_t(v >> 24), 0, 0, 0, error};
    return b.receive(gen, now, data, sizeof(data));
}

static Result reply(Battmgr &b, unsigned i, uint64_t now, uint64_t gen = 1) {
    return answer(b, i, now, gen, readings[i].value);
}

static void exchange(Battmgr &b, unsigned first, unsigned end, uint64_t now, uint64_t gen = 1) {
    for (unsigned i = first; i < end; ++i) {
        request(b, i, now, gen);
        assert(reply(b, i, now, gen) == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
    }
}

static void completeCycle() {
    Battmgr b;
    assert(!b.begin(1) && !b.fresh(1, 0));
    assert(b.connect(1) && b.begin(1) && !b.begin(1));
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        assert(!b.fresh(1, i));
        request(b, i, i);
        assert(reply(b, i, i) == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
    }
    const auto *s = b.fresh(1, 20);
    assert(s && s->sampledMs == 0);
    for (const auto &r : readings)
        assert(s->has(r.field) && s->value[r.field] == r.value);
    assert(!b.fresh(1, 9) && !b.fresh(2, 20));
    assert(b.fresh(1, 15000) && !b.fresh(1, 15001));
}

static void slowCycle() {
    Battmgr b;
    assert(b.connect(1) && b.begin(1));
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        request(b, i, 1600 * i);
        reply(b, i, 1600 * i + 1);
    }
    assert(!b.fresh(1, 16001)); // Finishing optional reads cannot renew capacity.
}

static void linkChanges() {
    Battmgr b;
    assert(!b.connect(0) && b.connect(1) && b.begin(1));
    request(b, 0, 10);
    b.disconnect(1);
    assert(!b.connect(1) && !b.begin(1) && reply(b, 0, 11) == Result::Ignored);
    assert(b.connect(2) && b.begin(2));
    request(b, 0, 20, 2);
    b.disconnect(1);
    assert(!b.connect(1) && !b.connect(2));
    assert(reply(b, 0, 3000, 1) == Result::Ignored); // Same GET. Old channel cannot advance time.
    assert(reply(b, 0, 19, 2) == Result::Ignored);
    assert(reply(b, 0, 22, 2) == Result::Next);
    exchange(b, 1, Battmgr::Fields, 23, 2);
    assert(b.fresh(2, 23) && !b.fresh(1, 23));
    assert(b.connect(3) && !b.fresh(2, 23) && !b.fresh(3, 23));
    assert(!b.begin(2) && b.begin(3));
    request(b, 0, 30, 3);
    assert(b.connect(4) && b.begin(4));
    request(b, 0, 30, 4);
    assert(reply(b, 0, 31, 3) == Result::Ignored);
    assert(reply(b, 0, 31, 4) == Result::Next);
}

static void rejectedReadings() {
    const int32_t invalid[] = {10001, 2, 0, -1, 0, -4001, INT32_MIN, -1, 0, 0, 10001};
    static_assert(sizeof(invalid) / sizeof(*invalid) == Battmgr::Fields);
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        for (unsigned error = 0; error <= 1; ++error) {
            Battmgr b;
            assert(b.connect(1) && b.begin(1));
            exchange(b, 0, Battmgr::Fields, 0);
            assert(b.fresh(1, 0) && b.begin(1));
            exchange(b, 0, i, 1);
            request(b, i, 1);
            const auto rc = answer(b, i, 1, 1, error ? readings[i].value : invalid[i], uint8_t(error));
            assert(rc == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
            if (i <= Battmgr::UsbOnline) assert(!b.fresh(1, 1));
            exchange(b, i + 1, Battmgr::Fields, 2);
            const auto *s = b.fresh(1, 2);
            if (i <= Battmgr::UsbOnline) assert(!s);
            else assert(s && s->sampledMs == 1 && !s->has(readings[i].field));
            assert(b.begin(1)); // Explicit errors have a reply, unlike timeouts.
            exchange(b, 0, Battmgr::Fields, 3);
            assert(b.fresh(1, 3) && b.fresh(1, 3)->has(readings[i].field));
        }
    }
}

static void rawUnitsAndExpiry() {
    Battmgr b;
    assert(b.connect(1) && b.begin(1));
    exchange(b, 0, Battmgr::Fields, 10);
    assert(b.begin(1));
    request(b, 0, 11);
    assert(answer(b, 0, 12, 1, 8719) == Result::Next);
    const auto *old = b.fresh(1, 12);
    assert(old && old->value[Battmgr::Capacity] == 0); // Still the previous complete cycle.
    exchange(b, 1, Battmgr::Voltage, 13);
    request(b, Battmgr::Voltage, 13);
    assert(answer(b, Battmgr::Voltage, 14, 1, 8090123) == Result::Next);
    exchange(b, Battmgr::Temperature, Battmgr::Fields, 15);
    const auto *s = b.fresh(1, 15012);
    assert(s && s->value[Battmgr::Capacity] == 8719 && s->value[Battmgr::Voltage] == 8090123);
    assert(!b.fresh(1, 15013));
    assert(!b.fresh(1, 15012)); // A clock rollback must not revive an expired reading.
    assert(b.begin(1));
    request(b, 0, UINT64_MAX - 5);
    assert(reply(b, 0, 2) == Result::Ignored);
    assert(reply(b, 0, UINT64_MAX) == Result::Next);
}

static void requiredTimeout() {
    Battmgr b;
    assert(b.connect(1) && b.begin(1));
    exchange(b, 0, Battmgr::Fields, 1);
    assert(b.begin(1));
    request(b, 0, 2);
    assert(b.timeout(1, 2001) == Result::Ignored);
    assert(reply(b, 0, 2001) == Result::Next);
    request(b, 1, 2001);
    assert(b.fresh(1, 4000) && !b.fresh(1, 4001));
    assert(reply(b, 1, 4000) == Result::Ignored);
    assert(reply(b, 1, 4001) == Result::Reconnect); // Deadline reached before the timer ran.
    assert(!b.begin(1) && !b.connect(1) && !b.fresh(1, 4002));
    assert(reply(b, 1, 4002) == Result::Ignored);
    assert(b.connect(2) && b.begin(2));
    request(b, 0, 4002, 2);
    assert(b.timeout(1, 6002) == Result::Ignored);
    assert(b.timeout(2, 6002) == Result::Reconnect);
    assert(!b.begin(2) && reply(b, 0, 6003, 2) == Result::Ignored);
}

static void optionalTimeout() {
    Battmgr b;
    assert(b.connect(1) && b.begin(1));
    exchange(b, 0, Battmgr::Voltage, 0);
    request(b, Battmgr::Voltage, 0);
    assert(b.timeout(1, 2000) == Result::Next);
    assert(b.timeout(1, 2000) == Result::Ignored);
    request(b, Battmgr::Temperature, 2000);
    assert(reply(b, Battmgr::Voltage, 2001) == Result::Ignored);
    assert(reply(b, Battmgr::Temperature, 2002) == Result::Next);
    exchange(b, Battmgr::Current, Battmgr::Cycles, 2002);
    request(b, Battmgr::Cycles, 2002);
    assert(reply(b, Battmgr::Cycles, 4003) == Result::Done);
    const auto *s = b.fresh(1, 4003);
    assert(s && s->sampledMs == 0 && !s->has(Battmgr::Voltage) && !s->has(Battmgr::Cycles));
    assert(b.begin(1));
    exchange(b, 0, Battmgr::Voltage, 5000);
    assert(reply(b, Battmgr::Voltage, 5000) == Result::Ignored);
    exchange(b, Battmgr::Temperature, Battmgr::Design, 5000);
    request(b, Battmgr::Design, 5000);
    assert(reply(b, Battmgr::Design, 5000) == Result::Done);
    assert(b.fresh(1, 5000) && !b.fresh(1, 5000)->has(Battmgr::Voltage));
    assert(b.connect(2) && b.begin(2));
    exchange(b, 0, Battmgr::Fields, 6000, 2); // Both properties return on reconnect.
}

static void frameChecks() {
    Battmgr b;
    uint8_t buf[146];
    std::memset(buf, 0xa5, sizeof(buf));
    uint8_t *p = buf + 1; // GLINK payload need not be word aligned.
    assert(b.connect(1) && b.begin(1));
    assert(!b.request(1, 1, nullptr, 24) && !b.request(2, 1, p, 24));
    for (unsigned n = 0; n < 24; ++n) assert(!b.request(1, 1, p, n));
    assert(reply(b, 0, 1) == Result::Ignored && !b.begin(1));
    assert(b.request(1, 1, p, 144) == 24 && buf[0] == 0xa5 && p[24] == 0xa5);
    p[12] = 4;
    p[16] = 0;
    assert(b.receive(1, 1, nullptr, 24) == Result::Ignored);
    for (unsigned n = 0; n <= 144; ++n)
        if (n != 24) assert(b.receive(1, 1, p, n) == Result::Ignored);
    for (unsigned j = 0; j < 16; ++j) {
        p[j] ^= 3; // Includes type 2 with the right length and property.
        assert(b.receive(1, 3000, p, 24) == Result::Ignored);
        p[j] ^= 3;
    }
    assert(b.receive(1, 1, p, 24) == Result::Next);
    assert(b.receive(1, 1, p, 24) == Result::Ignored);
    exchange(b, 1, Battmgr::UsbOnline, 2);
    request(b, Battmgr::UsbOnline, 3);
    assert(reply(b, Battmgr::Status, 4) == Result::Ignored); // Battery and USB both use ID 0.
    assert(reply(b, Battmgr::UsbOnline, 4) == Result::Next);
}

static void requiredOnly() {
    Battmgr b;
    assert(b.connect(1) && b.begin(1));
    exchange(b, 0, Battmgr::Voltage, 0);
    for (unsigned i = Battmgr::Voltage; i < Battmgr::Fields; ++i) {
        const uint64_t now = 2000 * (i - Battmgr::Voltage);
        request(b, i, now);
        assert(b.timeout(1, now + 2000) == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
    }
    const auto *s = b.fresh(1, 14000);
    assert(s && s->valid == Battmgr::Required && s->sampledMs == 0);
    assert(b.begin(1));
    exchange(b, 0, Battmgr::UsbOnline, 15000);
    request(b, Battmgr::UsbOnline, 15000);
    assert(reply(b, Battmgr::UsbOnline, 15001) == Result::Done);
    s = b.fresh(1, 15001);
    assert(s && s->valid == Battmgr::Required && s->sampledMs == 15000);
}

static void notifications() {
    Battmgr b;
    uint8_t note[24] = {0x0a, 0x80, 0, 0, 2, 0, 0, 0, 7, 0, 0, 0, 0x30};
    assert(b.connect(1));
    assert(b.receive(1, 0, note, 16) == Result::Notification && !b.fresh(1, 0));
    assert(b.begin(1));
    request(b, 0, 1);
    assert(b.receive(2, 1, note, 16) == Result::Ignored);
    for (unsigned n = 0; n <= 24; ++n)
        if (n != 16) assert(b.receive(1, 1, note, n) == Result::Ignored);
    for (unsigned i = 0; i < 16; ++i) {
        note[i] ^= 3;
        assert(b.receive(1, 1, note, 16) == Result::Ignored);
        note[i] ^= 3;
    }
    note[12] = 0x32;
    assert(b.receive(1, 1000, note, 16) == Result::Notification);
    note[12] = 0x80;
    assert(b.receive(1, 2000, note, 16) == Result::Notification);
    assert(b.timeout(1, 2001) == Result::Reconnect); // No advance or deadline extension.
    assert(b.receive(1, 2002, note, 16) == Result::Ignored);
}

static void androidUnits() {
    Battmgr::Sample s{};
    s.sampledMs = 42;
    for (const auto &r : readings) {
        s.valid |= 1u << r.field;
        s.value[r.field] = r.value;
    }
    Battmgr::Supply out{};
    constexpr int cases[][4] = {{49,0,-4,0}, {50,1,-5,-1}, {9950,100,5,1},
                                          {10000,100,-125,-13}, {0,0,0,0}};
    for (const auto &v : cases) {
        s.value[Battmgr::Capacity] = v[0];
        s.value[Battmgr::Temperature] = v[2];
        assert(s.supply(42 + Battmgr::FreshMs, out) && out.valid == s.valid);
        assert(out.value[Battmgr::Capacity] == v[1] && out.value[Battmgr::Temperature] == v[3]);
        assert(out.value[Battmgr::Voltage] == 4045000 && out.value[Battmgr::Current] == -643000);
        assert(s.value[Battmgr::Temperature] == v[2] && s.value[Battmgr::Capacity] == v[0]);
    }
    assert(!s.supply(41, out) && !out.valid);
    assert(!s.supply(43 + Battmgr::FreshMs, out) && !out.valid);
    s.value[Battmgr::Temperature] = INT32_MIN;
    assert(s.supply(42, out) && !out.has(Battmgr::Temperature));
    s.value[Battmgr::Status] = 0;
    assert(!s.supply(42, out) && !out.valid);
    s.value[Battmgr::Status] = 4;
    s.valid &= ~(1u << Battmgr::Present);
    assert(!s.supply(42, out) && !out.valid);
}

int main() {
    androidUnits();
    completeCycle();
    slowCycle();
    linkChanges();
    rejectedReadings();
    rawUnitsAndExpiry();
    requiredTimeout();
    optionalTimeout();
    requiredOnly();
    frameChecks();
    notifications();
}
