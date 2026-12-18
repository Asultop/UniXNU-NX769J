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
    assert(!validAddress(address));
    address[0] = 1;
    assert(!validAddress(address));
    address[0] = 2;
    assert(validAddress(address));
    assert(kBootBaud == 115200 && kRunBaud == 3200000);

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
