// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AdspLoadState.h"
#include <cassert>
#include <cstring>
#include <type_traits>
using namespace nx769j_power;
using Load = AdspLoadState;
struct Bus {
    uint32_t words[256] = {0x4d41494c, 1, 0, 65535, 65535, 65535, 65535,
                           104, 192, 65535, 65535, 65535, 65535, 728, 296};
    uint32_t sender[4]{};
    Load::Endpoint edge{this,words,sender,37};
    Load::Endpoint mailbox() const {return edge;}
    Load *nested = nullptr;
    unsigned calls = 0, sent = 0, corrupt = 0, end = 3, stop = 99;
    enum Fault { None, Dropped, OldDirection, OldGeneration, WrongTarget, Clobber,
                 PreDrain, Remap, RevokedAtAck, Occupied } fault = None;
    bool changed = false, late = false, inbound = false;
    uint32_t read(unsigned off) {
        assert(!(off & 3) && off < 1024);
        const auto value=words[off / 4];
        if (fault==PreDrain && off==Load::Box && value==64) words[74]=0;
        return value;
    }
    bool open() {
        Aoss d{};
        return d.inspect([&](unsigned off) { return read(off); }) == Aoss::Open && AopLink::idle(d);
    }
    void writeBox(unsigned offset, uint32_t value) {
        assert(offset >= Load::Box && offset <= Load::Box + Load::Bytes && !words[74]);
        ++calls;
        assert(offset == Load::Box + (calls % 17) * 4);
        words[offset / 4] = value ^ unsigned(corrupt == calls);
        if (late && calls == 16) words[48] = 4;
        if (fault==Clobber && (calls%17)==16) words[75]^=1;
        if (fault==Remap && (calls%17)==3) ++edge.generation;
        if (fault==Occupied && (calls%17)==3) words[48]=8;
    }
    Load::Receipt messageKick(Load::Receipt request) {
        const char on[64] = "{class: image, res: load_state, name: adsp, val: on}";
        const char off[64] = "{class: image, res: load_state, name: adsp, val: off}";
        const char modemOn[64] = "{class: image, res: load_state, name: modem, val: on}";
        const char modemOff[64] = "{class: image, res: load_state, name: modem, val: off}";
        const bool modem=request.action==Load::Action::ModemOn || request.action==Load::Action::ModemOff;
        assert(request.generation==edge.generation && words[74]==64);
        assert(!memcmp(words+75,modem ? (sent ? modemOff : modemOn) : (sent ? off : on),64));
        if (nested) assert(nested->send(*this,true)==Load::Busy && nested->sendModem(*this,false)==Load::Busy);
        if (fault==Dropped) { words[74]=0; return {}; }
        ++sent;
        if (fault==OldDirection) { words[74]=0; request.action=Load::Action::AdspOn; }
        if (fault==OldGeneration) { words[74]=0; --request.generation; }
        if (fault==WrongTarget) { words[74]=0; request.action=Load::Action::ModemOn; }
        return request;
    }
    bool wait(unsigned n) {
        if (changed) words[12] = 0;
        if (inbound) words[48] = 64;
        if (n == end) words[74] = 0;
        if (fault==RevokedAtAck && n==end) edge.owner=nullptr;
        return n != stop;
    }
};
int main() {
    static_assert(!std::is_copy_constructible<Load>::value);
    for (unsigned i=0;i<6;++i) {
        Bus b;
        Load l;
        if (!i) b.edge.generation=0;
        if (i==1) b.edge.owner=nullptr;
        if (i==2) b.edge.sender=b.words+1;
        if (i==3) b.edge.sender=reinterpret_cast<uint32_t *>(UINTPTR_MAX-3);
        if (i==4) b.edge.ram=reinterpret_cast<uint32_t *>(UINTPTR_MAX-3);
        if (i==5) b.edge.sender=nullptr;
        assert(l.send(b,true)==Load::Lost && !b.sent && !b.calls);
    }
    for (unsigned modem=0;modem<2;++modem) {
        Bus b;
        Load l;
        b.nested=&l;
        assert((modem ? l.sendModem(b,true) : l.send(b,true))==Load::Ack);
        assert((modem ? l.send(b,false) : l.sendModem(b,false))==Load::WrongPhase);
        assert(b.calls==17 && b.sent==1 && l.phase==Load::Active);
        assert((modem ? l.sendModem(b,false) : l.send(b,false))==Load::Ack && l.kicks==2);
    }
    for (unsigned mode=0;mode<6;++mode) {
        Bus b, other;
        Load l;
        assert(l.send(b,true)==Load::Ack);
        if (mode==0) b.edge.owner=&other;
        if (mode==1) b.edge.ram=other.words;
        if (mode==2) b.edge.sender=other.sender;
        if (mode==3) ++b.edge.generation;
        if (mode==4) b.edge.sender=b.words+1;
        assert(l.send(mode==5 ? other : b,false)==Load::Lost);
        assert(b.calls==17 && !other.calls && l.send(b,false)==Load::WrongPhase);
    }
    for (unsigned leg=0;leg<2;++leg) {
        for (unsigned f=Bus::Dropped;f<=Bus::Occupied;++f) {
            if (!leg && f==Bus::OldDirection) continue;
            Bus b;
            Load l;
            if (leg) assert(l.send(b,true)==Load::Ack);
            b.fault=static_cast<Bus::Fault>(f);
            const auto rc=l.send(b,!leg);
            assert(rc==(f==Bus::Clobber ? Load::BadPayload : Load::Lost));
            if (f==Bus::Clobber || f==Bus::PreDrain || f==Bus::Remap || f==Bus::Dropped)
                assert(!b.words[74] && b.sent==leg);
            if (f==Bus::Remap || f==Bus::Occupied) assert(b.calls==17*leg+3);
            assert(l.send(b,true)==Load::WrongPhase && l.send(b,false)==Load::WrongPhase);
        }
    }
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
