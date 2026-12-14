// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <initializer_list>
#include "Smp2pEdge.h"
#include "../Smp2pBoot.h"
using namespace nx769j_power;
using Result = Smp2pEndpoint::Result;
struct Bus : Smp2pEdge {
    unsigned token = 0, writes = 0, calls = 0, bells = 0, enters = 0, exits = 0;
    bool mapped = true, entered = false, lose = false, contested = false, corrupt = false;
    unsigned closeAt = 0;
    bool open() { return ++calls != closeAt; }
    bool mapMutex() const { return mapped; }
    void enter() { assert(!entered); entered = true; ++enters; }
    void leave() {
        assert(entered);
        if (corrupt) ++ap[6];
        entered = false;
        ++exits;
    }
    unsigned lockRead() const { assert(entered); return token; }
    void lockWrite(uint32_t value) {
        assert(entered && (value ? !token : token == 1));
        token = value ? (contested ? 2 : 1) : (lose ? 3 : 0);
        ++writes;
    }
    void ring(uint32_t value) {
        assert(!entered && !token && value == 0x30002 && !bells);
        assert(ap[0] == 0x504d5324 && ap[1] == 257 && ap[3] == 0x10010 && !ap[9]);
        assert(!std::memcmp(ap + 5, "master-kernel", 14));
        ++bells;
    }
    Result run() {
        Smp2pBoot<Bus> owner(*this, mem);
        const auto previous = bells;
        const auto result = owner.publish();
        assert(owner.publish() == Result::Stale && owner.notified == (bells != previous));
        assert(!entered && enters == exits);
        return result;
    }
};
int main() {
    static_assert(Smp2pBoot<Bus>::Address == 0x1f43000 && Smp2pBoot<Bus>::Offset == Bus::Ap);
    Bus live;
    assert(live.run() == Result::Ok && live.bells == 1 && live.writes == 2);
    assert(Smp2pBoot<Bus>::published(live, live.mem));
    live.ap[6] ^= 1;
    assert(!Smp2pBoot<Bus>::published(live, live.mem));
    live.ap[6] ^= 1;
    assert(live.run() == Result::Denied && live.writes == 2 && live.bells == 1);
    Bus busy;
    for (auto held : {1u, 2u, ~0u}) {
        busy.token = held;
        assert(busy.run() == Result::Busy && !busy.writes && !busy.bells);
    }
    Bus denied;
    denied.mapped = false;
    assert(denied.run() == Result::Busy && !denied.enters);
    Bus contested;
    contested.contested = true;
    assert(contested.run() == Result::Busy && contested.writes == 1 && !contested.bells);
    for (auto at : {1u, 2u}) {
        Bus closed;
        closed.closeAt = at;
        assert(closed.run() == Result::Denied && closed.writes == (at == 1 ? 0u : 2u));
        assert(!closed.bells && closed.part[3] == Bus::Free);
    }
    Bus moved;
    moved.d[0] = 8;
    assert(moved.run() == Result::Denied && !moved.enters);
    Bus wrong;
    wrong.toc[12] = 16;
    assert(wrong.run() == Result::Denied && !wrong.enters);
    Bus changed;
    changed.corrupt = true;
    assert(changed.run() == Result::Denied && changed.writes == 2 && !changed.bells);
    Bus stolen;
    stolen.lose = true;
    assert(stolen.run() == Result::UnlockFailed && stolen.writes == 2 && !stolen.bells);
}
