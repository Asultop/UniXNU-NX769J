// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AdspLoadState.h"
#include <cassert>
#include <cstring>
using namespace nx769j_power;
using Load = AdspLoadState;
struct Bus {
    uint32_t words[256] = {0x4d41494c, 1, 0, 65535, 65535, 65535, 65535,
                           104, 192, 65535, 65535, 65535, 65535, 728, 296};
    unsigned calls = 0, sent = 0, corrupt = 0, end = 3, stop = 99;
    bool changed = false, late = false, inbound = false;
    uint32_t read(unsigned off) const {
        assert(!(off & 3) && off < 1024);
        return words[off / 4];
    }
    bool open() const {
        Aoss d{};
        return d.inspect([&](unsigned off) { return read(off); }) == Aoss::Open && AopLink::idle(d);
    }
    void writeBox(unsigned offset, uint32_t value) {
        assert(offset >= Load::Box && offset <= Load::Box + Load::Bytes && !words[74]);
        ++calls;
        assert(offset == Load::Box + (calls % 17) * 4);
        words[offset / 4] = value ^ unsigned(corrupt == calls);
        if (late && calls == 16) words[48] = 4;
    }
    void messageKick() {
        const char on[64] = "{class: image, res: load_state, name: adsp, val: on}";
        const char off[64] = "{class: image, res: load_state, name: adsp, val: off}";
        assert(words[74] == 64 && !memcmp(words + 75, sent ? off : on, 64));
        ++sent;
    }
    bool wait(unsigned n) {
        if (changed) words[12] = 0;
        if (inbound) words[48] = 64;
        if (n == end) words[74] = 0;
        return n != stop;
    }
};
int main() {
    Bus ok;
    memset(ok.words + 75, 0xaa, 68);
    Load state;
    assert(state.send(ok, false) == Load::WrongPhase && !ok.calls);
    assert(state.send(ok, true) == Load::Ack && state.phase == Load::Active && state.polls == 4);
    assert(state.send(ok, true) == Load::WrongPhase && ok.calls == 17);
    assert(state.send(ok, false) == Load::Ack && state.phase == Load::Closed && ok.sent == 2);
    assert(ok.words[91] == 0xaaaaaaaa && state.send(ok, false) == Load::WrongPhase);
    for (unsigned i = 0; i <= 17; ++i) {
        Bus b;
        Load l;
        b.corrupt = i;
        if (!i) b.words[74] = 4;
        const auto expected = i == 0 ? Load::Busy : i == 17 ? Load::Lost : Load::BadPayload;
        assert(l.send(b, true) == expected && b.calls == i && !b.sent);
        assert(l.send(b, false) == Load::WrongPhase);
    }
    for (int i = 0; i < 6; ++i) {
        Bus b;
        Load l;
        b.changed = i == 0;
        b.inbound = i == 1;
        b.late = i == 2;
        if (i == 5) assert(l.send(b, true) == Load::Ack);
        b.end = 0;
        if (i == 4) b.stop = 0;
        assert(l.send(b, i != 5) == (i < 3 ? Load::Lost : Load::TimedOut));
        if (i == 4) assert(l.polls == Load::MaxPolls);
        assert(b.words[74] == (i == 2 ? 0 : 64));
        b.words[74] = 0;
        assert(l.send(b, true) == Load::WrongPhase && l.send(b, false) == Load::WrongPhase);
    }
}
