// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Scpq.h"
#include <cassert>
#include <cstring>

int main() {
    using namespace nx769j_scpq;
    const unsigned addresses[] = {0x72504, 0x72606, 0x7270b, 0x72a10, 0x72b0b, 0x086bf,
                                  0x72b09, 0x7260a, 0x72694, 0x72646, 0x7260f, 0x72804, 0x7280d, 0x72810,
                                  0x72690, 0x72704, 0x72710, 0x72706, 0x72709, 0x72c04, 0x72c08,
                                  0x72904, 0x72910};
    static_assert(sizeof(addresses) / sizeof(*addresses) == Count);
    for (unsigned i = 0; i < Count; ++i) {
        const auto &reg = Registers[i];
        assert((reg.ppid << 8 | reg.offset) == addresses[i]);
        const bool word = i < 2 || i == Watchdog || i == BatifIdentity || i == DcdcIdentity ||
                          i == MiscIdentity || i == UsbinIdentity;
        assert(reg.bytes == (word ? 2u : 1u));
    }
    uint16_t words[] = {0xa802, 0x1983, 0xe2, 0x04, 0x29, 0x01, 0x63, 4, 0x1f81, 1, 1, 0xab02, 0, 0,
                        0x0b, 0xaa02, 0xc0, 0x0a, 0x0a, 0xaf02, 0x02, 0xac02, 0x11};
    static_assert(sizeof(words) / sizeof(*words) == Count);
    Snapshot out = {};
    unsigned fail = 0, change = 0;
    uint16_t changeMask = 1;
    auto checkUsbin = [&](int raw) {
        assert(out.usbinRt == raw);
        assert(out.usbinPlugged() == (raw == Unknown ? Unknown : raw & 1));
        assert(out.usbinCollapse() == (raw == Unknown ? Unknown : (raw >> 1) & 1));
        assert(out.usbinUndervoltage() == (raw == Unknown ? Unknown : (raw >> 2) & 1));
        assert(out.usbinOvervoltage() == (raw == Unknown ? Unknown : (raw >> 3) & 1));
    };
    auto run = [&]() {
        unsigned step = 0, gauges = 0;
        auto result = sample([&](Field field, uint16_t &value) {
            assert(field == step % Count && step < Count * 2);
            assert(gauges == step / Count);
            value = words[field];
            if (++step == change) value ^= changeMask;
            const bool ok = step != fail;
            // A failed or foreign peripheral must skip all its status reads on this pass.
            if (field == DcdcIdentity && (!ok || value != 0xaa02)) step += 3;
            if (field == BatifIdentity && (!ok || value != 0xab02)) step += 2;
            if (field == MiscIdentity && (!ok || value != 0xaf02)) ++step;
            if (field == UsbinIdentity && (!ok || value != 0xac02)) ++step;
            return ok;
        }, [&] { ++gauges; }, out);
        assert(gauges == 1);
        if (result == Ok) assert(step == Count * 2);
        else {
            assert(!out.usb && !out.dc && !out.path && !out.state && out.selector == Unknown);
            assert(out.commandEnabled() == Unknown && out.status0fBit0() == Unknown);
            assert(out.barkCode() == Unknown && out.biteCode() == Unknown);
            assert(out.batteryTempCode() == Unknown && out.batteryMissing() == Unknown);
            assert(out.fastTimerConfig() == Unknown && out.inputCurrentLimited() == Unknown);
            assert(out.iclMaxMa() == Unknown && out.iclFinalMa() == Unknown);
            assert(out.regulationActive() == Unknown && out.tempRange() == Unknown);
            checkUsbin(Unknown);
        }
        return result;
    };
    assert(run() == Ok && out.usbValid() && !out.dcValid() && out.selector == 1);
    assert(out.recheck() && !strcmp(out.source(), "usb") && !strcmp(out.phase(), "FULLON"));
    assert(out.batteryMissing() == 0);
    assert(out.plugged() == 1 && out.watchdog == 0x1f81 && out.reason == 4);
    assert(out.commandEnabled() == 1 && out.status0fBit0() == 1);
    assert(out.barkCode() == 31 && out.biteCode() == 0);
    assert(!out.usbSuspended() && out.batteryTempCode() == 0);
    assert(out.fastTimerConfig() == 11 && out.inputCurrentLimited() == 1);
    assert(out.regulationActive() == 0 && out.tempRange() == 1);
    // Both phases in the saved transition have the same 500 mA limits and RT flag.
    assert(out.iclMaxMa() == 500 && out.iclFinalMa() == 500);
    checkUsbin(0x11);
    words[State] = 0x0087;
    words[Reason] = 5;
    assert(run() == Ok && out.usbValid() && !out.recheck() && !strcmp(out.phase(), "DISABLED"));
    assert(out.batteryMissing() == 0);
    assert(out.commandEnabled() == 1 && out.status0fBit0() == 1 && out.reason == 5);
    assert(!out.usbSuspended() && out.batteryTempCode() == 0);
    assert(out.fastTimerConfig() == 11 && out.inputCurrentLimited() == 1);
    assert(out.regulationActive() == 0 && out.tempRange() == 1);
    assert(out.iclMaxMa() == 500 && out.iclFinalMa() == 500);
    checkUsbin(0x11);
    // USBIN is independent of Type-C plug, USB validity and DCDC ICL.
    words[UsbinRt] = 0x0e;
    assert(run() == Ok && out.plugged() == 1 && out.usbValid() && out.inputCurrentLimited() == 1);
    checkUsbin(0x0e);
    words[UsbinIdentity] = 0xab02;
    assert(run() == Ok && out.plugged() == 1 && out.usbValid() && out.batteryMissing() == 0);
    checkUsbin(Unknown);
    words[UsbinIdentity] = 0xac02;
    words[IclMax] = 30;
    words[IclFinal] = 0;
    assert(run() == Ok && out.iclMaxMa() == 1500 && out.iclFinalMa() == 0);
    assert(out.commandEnabled() == 1 && out.inputCurrentLimited() == 1 && !strcmp(out.phase(), "DISABLED"));
    words[MiscTemp] = 0x40; // Regulation bit alone fails the firmware range check.
    assert(run() == Ok && out.regulationActive() == Unknown && out.tempRange() == Unknown);
    words[MiscTemp] = 0x62;
    words[Path] = 0xea;
    assert(run() == Ok && out.usbValid() && out.usbSuspended() && !strcmp(out.source(), "usb"));
    words[Path] = 0xe2;
    words[BatifIdentity] = 0xa802;
    assert(run() == Ok && out.commandEnabled() == 1 && out.batteryTempCode() == Unknown);
    assert(out.batteryMissing() == Unknown);
    words[BatifIdentity] = 0xab02;
    words[BatifTemp] = 0x10;
    words[BatifRt] = 0x02;
    assert(run() == Ok && out.batteryTempCode() == 1 && !out.usbSuspended());
    assert(out.batteryMissing() == 1 && out.commandEnabled() == 1);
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
        assert(out.batteryMissing() == (which == BatifIdentity || which == BatifRt ? Unknown : 1));
        assert(out.fastTimerConfig() == (which == FastTimer ? Unknown : 11));
        assert(out.inputCurrentLimited() == (which == DcdcIdentity || which == DcdcRt ? Unknown : 1));
        assert(out.iclMaxMa() == (which == DcdcIdentity || which == IclMax ? Unknown : 1500));
        assert(out.iclFinalMa() == (which == DcdcIdentity || which == IclFinal ? Unknown : 0));
        const bool miscFailed = which == MiscIdentity || which == MiscTemp;
        assert(out.regulationActive() == (miscFailed ? Unknown : 1));
        assert(out.tempRange() == (miscFailed ? Unknown : 5));
        checkUsbin(which == UsbinIdentity || which == UsbinRt ? Unknown : 0x0e);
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
    change = Count + BatifRt + 1;
    assert(optional(change));
    change = Count + FastTimer + 1;
    assert(optional(change));
    change = Count + DcdcRt + 1;
    assert(optional(change));
    change = Count + MiscTemp + 1;
    assert(optional(change));
    change = Count + UsbinRt + 1;
    assert(optional(change));
    changeMask = 0x02;
    change = Count + BatifRt + 1;
    assert(optional(change));
    changeMask = 0x08;
    change = Count + Path + 1;
    assert(run() == Changed);
    changeMask = 0x8000;
    change = Count + Watchdog + 1;
    assert(optional(change));
    change = Count + BatifIdentity + 1;
    assert(optional(change));
    change = Count + DcdcIdentity + 1;
    assert(optional(change));
    change = Count + MiscIdentity + 1;
    assert(optional(change));
    change = Count + UsbinIdentity + 1;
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
        words[BatifRt] = 255 - i;
        words[FastTimer] = words[DcdcRt] = words[MiscTemp] = i;
        words[IclMax] = i;
        words[IclFinal] = 255 - i;
        words[Watchdog] = (i << 8) | (255 - i);
        words[UsbinRt] = 255 - i;
        assert(run() == Ok && out.selector == int(i));
        checkUsbin(255 - int(i));
        assert(out.commandEnabled() == int(i % 2) && out.status0fBit0() == int(1 - i % 2));
        assert(out.barkCode() == int(i % 32) && out.biteCode() == int(i / 32));
        assert(out.fastTimerConfig() == int((i & 8) + i % 4));
        assert(out.inputCurrentLimited() == int((i >> 6) & 1));
        assert(out.iclMaxMa() == int(i) * 50 && out.iclFinalMa() == (255 - int(i)) * 50);
        const unsigned range = i & 0x3e;
        const int code = range >= 32 ? 5 : range >= 16 ? 4 : range >= 8 ? 3 : range >= 4 ? 2 : range ? 1 : Unknown;
        assert(out.tempRange() == code && out.regulationActive() == (range ? int((i >> 6) & 1) : Unknown));
        assert(out.usbValid() == bool(i & 32) && out.dcValid() == bool(i & 1));
        assert(out.usbSuspended() == bool(i & 8) && out.batteryTempCode() == tempCodes[(i >> 1) & 15]);
        assert(out.batteryMissing() == int(((255 - i) >> 1) & 1));
        assert(out.recheck() == bool(i & 16) && !strcmp(out.phase(), states[i % 8]));
        assert(!strcmp(out.source(), i % 4 < 2 ? "unknown" : i % 4 == 2 ? "usb" : "wireless"));
    }
}
