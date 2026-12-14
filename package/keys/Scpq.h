// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550B SCPQ status and QBG scale. See docs/official-charger-status.md.
#pragma once
#include <stdint.h>

namespace nx769j_scpq {
// One APID per register. Width is part of the allowlist.
enum Field : unsigned {
    Identity, State, Path, Dc, Usb, Selector, Plug, Reason, Watchdog, Command, Status0f,
    BatifIdentity, BatifTemp, BatifRt, FastTimer, DcdcIdentity, DcdcRt, IclMax, IclFinal,
    MiscIdentity, MiscTemp, UsbinIdentity, UsbinRt, Count
};
struct Register { unsigned ppid, offset, bytes; };
constexpr Register Registers[Count] = {
    {0x725, 0x04, 2}, {0x726, 0x06, 2}, {0x727, 0x0b, 1},
    {0x72a, 0x10, 1}, {0x72b, 0x0b, 1}, {0x086, 0xbf, 1},
    {0x72b, 0x09, 1}, {0x726, 0x0a, 1}, {0x726, 0x94, 2},
    // Single-byte command readback and status. No watchdog service.
    {0x726, 0x46, 1}, {0x726, 0x0f, 1},
    // Optional BATIF identity and temperature flags. See docs/official-charger-inhibit.md.
    {0x728, 0x04, 2}, {0x728, 0x0d, 1},
    // BATIF real-time status only. See docs/official-charge-inhibit.md.
    {0x728, 0x10, 1},
    // Fast-charge timer config, DCDC real-time status and MISC temperature range.
    // See docs/official-charger-transition.md. No latched or clear registers.
    {0x726, 0x90, 1}, {0x727, 0x04, 2}, {0x727, 0x10, 1},
    // DCDC ICLMax and ICLFinal from the firmware status block. See docs/official-input-current.md.
    {0x727, 0x06, 1}, {0x727, 0x09, 1},
    {0x72c, 0x04, 2}, {0x72c, 0x08, 1},
    // USBIN real-time status only. See docs/official-scpq-faults.md.
    {0x729, 0x04, 2}, {0x729, 0x10, 1},
};
constexpr uint16_t Expected = 0xa802;
constexpr uint16_t ExpectedDcdc = 0xaa02;
constexpr uint16_t ExpectedBatif = 0xab02;
constexpr uint16_t ExpectedMisc = 0xaf02;
constexpr uint16_t ExpectedUsbin = 0xac02;
constexpr int Unknown = -1;

struct Snapshot {
    uint16_t state;
    uint8_t path, dc, usb;
    int selector = Unknown, plug = Unknown, reason = Unknown, watchdog = Unknown;
    int command = Unknown, status0f = Unknown, batifTemp = Unknown, batifRt = Unknown;
    int fastTimer = Unknown, dcdcRt = Unknown, iclMax = Unknown, iclFinal = Unknown, miscTemp = Unknown;
    int usbinRt = Unknown;

    int plugged() const { return plug == Unknown ? Unknown : int(bool(plug & 0x20)); }
    // USBIN plug-in is separate from the Type-C plug flag above.
    int usbinPlugged() const { return usbinRt == Unknown ? Unknown : usbinRt & 1; }
    int usbinCollapse() const { return usbinRt == Unknown ? Unknown : int(bool(usbinRt & 0x02)); }
    int usbinUndervoltage() const { return usbinRt == Unknown ? Unknown : int(bool(usbinRt & 0x04)); }
    int usbinOvervoltage() const { return usbinRt == Unknown ? Unknown : int(bool(usbinRt & 0x08)); }
    int commandEnabled() const { return command == Unknown ? Unknown : command & 1; }
    // Neither the status bit nor the timer codes establish watchdog expiry.
    int status0fBit0() const { return status0f == Unknown ? Unknown : status0f & 1; }
    int barkCode() const { return watchdog == Unknown ? Unknown : (watchdog >> 8) & 0x1f; }
    int biteCode() const { return watchdog == Unknown ? Unknown : (watchdog >> 13) & 7; }
    // Fast-charge safety timer enable and period bits. They do not indicate expiry.
    int fastTimerConfig() const { return fastTimer == Unknown ? Unknown : fastTimer & 0x0b; }
    int inputCurrentLimited() const { return dcdcRt == Unknown ? Unknown : int(bool(dcdcRt & 0x40)); }
    // Unsigned 50 mA steps describe input limits. Actual current remains unknown.
    int iclMaxMa() const { return iclMax == Unknown ? Unknown : iclMax * 50; }
    int iclFinalMa() const { return iclFinal == Unknown ? Unknown : iclFinal * 50; }
    // GetTempRangeStatus takes the highest set range and fails if none is set.
    int tempRange() const {
        if (miscTemp == Unknown) return Unknown;
        for (int code = 5; code >= 1; --code)
            if (miscTemp & (1 << code)) return code;
        return Unknown;
    }
    int regulationActive() const { return tempRange() == Unknown ? Unknown : int(bool(miscTemp & 0x40)); }
    bool usbValid() const { return usb & 0x20; }
    bool usbSuspended() const { return path & 0x08; }
    bool dcValid() const { return dc & 1; }
    bool recheck() const { return state & 0x1000; }
    // The external gauge path treats a clear BATIF bit 1 as battery present.
    int batteryMissing() const { return batifRt == Unknown ? Unknown : int(bool(batifRt & 0x02)); }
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
    if (optional(BatifIdentity) == ExpectedBatif) {
        out.batifTemp = optional(BatifTemp);
        out.batifRt = optional(BatifRt);
    }
    out.fastTimer = optional(FastTimer);
    if (optional(DcdcIdentity) == ExpectedDcdc) {
        out.dcdcRt = optional(DcdcRt);
        out.iclMax = optional(IclMax);
        out.iclFinal = optional(IclFinal);
    }
    if (optional(MiscIdentity) == ExpectedMisc) out.miscTemp = optional(MiscTemp);
    if (optional(UsbinIdentity) == ExpectedUsbin) out.usbinRt = optional(UsbinRt);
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
    if (before.batifRt != after.batifRt) after.batifRt = Unknown;
    if (before.fastTimer != after.fastTimer) after.fastTimer = Unknown;
    if (before.dcdcRt != after.dcdcRt) after.dcdcRt = Unknown;
    if (before.iclMax != after.iclMax) after.iclMax = Unknown;
    if (before.iclFinal != after.iclFinal) after.iclFinal = Unknown;
    if (before.miscTemp != after.miscTemp) after.miscTemp = Unknown;
    if (before.usbinRt != after.usbinRt) after.usbinRt = Unknown;
    out = after;
    return Ok;
}
} // namespace nx769j_scpq
