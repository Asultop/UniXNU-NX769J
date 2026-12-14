// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstdint>
#include "../PonHistory.h"

int main()
{
    using namespace nx769j_pon;
    // Shift the push pointer through every possible split, including the
    // two bytes outside the 58 complete entries of a two-bank ring.
    for (unsigned n = 1; n <= 2; ++n) {
        for (unsigned end = 0; end < n * 117; ++end) {
            unsigned reads = 0;
            History h = {};
            const auto read = [&](unsigned bank, unsigned reg, uint8_t *out) {
                assert(bank < n);
                ++reads;
                if (bank == 0 && reg == 0x45) *out = n - 1;
                else if (bank == 0 && reg == 0x46) *out = 0x4b + end % 117;
                else if (bank == 0 && reg == 0x47) *out = end / 117;
                else {
                    assert(reg >= 0x4b && reg <= 0xbf);
                    *out = (bank * 117 + reg - 0x4b + n * 117 - end) % (n * 117);
                }
                return true;
            };
            assert(snapshot(read, h) == Ok && h.count == 29 * n && h.end == end);
            assert(reads == 6 + h.count * 4);
            for (unsigned i = 0; i < h.count; ++i) {
                unsigned start = n + i * 4;
                assert(h.entries[i] == start * 0x01010101u + 0x00010203u);
            }
        }
    }
    for (int test = 0; test < 6; ++test) {
        History h = {};
        unsigned reads = 0;
        auto bad = [&](unsigned, unsigned reg, uint8_t *out) {
            ++reads;
            *out = reg == 0x45 ? (test == 0 ? 2 : 0) : reg == 0x46 ?
                (test == 1 ? 0x4a : test == 2 ? 0xc0 : (test == 3 && reads > 3 ? 0x50 : 0x4f)) :
                (test == 4 && reg == 0x47 ? 1 : 0);
            return test != 5 || reads < 6;
        };
        const auto status = snapshot(bad, h);
        assert(status == (test == 5 ? ReadFailed : test == 3 ? Changed : Invalid));
        assert(h.count == 0);
    }
}
