// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550B SCPQ status and QBG scale. See docs/official-charger-status.md.
#pragma once
#include <stdint.h>

namespace nx769j_scpq {
// One APID per register. Width is part of the allowlist.
enum Field : unsigned {
    Identity, State, Path, Dc, Usb, Selector, Plug, Reason, Watchdog, Command, Status0f,
    BatifIdentity, BatifTemp, Count
};
struct Register { unsigned ppid, offset, bytes; };
constexpr Register Registers[Count] = {
    {0x725, 0x04, 2}, {0x726, 0x06, 2}, {0x727, 0x0b, 1},
    {0x72a, 0x10, 1}, {0x72b, 0x0b, 1}, {0x086, 0xbf, 1},
    {0x72b, 0x09, 1}, {0x726, 0x0a, 1}, {0x726, 0x94, 2},
    // Single-byte command readback and status. No pet or IRQ register.
    {0x726, 0x46, 1}, {0x726, 0x0f, 1},
    // Optional BATIF identity and temperature flags. See docs/official-charger-inhibit.md.
    {0x728, 0x04, 2}, {0x728, 0x0d, 1},
};
constexpr uint16_t Expected = 0xa802;
constexpr uint16_t ExpectedBatif = 0xab02;
constexpr int Unknown = -1;

struct Snapshot {
    uint16_t state;
    uint8_t path, dc, usb;
    int selector = Unknown, plug = Unknown, reason = Unknown, watchdog = Unknown;
    int command = Unknown, status0f = Unknown, batifTemp = Unknown;

    int plugged() const { return plug == Unknown ? Unknown : int(bool(plug & 0x20)); }
    int commandEnabled() const { return command == Unknown ? Unknown : command & 1; }
    // Neither the status bit nor the timer codes establish watchdog expiry.
    int status0fBit0() const { return status0f == Unknown ? Unknown : status0f & 1; }
    int barkCode() const { return watchdog == Unknown ? Unknown : (watchdog >> 8) & 0x1f; }
    int biteCode() const { return watchdog == Unknown ? Unknown : (watchdog >> 13) & 7; }
    bool usbValid() const { return usb & 0x20; }
    bool usbSuspended() const { return path & 0x08; }
    bool dcValid() const { return dc & 1; }
    bool recheck() const { return state & 0x1000; }
    // Follow the firmware priority for simultaneous flags. The QBG thermal
    // check tests codes 1 and 2 for battery zero in JEITA modes 1 and 2.
    int batteryTempCode() const {
        if (batifTemp == Unknown) return Unknown;
        if (batifTemp & 0x10) return 1;
        if (batifTemp & 0x02) return 2;
        if (batifTemp & 0x08) return 3;
        if (batifTemp & 0x04) return 4;
        return 0;
    }
    const char *source() const {
        return (path & 3) == 2 ? "usb" : (path & 3) == 3 ? "wireless" : "unknown";
    }
    const char *phase() const {
        static const char *const names[] = {
            "INHIBIT", "TRICKLE", "PRECHG", "FULLON", "TAPER", "TERMINATION", "PAUSE", "DISABLED"
        };
        return names[state & 7];
    }
};

enum Status : unsigned { Ok, Transport, WrongIdentity, Changed };

// Failed optional reads leave independent charger status available.
template<class Read> Status snapshot(Read read, Snapshot &out) {
    out = {};
    uint16_t id, state, path, dc, usb;
    if (!read(Identity, id)) return Transport;
    if (id != Expected) return WrongIdentity;
    if (!read(State, state) || !read(Path, path) || !read(Dc, dc) || !read(Usb, usb)) return Transport;
    auto optional = [&](Field field) {
        uint16_t raw;
        return read(field, raw) ? int(raw) : Unknown;
    };
    out = {state, uint8_t(path), uint8_t(dc), uint8_t(usb), optional(Selector),
           optional(Plug), optional(Reason), optional(Watchdog), optional(Command), optional(Status0f)};
    if (optional(BatifIdentity) == ExpectedBatif) out.batifTemp = optional(BatifTemp);
    return Ok;
}

// Bracket the gauge transaction. Discard a mixed sample, including changes
// in status bits whose significance is unknown. Never retry within a tick.
template<class Read, class Gauge> Status sample(Read read, Gauge gauge, Snapshot &out) {
    Snapshot before, after;
    out = {};
    auto status = snapshot(read, before);
    gauge();
    if (status != Ok) return status;
    status = snapshot(read, after);
    if (status != Ok) return status;
    if (before.state != after.state || before.path != after.path ||
        before.dc != after.dc || before.usb != after.usb) return Changed;
    if (before.selector != after.selector) after.selector = Unknown;
    if (before.plug != after.plug) after.plug = Unknown;
    if (before.reason != after.reason) after.reason = Unknown;
    if (before.watchdog != after.watchdog) after.watchdog = Unknown;
    if (before.command != after.command) after.command = Unknown;
    if (before.status0f != after.status0f) after.status0f = Unknown;
    if (before.batifTemp != after.batifTemp) after.batifTemp = Unknown;
    out = after;
    return Ok;
}
} // namespace nx769j_scpq
