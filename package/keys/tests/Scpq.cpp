// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Scpq.h"
#include <cassert>
#include <cstring>

int main() {
    using namespace nx769j_scpq;
    const unsigned addresses[] = {0x72504, 0x72606, 0x7270b, 0x72a10, 0x72b0b, 0x086bf,
                                  0x72b09, 0x7260a, 0x72694, 0x72646, 0x7260f, 0x72804, 0x7280d};
    static_assert(sizeof(addresses) / sizeof(*addresses) == Count);
    for (unsigned i = 0; i < Count; ++i) {
        const auto &reg = Registers[i];
        assert((reg.ppid << 8 | reg.offset) == addresses[i]);
        assert(reg.bytes == (i < 2 || i == Watchdog || i == BatifIdentity ? 2u : 1u));
    }
    uint16_t words[] = {0xa802, 0x1983, 0xe2, 0x04, 0x29, 0x01, 0x63, 4, 0x1f81, 1, 1, 0xab02, 0};
    static_assert(sizeof(words) / sizeof(*words) == Count);
    Snapshot out = {};
    unsigned fail = 0, change = 0;
    uint16_t changeMask = 1;
    auto run = [&]() {
        unsigned step = 0, gauges = 0;
        auto result = sample([&](Field field, uint16_t &value) {
            assert(field == step % Count && step < Count * 2);
            assert(gauges == step / Count);
            value = words[field];
            if (++step == change) value ^= changeMask;
            const bool ok = step != fail;
            // A failed or foreign BATIF must skip the status read on this pass.
            if (field == BatifIdentity && (!ok || value != 0xab02)) ++step;
            return ok;
        }, [&] { ++gauges; }, out);
        assert(gauges == 1);
        if (result == Ok) assert(step == Count * 2);
        else {
            assert(!out.usb && !out.dc && !out.path && !out.state && out.selector == Unknown);
            assert(out.commandEnabled() == Unknown && out.status0fBit0() == Unknown);
            assert(out.barkCode() == Unknown && out.biteCode() == Unknown);
            assert(out.batteryTempCode() == Unknown);
        }
        return result;
    };
    assert(run() == Ok && out.usbValid() && !out.dcValid() && out.selector == 1);
    assert(out.recheck() && !strcmp(out.source(), "usb") && !strcmp(out.phase(), "FULLON"));
    assert(out.plugged() == 1 && out.watchdog == 0x1f81 && out.reason == 4);
    assert(out.commandEnabled() == 1 && out.status0fBit0() == 1);
    assert(out.barkCode() == 31 && out.biteCode() == 0);
    assert(!out.usbSuspended() && out.batteryTempCode() == 0);
    words[State] = 0x0087;
    words[Reason] = 5;
    assert(run() == Ok && out.usbValid() && !out.recheck() && !strcmp(out.phase(), "DISABLED"));
    assert(out.commandEnabled() == 1 && out.status0fBit0() == 1 && out.reason == 5);
    assert(!out.usbSuspended() && out.batteryTempCode() == 0);
    words[Path] = 0xea;
    assert(run() == Ok && out.usbValid() && out.usbSuspended() && !strcmp(out.source(), "usb"));
    words[Path] = 0xe2;
    words[BatifIdentity] = 0xa802;
    assert(run() == Ok && out.commandEnabled() == 1 && out.batteryTempCode() == Unknown);
    words[BatifIdentity] = 0xab02;
    words[BatifTemp] = 0x10;
    assert(run() == Ok && out.batteryTempCode() == 1 && !out.usbSuspended());
    words[Command] = 0;
    assert(run() == Ok && out.commandEnabled() == 0 && !strcmp(out.phase(), "DISABLED"));
    words[Command] = 1;
    auto optional = [&](unsigned step) {
        const unsigned which = (step - 1) % Count;
        if (which < Selector) return false;
        assert(run() == Ok && out.usbValid());
        assert(out.selector == (which == Selector ? Unknown : 1));
        assert(out.plugged() == (which == Plug ? Unknown : 1));
        assert(out.reason == (which == Reason ? Unknown : 5));
        assert(out.watchdog == (which == Watchdog ? Unknown : 0x1f81));
        assert(out.barkCode() == (which == Watchdog ? Unknown : 31));
        assert(out.biteCode() == (which == Watchdog ? Unknown : 0));
        assert(out.commandEnabled() == (which == Command ? Unknown : 1));
        assert(out.status0fBit0() == (which == Status0f ? Unknown : 1));
        assert(out.batteryTempCode() == (which == BatifIdentity || which == BatifTemp ? Unknown : 1));
        return true;
    };
    for (fail = 1; fail <= Count * 2; ++fail) {
        if (optional(fail)) continue;
        assert(run() == Transport);
    }
    fail = 0;
    for (change = 1; change <= Count * 2; ++change) {
        if (optional(change)) continue;
        if (change % Count == 1) assert(run() == WrongIdentity);
        else assert(run() == Changed);
    }
    // A difference outside the decoded bit still invalidates that byte.
    changeMask = 0x80;
    change = Count + Command + 1;
    assert(optional(change));
    change = Count + Status0f + 1;
    assert(optional(change));
    change = Count + BatifTemp + 1;
    assert(optional(change));
    changeMask = 0x08;
    change = Count + Path + 1;
    assert(run() == Changed);
    changeMask = 0x8000;
    change = Count + Watchdog + 1;
    assert(optional(change));
    change = Count + BatifIdentity + 1;
    assert(optional(change));
    change = 0;
    const char *states[] = {"INHIBIT", "TRICKLE", "PRECHG", "FULLON", "TAPER", "TERMINATION", "PAUSE", "DISABLED"};
    // Indexed by bits 4:1, including all simultaneous flag combinations.
    const int tempCodes[] = {0, 2, 4, 2, 3, 2, 3, 2, 1, 1, 1, 1, 1, 1, 1, 1};
    for (unsigned i = 0; i < 256; ++i) {
        words[State] = i | i << 8;
        words[Path] = words[Usb] = words[Dc] = words[Selector] = i;
        words[Command] = i;
        words[Status0f] = i ^ 1;
        words[BatifTemp] = i;
        words[Watchdog] = (i << 8) | (255 - i);
        assert(run() == Ok && out.selector == int(i));
        assert(out.commandEnabled() == int(i % 2) && out.status0fBit0() == int(1 - i % 2));
        assert(out.barkCode() == int(i % 32) && out.biteCode() == int(i / 32));
        assert(out.usbValid() == bool(i & 32) && out.dcValid() == bool(i & 1));
        assert(out.usbSuspended() == bool(i & 8) && out.batteryTempCode() == tempCodes[(i >> 1) & 15]);
        assert(out.recheck() == bool(i & 16) && !strcmp(out.phase(), states[i % 8]));
        assert(!strcmp(out.source(), i % 4 < 2 ? "unknown" : i % 4 == 2 ? "usb" : "wireless"));
    }
}
