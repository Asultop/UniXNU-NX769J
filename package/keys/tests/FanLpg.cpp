// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../../cpu/FanLpg.h"
#include <cassert>
#include <initializer_list>

int main() {
    using namespace nx769j_fan;
    using namespace nx769j_fan::lpg;
    for (unsigned type : {unsigned(PwmOnly), unsigned(HighRes)}) {
        for (unsigned bits = 6; bits <= 15; ++bits) {
            for (unsigned level = 0; level < 6; ++level) {
                Pwm pwm{};
                assert(plan(true, level, pwm));
                Config config{type, bits, 19200000, 3, 1};
                Registers r{};
                const bool valid = type == HighRes ? bits >= 8 : bits == 6 || bits == 9;
                assert(encode(config, pwm, r) == valid);
                if (!valid) continue;
                unsigned regs[256] = {};
                regs[5] = type;
                regs[0x41] = r.sizeClock;
                regs[0x42] = r.frequency;
                regs[0x44] = r.low;
                regs[0x45] = r.high;
                regs[0x46] = r.control;
                Snapshot s{};
                unsigned calls = 0, fault = 0, change = 0;
                auto read = [&](unsigned reg, uint8_t &v) {
                    assert(reg == 5 || reg == 0x41 || reg == 0x42 || (reg >= 0x44 && reg <= 0x46));
                    ++calls;
                    v = uint8_t(regs[reg] ^ (change == calls));
                    return fault != calls;
                };
                assert(sample(read, s) == Result::Ok && calls == 11);
                assert(s.config.bits == bits && s.config.hz == config.hz && s.config.divider == 3);
                assert(s.config.exponent == 1 && s.config.subtype == type);
                assert(s.count == (level == 5 ? (1u << bits)-1 : level * (1u << bits)/5));
                assert(s.regs.control == (level ? 0x84 : 4));
                for (change = 7; change <= 11; ++change) {
                    calls = 0;
                    assert(sample(read, s) == Result::Changed && !s.count && !s.regs.control);
                }
                for (fault = 1; fault <= 11; ++fault) {
                    calls = 0;
                    assert(sample(read, s) == Result::Transport && calls == fault);
                }
                calls = 0;
                regs[5] = 0xff;
                assert(sample(read, s) == Result::Unsupported && calls == 1);
                regs[5] = type;
                regs[0x41] = 0;
                calls = 0;
                assert(sample(read, s) == Result::Invalid && !s.config.bits);
            }
        }
    }
    Snapshot s{};
    assert(!decode(PwmOnly, {3,0,1,0,0}, s));
    assert(!decode(HighRes, {0x75,0,0,0,0}, s));
    Registers r{};
    assert(!encode({PwmOnly,9,76800000,1,0}, {40000,0,false}, r));
    assert(!encode({HighRes,12,19200000,2,0}, {40000,0,false}, r));
    assert(!encode({HighRes,12,19200000,3,8}, {40000,0,false}, r));
    assert(!encode({HighRes,12,19200000,3,0}, {0,0,false}, r));
    assert(!encode({HighRes,12,19200000,3,0}, {40000,40001,true}, r));
}
