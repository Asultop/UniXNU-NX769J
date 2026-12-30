// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../BluetoothRuntime.h"
#include <cassert>

int main() {
    using namespace nx769j_bt;
    for (unsigned active = 0; active < 3; ++active)
        for (unsigned conflict = 0; conflict < 8; ++conflict)
            assert(allowStart(active, conflict & 1, conflict & 2, conflict & 4)
                   == (active == 1 && !conflict));
    uint8_t address[6]{};
    assert(!validAddress(nullptr));
    assert(!validAddress(address));
    address[0] = 1;
    assert(!validAddress(address));
    address[0] = 2;
    assert(validAddress(address));
    assert(kBootBaud == 115200 && kRunBaud == 3200000);

    UartInterrupt line;
    unsigned masks=0, unmasks=0;
    bool fail=false;
    auto apply=[&](bool mask) {
        if (mask) ++masks; else ++unmasks;
        return fail ? -1 : 0;
    };
    assert(line.healthy() && line.resume(apply) && !unmasks);
    assert(line.resume(apply,true) && unmasks==1);
    line.interrupt(0);
    line.interrupt(0);
    assert(line.resume(apply) && line.resume(apply) && unmasks==2);
    line.interrupt(-1);
    line.interrupt(0);
    assert(!line.healthy() && !line.resume(apply) && !line.resume(apply,true) && unmasks==2);
    fail=true;
    assert(!line.park(apply) && masks==1 && !line.healthy());
    fail=false;
    assert(!line.resume(apply,true) && line.park(apply) && masks==2);
    fail=true;
    assert(!line.resume(apply,true) && !line.healthy() && unmasks==3);
    fail=false;
    assert(line.park(apply) && line.healthy());
    line.interrupt(0);
    assert(line.resume([&](bool masked) {
        assert(!masked);
        line.interrupt(0);
        return 0;
    }));
    assert(line.resume(apply) && unmasks==4);
    line.interrupt(0);
    assert(!line.resume([&](bool) { line.interrupt(-1); return 0; }));
    assert(!line.healthy() && line.park(apply));
    line.interrupt(0);
    fail=true;
    assert(!line.resume(apply) && !line.healthy());

    RxWord word{};
    assert(!word.load(0, 0));
    for (unsigned tail = 0; tail < 8; ++tail) {
        const uint32_t status = 0x80000001u | (tail << 28);
        assert(word.load(status, 0x44332211) == (tail <= 4));
        if (tail > 4) continue;
        assert(word.length == (tail ? tail : 4));
        assert(!word.flush([](const uint8_t *, unsigned) { return 0; }));
        assert(!word.load(1, 0));
        unsigned consumed = 0;
        while (consumed < word.length) {
            const bool done = word.flush([&](const uint8_t *data, unsigned left) {
                assert(left == word.length - consumed);
                assert(*data == 0x11u * (++consumed));
                return 1;
            });
            assert(done == (consumed == word.length));
        }
    }
    assert(word.load(0x90000002, 0x44332211));
    assert(word.length == 4);
    assert(word.flush([](const uint8_t *, unsigned count) { return count; }));
    assert(word.load(0x10000001, 0x44332211));
    assert(word.length == 4);
}
