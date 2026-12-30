// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Battmgr.h"
#include "../../Nx769jBatteryTransport.h"
#include <cassert>
#include <cstring>
#include <initializer_list>

using nx769j_power::Battmgr;
using Result = Battmgr::Result;
static_assert(Battmgr::Required == 0xff);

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
    {Battmgr::Current,     0x30,  9,  643000},
    {Battmgr::Charge,      0x30, 14,   30000},
    {Battmgr::Full,        0x30, 17, 4900000},
    {Battmgr::Design,      0x30, 16, 5000000},
    {Battmgr::Cycles,      0x30, 15,     597},
    {Battmgr::ChargeType,  0x30,  3,       2},
    {Battmgr::BatteryMaxVoltage, 0x30, 8, 9000000},
    {Battmgr::Health,      0x30,  1,       1},
    {Battmgr::TimeToFull,  0x30, 19,    7200},
    {Battmgr::TimeToEmpty, 0x30, 20,       0},
    {Battmgr::UsbVoltage,  0x32,  1, 9000000},
    {Battmgr::UsbCurrent,  0x32,  3, 1500000},
    {Battmgr::UsbVoltageMax, 0x32, 2, 9000000},
    {Battmgr::UsbCurrentMax, 0x32, 4, 3000000},
    {Battmgr::UsbInputCurrentLimit, 0x32, 5, 2000000},
    {Battmgr::UsbType,     0x32,  6,       6},
    {Battmgr::UsbAdapterType, 0x32, 7,     6},
    {Battmgr::UsbTemperature, 0x32, 10, 3100},
    {Battmgr::UsbRealType, 0x32, 11,       8},
    {Battmgr::UsbTypeCCompliant, 0x32, 12, 1},
    {Battmgr::UsbSuspend,  0x32, 14,       0},
    {Battmgr::UsbPresent,  0x32, 15,       1},
    {Battmgr::TypeCOrientation, 0x30, 29,  1},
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
    const auto *s = b.fresh(1, 100);
    assert(s && s->sampledMs == 0);
    for (const auto &r : readings)
        assert(s->has(r.field) && s->value[r.field] == r.value);
    assert(!b.fresh(1, 9) && !b.fresh(2, 100));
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
    const int32_t invalid[] = {
        10001, 2, 0, -1, 0, -4001, INT32_MIN, -1, 0, 0, 10001,
        -1, 0, 0x100, -1, -1, -1, INT32_MIN, -1, -1, -1, 0x10000,
        0x10000, -4001, 0x83, 2, 2, 2, 0x10000
    };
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
            if (i <= Battmgr::Charge) assert(!b.fresh(1, 1));
            exchange(b, i + 1, Battmgr::Fields, 2);
            const auto *s = b.fresh(1, 2);
            if (i <= Battmgr::Charge) assert(!s);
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
    for (unsigned i = 0; i <= Battmgr::Charge; ++i) {
        Battmgr b;
        assert(b.connect(1) && b.begin(1));
        exchange(b, 0, i, 0);
        request(b, i, 0);
        assert(b.timeout(1, Battmgr::TimeoutMs) == Result::Reconnect);
        assert(!b.begin(1) && !b.fresh(1, Battmgr::TimeoutMs));
    }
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
    exchange(b, 0, Battmgr::Full, 0);
    request(b, Battmgr::Full, 0);
    assert(b.timeout(1, 2000) == Result::Next);
    assert(b.timeout(1, 2000) == Result::Ignored);
    request(b, Battmgr::Design, 2000);
    assert(reply(b, Battmgr::Full, 2001) == Result::Ignored);
    assert(reply(b, Battmgr::Design, 2002) == Result::Next);
    request(b, Battmgr::Cycles, 2002);
    assert(b.timeout(1, 4002) == Result::Next);
    exchange(b, Battmgr::ChargeType, Battmgr::Fields, 4003);
    const auto *s = b.fresh(1, 4003);
    assert(s && s->sampledMs == 0 && !s->has(Battmgr::Full) && !s->has(Battmgr::Cycles));
    assert(b.begin(1));
    exchange(b, 0, Battmgr::Full, 5000);
    assert(reply(b, Battmgr::Full, 5000) == Result::Ignored);
    request(b, Battmgr::Design, 5000);
    assert(b.timeout(1, 7000) == Result::Next);
    exchange(b, Battmgr::ChargeType, Battmgr::Fields, 7000);
    assert(b.fresh(1, 7000) && !b.fresh(1, 7000)->has(Battmgr::Full));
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
    exchange(b, 0, Battmgr::Full, 0);
    uint64_t now = 0;
    for (unsigned i = Battmgr::Full; i < Battmgr::Fields; ++i) {
        request(b, i, now);
        assert(b.timeout(1, now + 2000) == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
        now += 2000;
    }
    // The first cycle cannot publish a sample that aged out while optional
    // fields were timing out. The failed fields are disabled for this channel.
    assert(!b.fresh(1, now));
    assert(b.begin(1));
    exchange(b, 0, Battmgr::Charge, now + 1);
    request(b, Battmgr::Charge, now + 1);
    assert(reply(b, Battmgr::Charge, now + 1) == Result::Done);
    const auto *s = b.fresh(1, now + 1);
    assert(s && s->valid == Battmgr::Required && s->sampledMs == now + 1);
    nx769j_battery_state state{};
    assert(nx769j_power::batteryStateFromSample(*s, now + 1, state));
    assert(state.charge_uah == 30000 && !state.full_uah && !state.design_uah);
    assert(!state.external && !state.usb_type && !state.usb_voltage_uv);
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

static void chargerView() {
    Battmgr::Sample s{};
    s.sampledMs = 42;
    for (const auto &r : readings) {
        s.valid |= 1u << r.field;
        s.value[r.field] = r.value;
    }
    s.value[Battmgr::UsbOnline] = 1;
    s.value[Battmgr::Status] = 1;
    Battmgr::Sample::Charger out{};
    assert(s.charger(42, out));
    assert(out.valid == s.valid && out.external_known && out.external_connected);
    assert(out.status_known && out.charging && !out.fully_charged && !out.suspended);
    assert(out.status == 1 && out.usb_type == 6 && out.adapter_type == 6);
    assert(out.real_type == 8 && out.effective_type == 8);
    assert(out.battery_ma == 643 && out.input_mv == 9000 && out.input_ma == 1500);
    assert(out.input_max_mv == 9000 && out.input_max_ma == 3000 && out.input_limit_ma == 2000);
    assert(out.input_temperature == 310 && out.typec_compliant == 1 && out.typec_orientation == 1);

    s.value[Battmgr::Status] = 1;
    assert(s.charger(42, out) && out.charging);
    s.value[Battmgr::Status] = 4;
    assert(s.charger(42, out) && out.fully_charged && !out.charging);
    s.value[Battmgr::Status] = 3;
    s.value[Battmgr::Capacity] = 10000;
    assert(s.charger(42, out) && !out.fully_charged && !out.charging);
    s.value[Battmgr::UsbPresent] = 0;
    assert(s.charger(42, out) && !out.external_connected && !out.charging && !out.fully_charged);
    assert(!out.effective_type && !out.input_mv && !out.input_ma && !out.input_limit_ma);

    s.value[Battmgr::UsbPresent] = 1;
    s.valid &= ~(1u << Battmgr::UsbRealType);
    s.valid &= ~(1u << Battmgr::UsbAdapterType);
    assert(s.charger(42, out) && out.effective_type == s.value[Battmgr::UsbType]);
    assert(!s.charger(Battmgr::FreshMs + 43, out));
    s.sampledMs = 43;
    assert(!s.charger(42, out));
    s.sampledMs = 42;
    s.valid &= ~(1u << Battmgr::UsbOnline);
    assert(!s.charger(42, out) && !out.valid);
}

static void transportState() {
    Battmgr::Sample sample{};
    sample.sampledMs = 42;
    for (const auto &r : readings) {
        sample.valid |= 1u << r.field;
        sample.value[r.field] = r.value;
    }
    sample.value[Battmgr::Capacity] = 6825;
    sample.value[Battmgr::UsbOnline] = 1;
    sample.value[Battmgr::Status] = 1;
    nx769j_battery_state state{};
    assert(nx769j_power::batteryStateFromSample(sample, 42, state));
    assert(state.size == sizeof(state) && state.percent_hundredths == 6825);
    assert(state.voltage_uv == 4045000 && state.current_ua == 643000);
    assert(state.temperature_hundredths == -125 && state.present == 1);
    assert(state.external == 1 && state.status == 1);
    assert(state.charge_uah == 30000 && state.full_uah == 4900000 && state.design_uah == 5000000);
    assert(state.cycles == 597 && state.usb_type == 6 && state.usb_adap_type == 6);
    assert(state.usb_real_type == 8 && state.usb_voltage_uv == 9000000);
    assert(state.usb_current_ua == 1500000 && state.usb_volt_max_uv == 9000000);
    assert(state.usb_curr_max_ua == 3000000 && state.usb_icl_ua == 2000000);
    assert(state.usb_temp_deci_c == 310 && state.usb_typec_compliant == 1);
    assert(state.typec_cc_orient == 1);
    assert(nx769j_power::batteryCurrentUaFromAndroid(20000000) == 20000000);
    assert(nx769j_power::batteryCurrentUaFromAndroid(-125000) == -125000);
    assert(nx769j_power::batteryCurrentUaFromAndroid(INT32_MIN) == INT32_MIN);
    assert(nx769j_power::batteryCurrentUaFromAndroid(INT32_MAX) == INT32_MAX);
    sample.value[Battmgr::UsbPresent] = 0;
    assert(nx769j_power::batteryStateFromSample(sample, 42, state));
    assert(!state.external && !state.usb_type && !state.usb_voltage_uv && !state.usb_icl_ua);
    sample.value[Battmgr::UsbOnline] = 1;
    sample.value[Battmgr::UsbPresent] = 1;
    assert(!nx769j_power::batteryStateFromSample(sample, Battmgr::FreshMs + 43, state));
}

static void chargeDirection() {
    // First PPS sysfs capture from out/r25/android-charge/charge.jsonl.
    // Capacity and temperature use representative pre-rounding wire units.
    Battmgr::Sample s{42, Battmgr::Required, {2600, 1, 1, 1, 8389000, 4260, 4533000, 866000}};
    Battmgr::Sample::Charger c{};
    nx769j_battery_state state{};
    assert(s.charger(42, c) && c.charging && c.external_connected && !c.fully_charged);
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.status == 1);
    assert(state.charge_uah == 866000 && state.current_ua == 4533000);
    for (unsigned i = 0; i <= Battmgr::Charge; ++i) {
        s.valid &= ~(1u << i);
        assert(!nx769j_power::batteryStateFromSample(s, 42, state) && !state.size);
        s.valid |= 1u << i;
    }
    s.valid |= (1u << Battmgr::UsbCurrent) | (1u << Battmgr::UsbVoltage) |
               (1u << Battmgr::UsbSuspend) | (1u << Battmgr::UsbPresent);
    s.value[Battmgr::UsbVoltage] = 16939000;
    s.value[Battmgr::UsbPresent] = 1;
    assert(s.charger(42, c) && c.charging && !c.input_ma && c.battery_ma == 4533);
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.status == 1);
    assert(state.usb_voltage_uv == 16939000 && !state.usb_current_ua);

    s.value[Battmgr::UsbSuspend] = 1;
    assert(s.charger(42, c) && c.external_connected && c.suspended && !c.charging);
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.external && state.status == 3);
    assert(s.value[Battmgr::Status] == 1 && state.current_ua == 4533000);
    s.value[Battmgr::UsbSuspend] = 0;
    s.value[Battmgr::UsbCurrent] = 1234567;
    s.value[Battmgr::Current] = 0;
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.status == 3);
    assert(state.usb_current_ua == 1234567);
    s.value[Battmgr::Current] = -644123;
    assert(s.charger(42, c) && !c.charging && c.battery_ma == -644);
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.status == 3);
    assert(state.current_ua == -644123 && state.external);
    s.value[Battmgr::Status] = 2;
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && state.status == 2);
    s.value[Battmgr::Current] = 500;
    s.value[Battmgr::Status] = 1;
    s.value[Battmgr::Capacity] = 9950;
    assert(s.charger(42, c) && c.charging && !c.fully_charged);
    s.value[Battmgr::Capacity] = 10000;
    assert(s.charger(42, c) && c.charging && !c.fully_charged);
    s.value[Battmgr::Status] = 4;
    assert(s.charger(42, c) && !c.charging && c.fully_charged);
    s.value[Battmgr::Present] = 0;
    assert(s.charger(42, c) && !c.charging && !c.fully_charged);
    s.value[Battmgr::Status] = 1;
    assert(s.charger(42, c) && !c.charging && !c.fully_charged);
    s.value[Battmgr::Present] = 1;
    s.value[Battmgr::UsbOnline] = 0;
    assert(nx769j_power::batteryStateFromSample(s, 42, state) && !state.external && state.status == 3);
    assert(!state.usb_current_ua && !state.usb_voltage_uv);
}

static void counterIntervals() {
    Battmgr b;
    Battmgr::ChargeInterval span{};
    uint64_t gen = 1;
    assert(b.connect(gen));
    const uint8_t change[16] = {0x0a,0x80,0,0, 2,0,0,0, 7,0,0,0, 0x32,0,0,0};
    enum Flag { Short, Full, Interrupted, Rejected, Suspended, Absent, NoUsb };
    auto cycle = [&](uint64_t start, int ua, int uah, Flag flag = Short, bool sameTime = false) {
        assert(b.begin(gen) && !b.chargeInterval(gen,start,span) && !span.deltaUah);
        const bool all = flag == Full || flag == Suspended;
        const unsigned count = all ? unsigned(Battmgr::Fields) : Battmgr::Charge+1u;
        for (unsigned i=0; i<count; ++i) {
            const uint64_t when = start + (sameTime ? 0u : i);
            request(b,i,when,gen);
            int value = readings[i].value;
            if (i == Battmgr::Present) value = flag != Absent;
            if (i == Battmgr::Status) value = ua < 0 ? 2 : 1;
            if (i == Battmgr::UsbOnline) value = flag != NoUsb;
            if (i == Battmgr::Current) value = ua;
            if (i == Battmgr::Charge) value = uah;
            if (i == Battmgr::UsbSuspend) value = flag == Suspended;
            if (i == Battmgr::Voltage && flag == Interrupted)
                assert(b.receive(gen,when,change,sizeof(change)) == Result::Notification);
            const auto rc = answer(b,i,when,gen,value,flag == Rejected && i == Battmgr::Voltage);
            assert(rc == (i+1 == Battmgr::Fields ? Result::Done : Result::Next));
        }
        if (!all) assert(b.finishOptional(gen,start+(sameTime ? 0u : count))==Result::Done);
    };
    cycle(100,4533000,866000,Full);
    assert(!b.chargeInterval(gen,130,span));
    cycle(2100,4500000,868000);
    assert(b.chargeInterval(gen,2110,span));
    assert(span.fromMs==107 && span.toMs==2107 && span.deltaUah==2000);
    assert(span.fromUa==4533000 && span.toUa==4500000);
    assert(!b.chargeInterval(gen+1,2111,span) && !span.deltaUah);
    assert(!b.chargeInterval(gen,2100,span));
    assert(b.chargeInterval(gen,100+Battmgr::FreshMs,span));
    assert(!b.chargeInterval(gen,101+Battmgr::FreshMs,span) && !span.toMs);
    cycle(16000,-411000,867000);
    assert(!b.chargeInterval(gen,16009,span));
    cycle(18000,-372000,866901,Full);
    assert(b.chargeInterval(gen,18030,span) && span.deltaUah==-99);
    assert(b.receive(gen,18031,change,sizeof(change))==Result::Notification);
    assert(!b.chargeInterval(gen,18032,span));
    cycle(19000,-372000,866802);
    assert(!b.chargeInterval(gen,19009,span));
    cycle(20000,-372000,866802); // a plateau gives no direction
    assert(!b.chargeInterval(gen,20009,span));
    cycle(21000,-372000,866900); // rising while discharging
    assert(!b.chargeInterval(gen,21009,span));
    cycle(22000,500,866901,Short,true);
    cycle(22000,500,866902,Short,true); // no elapsed time
    assert(!b.chargeInterval(gen,22000,span));
    uint64_t t=23000;
    for (auto bad : {Interrupted,Rejected,Suspended,Absent,NoUsb}) {
        cycle(t,500,866910,bad);
        assert(!b.chargeInterval(gen,t+50,span));
        cycle(t+100,500,866920);
        assert(!b.chargeInterval(gen,t+150,span));
        cycle(t+200,500,866921);
        assert(b.chargeInterval(gen,t+250,span) && span.deltaUah==1);
        t+=1000;
    }
    b.disconnect(gen);
    assert(!b.chargeInterval(gen,t,span) && !span.deltaUah);
    ++gen;
    assert(b.connect(gen));
    cycle(t,500,866922);
    assert(!b.chargeInterval(gen,t+10,span));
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
        assert(out.value[Battmgr::Voltage] == 4045000 && out.value[Battmgr::Current] == 643000);
        assert(s.value[Battmgr::Temperature] == v[2] && s.value[Battmgr::Capacity] == v[0]);
    }
    assert(!s.supply(41, out) && !out.valid);
    assert(!s.supply(43 + Battmgr::FreshMs, out) && !out.valid);
    s.value[Battmgr::Temperature] = INT32_MIN;
    assert(!s.supply(42, out) && !out.valid);
    s.value[Battmgr::Temperature] = 0;
    s.value[Battmgr::Status] = 0;
    assert(!s.supply(42, out) && !out.valid);
    s.value[Battmgr::Status] = 4;
    s.valid &= ~(1u << Battmgr::Present);
    assert(!s.supply(42, out) && !out.valid);
}

int main() {
    chargerView();
    transportState();
    chargeDirection();
    counterIntervals();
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
