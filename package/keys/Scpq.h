// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550B SCPQ status and QBG scale. See docs/official-qbg-current.md.
#pragma once
#include <stdint.h>

namespace nx769j_scpq {
// One APID per register. Width is part of the allowlist.
enum Field : unsigned { Identity, State, Path, Dc, Usb, Selector, Count };
struct Register { unsigned ppid, offset, bytes; };
constexpr Register Registers[Count] = {
    {0x725, 0x04, 2}, {0x726, 0x06, 2}, {0x727, 0x0b, 1},
    {0x72a, 0x10, 1}, {0x72b, 0x0b, 1}, {0x086, 0xbf, 1},
};
constexpr uint16_t Expected = 0xa802;
constexpr int Unknown = -1;

struct Snapshot {
    uint16_t state;
    uint8_t path, dc, usb;
    int selector;

    bool usbValid() const { return usb & 0x20; }
    bool dcValid() const { return dc & 1; }
    bool recheck() const { return state & 0x1000; }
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

// A failed scale read does not invalidate independent charger status.
template<class Read> Status snapshot(Read read, Snapshot &out) {
    out = {};
    out.selector = Unknown;
    uint16_t id, state, path, dc, usb, scale;
    if (!read(Identity, id)) return Transport;
    if (id != Expected) return WrongIdentity;
    if (!read(State, state) || !read(Path, path) || !read(Dc, dc) || !read(Usb, usb)) return Transport;
    out = {state, uint8_t(path), uint8_t(dc), uint8_t(usb), read(Selector, scale) ? int(scale) : Unknown};
    return Ok;
}

// Bracket the gauge transaction. Discard a mixed sample, including changes
// in status bits whose significance is unknown. Never retry within a tick.
template<class Read, class Gauge> Status sample(Read read, Gauge gauge, Snapshot &out) {
    Snapshot before, after;
    out = {};
    out.selector = Unknown;
    auto status = snapshot(read, before);
    gauge();
    if (status != Ok) return status;
    status = snapshot(read, after);
    if (status != Ok) return status;
    if (before.state != after.state || before.path != after.path ||
        before.dc != after.dc || before.usb != after.usb) return Changed;
    if (before.selector != after.selector) after.selector = Unknown;
    out = after;
    return Ok;
}
} // namespace nx769j_scpq
