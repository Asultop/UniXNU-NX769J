// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Qbg.h"
#include <cassert>

int main() {
    using namespace nx769j_qbg;
    constexpr unsigned offsets[] = {4, 0x80, 0x82, 0xc4, 0x80, 0x82, 4};
    constexpr uint16_t words[] = {0x050d, 20000, 19900, 0xf800, 20000, 19900, 0x050d};
    unsigned accepted = 0;
    for (unsigned i = 0; i < 256; ++i) accepted += allowed(i);
    assert(accepted == 4 && !allowed(0x180));
    unsigned count = 0, fail = 0, alter = 0;
    Sample out = {};
    auto run = [&]() {
        count = 0;
        return sample([&](unsigned off, uint16_t &word) {
            assert(count < 7 && off == offsets[count] && allowed(off));
            word = words[count++];
            if (count == alter) word ^= 1;
            return count != fail;
        }, out);
    };
    assert(run() == Ok && count == 7 && out.ibat == 0xf800);
    assert(millivolts(out.ocv[0]) == 3892 && millivolts(out.ocv[1]) == 3873);
    assert(millivolts(0) == -1 && millivolts(0x8000) == -1 && millivolts(0xffff) == -1);
    assert(millivolts(10000) == 1946);
    for (unsigned i = 1; i <= 7; ++i) {
        fail = i;
        assert(run() == Transport && count == i && !out.ocv[0] && !out.ocv[1] && !out.ibat);
    }
    fail = 0; alter = 1;
    assert(run() == Identity && count == 1);
    for (alter = 5; alter <= 7; ++alter)
        assert(run() == Changed && count == 7 && !out.ocv[0] && !out.ocv[1] && !out.ibat);
}
