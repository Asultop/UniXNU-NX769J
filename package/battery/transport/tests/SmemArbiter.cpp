// SPDX-License-Identifier: BSD-2-Clause-Patent
// A RAM register cannot arbitrate simultaneous AP writes. The XNU local
// grant must serialize each access before touching it.
#include "../SmemArbiter.h"
#include <atomic>
#include <initializer_list>
#include <thread>

unsigned nx769j_smem::localOwner;
using namespace nx769j_smem;
static volatile uint32_t token;
static std::atomic<unsigned> inside{0}, starts{0};
static unsigned counter;

static void run(Client who) {
    Mutex m;
    ++starts;
    while (starts.load() != 3) std::this_thread::yield();
    for (unsigned i = 0; i < 10000;) {
        if (who == Survey ? !enter(who) : !m.lock(who, &token)) {
            assert(!preempt && !m.active());
            continue;
        }
        assert(preempt && !inside.fetch_add(1));
        assert(localOwner == unsigned(who));
        if (who == Survey) assert(!token);
        else assert(token == 1 && m.held() && !m.lock(who, &token));
        ++counter;
        ++i;
        assert(inside.fetch_sub(1) == 1);
        if (who == Survey) leave();
        else assert(m.unlock());
        assert(!preempt && !m.active());
    }
}

int main() {
    Mutex guard;
    assert(!guard.unlock() && !guard.lock(Modem, nullptr));
    for (auto v : {1u, 2u, UINT32_MAX}) {
        token = v;
        assert(!guard.lock(Modem, &token) && token == v && !preempt && !localOwner);
    }
    token = 0;
    unsigned checks = 0;
    assert(!guard.lock(Modem, &token, [&] { return ++checks < 2; }));
    assert(checks == 2 && !token && !preempt && !localOwner);
    token = 2;
    assert(!guard.lock(Modem, &token, [&] { return ++checks < 5; }));
    assert(checks == 5 && token == 2 && !preempt && !localOwner);
    token = 0;
    localOwner = Charger;
    assert(!guard.lock(Modem, &token) && !token && localOwner == Charger && !preempt);
    localOwner = 0;
    assert(guard.lock(Modem, &token));
    token = 2;
    assert(!guard.held() && !guard.unlock() && token == 2 && !preempt && !localOwner);
    token = 0;
    std::thread a(run, Survey), b(run, Charger), c(run, Modem);
    a.join();
    b.join();
    c.join();
    assert(!token && !inside && !localOwner && counter == 30000);
}
