// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Scpq.h"
#include <cassert>
#include <cstring>

int main() {
    using namespace nx769j_scpq;
    const unsigned addresses[] = {0x72504, 0x72606, 0x7270b, 0x72a10, 0x72b0b, 0x086bf};
    for (unsigned i = 0; i < Count; ++i) {
        const auto &reg = Registers[i];
        assert((reg.ppid << 8 | reg.offset) == addresses[i]);
        assert(reg.bytes == (i < 2 ? 2u : 1u));
    }
    uint16_t words[] = {0xa802, 0x1983, 0xe2, 0x04, 0x29, 0x01};
    Snapshot out = {};
    unsigned fail = 0, change = 0;
    auto run = [&]() {
        unsigned count = 0, gauges = 0;
        auto result = sample([&](Field field, uint16_t &value) {
            assert(field == count % Count && count < Count * 2);
            assert(gauges == count / Count);
            value = words[field];
            if (++count == change) value ^= 1;
            return count != fail;
        }, [&] { ++gauges; }, out);
        assert(gauges == 1);
        if (result == Ok) assert(count == 12);
        else assert(!out.usb && !out.dc && !out.path && !out.state && out.selector == Unknown);
        return result;
    };
    assert(run() == Ok && out.usbValid() && !out.dcValid() && out.selector == 1);
    assert(out.recheck() && !strcmp(out.source(), "usb") && !strcmp(out.phase(), "FULLON"));
    words[State] = 0x0087;
    assert(run() == Ok && out.usbValid() && !out.recheck() && !strcmp(out.phase(), "DISABLED"));
    for (fail = 1; fail <= 12; ++fail) {
        if (fail % Count == 0) assert(run() == Ok && out.selector == Unknown);
        else assert(run() == Transport);
    }
    fail = 0;
    for (change = 1; change <= 12; ++change) {
        if (change % Count == 0) assert(run() == Ok && out.selector == Unknown);
        else if (change % Count == 1) assert(run() == WrongIdentity);
        else assert(run() == Changed);
    }
    change = 0;
    const char *states[] = {"INHIBIT", "TRICKLE", "PRECHG", "FULLON", "TAPER", "TERMINATION", "PAUSE", "DISABLED"};
    for (unsigned i = 0; i < 256; ++i) {
        words[State] = i | i << 8;
        words[Path] = words[Usb] = words[Dc] = words[Selector] = i;
        assert(run() == Ok && out.selector == int(i));
        assert(out.usbValid() == bool(i & 32) && out.dcValid() == bool(i & 1));
        assert(out.recheck() == bool(i & 16) && !strcmp(out.phase(), states[i % 8]));
        assert(!strcmp(out.source(), i % 4 < 2 ? "unknown" : i % 4 == 2 ? "usb" : "wireless"));
    }
}
