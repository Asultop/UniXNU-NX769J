// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../keys/Nx769jRailSense.h"
#include "../Nx769jWifiBoard.h"
#include <cassert>
#include <cstdio>
#include <cstring>

int main()
{
    using namespace nx_rail_sense;
    static_assert(count == 11);
    for (unsigned i = 0; i < count; ++i) {
        if (i && i <= 8) assert(!std::strcmp(routes[i].name, nx_radio::supplies[i-1].key));
        for (unsigned j = 0; j < i; ++j) assert(routes[i].ppid != routes[j].ppid);
        for (unsigned fault = 0; fault <= 16; ++fault) {
            unsigned maps = 0, reads = 0;
            auto lookup = [&](unsigned ppid) {
                assert(ppid == routes[i].ppid);
                ++maps;
                if (fault == 1) return -1;
                if (fault == 2) return 1024;
                if (fault == 3 && maps == 3) return 301;
                return 300;
            };
            auto read = [&](int apid, unsigned reg, uint16_t &value) {
                assert(apid == 300 && (reg == 4 || reg == 0x40 || reg == 0x45));
                ++reads;
                if (fault >= 4 && fault <= 9 && reads == fault - 3) return false;
                if (reg == 4) value = fault == 10 ? 0x1310 : fault == 14 ? 0x161c :
                    fault == 16 ? routes[i].identity ^ 0x100 : routes[i].identity;
                if (reg == 0x40) value = fault == 15 || (fault == 11 && reads == 5) ? 0 : routes[i].low;
                if (reg == 0x45) value = fault == 12 ? 0xffff : fault == 13 ? 7 : 0x8007;
                return true;
            };
            Sample s{};
            auto result = sample(i, lookup, read, s);
            if (!fault || fault == 13) {
                assert(result == Result::Stable && reads == 6 && maps == 3);
                assert(s.matchesTouch() == (!fault && !i));
            } else if (fault == 15) {
                assert(result == Result::OutOfRange && !s.matchesTouch());
            } else {
                assert(result != Result::Stable && !s.setting && !s.control && !s.matchesTouch());
                if (fault <= 2) assert(!reads);
                if (fault == 10 || fault == 14 || fault == 16)
                    assert(reads == 1 && result == Result::Mismatch);
            }
        }
    }
    Sample s{};
    assert(sample(count, [](unsigned) {assert(false); return 0;},
                  [](int,unsigned,uint16_t &) {assert(false); return false;},s) == Result::NoRoute);
    puts("PASS eleven PMIC paths, bounded observer reads, route changes and invalid control");
}
