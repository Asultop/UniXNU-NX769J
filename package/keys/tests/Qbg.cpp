// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Qbg.h"
#include <cassert>

int main() {
    using namespace nx769j_qbg;
    constexpr unsigned offsets[] = {4, 0x80, 0x82, 0x44, 0xc4, 0xc6, 0x44, 0x80, 0x82, 4};
    uint16_t words[] = {0x050d, 20000, 19900, 0x20, 0xf800, 0x17a, 0x20, 20000, 19900, 0x050d};
    static_assert(park(Transport) && park(Identity) && !park(Changed) && !park(Ok));
    unsigned accepted = 0;
    for (unsigned i = 0; i < 256; ++i) accepted += allowed(i);
    assert(accepted == 5 && !allowed(0x180));
    unsigned count = 0, fail = 0, alter = 0;
    Sample out = {};
    auto run = [&]() {
        count = 0;
        return sample([&](unsigned off, uint16_t &word) {
            assert(count < 10 && off == offsets[count] && allowed(off));
            word = words[count++];
            if (count == alter) word ^= 1;
            return count != fail;
        }, [&](uint8_t &mode) {
            assert(count < 10 && offsets[count] == Mode && !allowed(Mode));
            mode = uint8_t(words[count++]);
            if (count == alter) mode ^= 1;
            return count != fail;
        }, out);
    };
    assert(run() == Ok && count == 10 && out.ibat == 0xf800);
    assert(out.ibat2 == 0x17a && out.secondPresent() && out.mode == 0x20);
    words[4] = words[5] = 0x8000;
    assert(run() == Ok && !out.secondPresent() && out.ibat == 0x8000);
    assert(millivolts(out.ocv[0]) == 3892 && millivolts(out.ocv[1]) == 3873);
    assert(millivolts(0) == -1 && millivolts(0x8000) == -1 && millivolts(0xffff) == -1);
    assert(millivolts(10000) == 1946);
    for (unsigned i = 1; i <= 10; ++i) {
        fail = i;
        assert(run() == Transport && count == i && !out.ocv[0] && !out.ocv[1] && !out.ibat && !out.ibat2 && !out.mode);
    }
    fail = 0; alter = 1;
    assert(run() == Identity && count == 1);
    for (alter = 7; alter <= 9; ++alter)
        assert(run() == Changed && count == 10 && !out.ocv[0] && !out.ocv[1] && !out.ibat && !out.ibat2 && !out.mode);
    alter = 10;
    assert(run() == Identity && count == 10 && !out.ocv[0]);
    alter = 0;
    assert(run() == Ok && count == 10);
}
