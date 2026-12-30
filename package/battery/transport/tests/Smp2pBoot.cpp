// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <initializer_list>
#include "Smp2pEdge.h"
#include "../Smp2pBoot.h"
using namespace nx769j_power;
using Result = Smp2pEndpoint::Result;
struct Bus : Smp2pEdge {
    unsigned token = 0, writes = 0, calls = 0, bells = 0, enters = 0, exits = 0;
    bool mapped = true, entered = false, lose = false, contested = false, corrupt = false;
    unsigned closeAt = 0, nextHolder = 0;
    bool open() { return ++calls != closeAt; }
    bool mapMutex() const { return mapped; }
    bool busyAp = false;
    bool enter() {
        assert(!entered);
        if (busyAp) return false;
        entered = true;
        ++enters;
        return true;
    }
    void leave() {
        assert(entered);
        if (corrupt) ++ap[6];
        entered = false;
        ++exits;
    }
    unsigned lockRead() const { assert(entered); return token; }
    void lockWrite(uint32_t value) {
        assert(entered && (value ? !token : token == 1));
        token = value ? (contested ? 2 : 1) : (lose ? 1 : nextHolder);
        ++writes;
    }
    void ring(uint32_t value) {
        assert(!entered && token == nextHolder && value == 0x30002 && !bells);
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
static void coldPreflight() {
    Bus cold;
    Smp2pBoot<Bus> owner(cold, cold.mem);
    const volatile uint32_t *readOnly = cold.mem;
    assert(Smp2pBoot<Bus>::coldLayout(readOnly) && !Smp2pBoot<Bus>::coldLayout(nullptr));
    assert(owner.coldReady() && !cold.writes && !cold.enters && !cold.bells);
    Bus published;
    Smp2pBoot<Bus> rejected(published, nullptr);
    assert(!rejected.coldReady());
    Smp2pBoot<Bus> noLayout(published, published.mem);
    assert(noLayout.coldReady());
    published.d[0] = 8;
    assert(!noLayout.coldReady() && !Smp2pBoot<Bus>::coldLayout(published.mem));
}

static void publication() {
    Bus blocked;
    blocked.busyAp = true;
    assert(blocked.run() == Result::Busy && !blocked.writes && !blocked.enters && !blocked.bells);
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
    Bus invalid;
    invalid.nextHolder = ~0u;
    assert(invalid.run() == Result::UnlockFailed && invalid.writes == 2 && !invalid.bells);
    Bus remote;
    remote.nextHolder = 3;
    assert(remote.run() == Result::Ok && remote.writes == 2 && remote.bells == 1 && remote.token == 3);
}

using Action = Smp2pEndpoint::Action;
struct Live : Bus {
    using Boot = Smp2pBoot<Live>;
    Boot owner{*this, mem};
    uint64_t gen = 0x100000007ull, ms = 100, wdog = 12;
    unsigned maps = 0, sleeps = 0;
    bool cold = true, authenticated = false, retired = false, cleanup = true;
    void (*onSleep)(Live &) = nullptr;
    void (*onBell)(Live &) = nullptr;
    bool (*grant)(Live &) = nullptr;

    ~Live() { assert(!entered && enters == exits && maps <= 1); }
    bool mapMutex() { assert(!entered); ++maps; return mapped; }
    void ring(uint32_t value) {
        assert(!entered && !token && value == 0x30002);
        if (!bells) assert(action == Action::Prepare && ap[0] == 0x504d5324 && ap[1] == 257 && !ap[9]);
        else assert(action != Action::Prepare && bool(ap[9] & 1) == (action == Action::RequestStop));
        ++bells;
        if (onBell) onBell(*this);
    }
    static Live &self(void *ctx) { return *static_cast<Live *>(ctx); }
    static bool allow(void *ctx, uint64_t gen, Action a) {
        auto &s = self(ctx);
        assert(gen == s.gen);
        ++s.grants;
        s.action = a;
        if (s.grant && !s.grant(s)) return false;
        if (a == Action::Prepare) return s.cold;
        if (a == Action::ClearStop) return s.retired && s.cleanup;
        return s.authenticated && (a != Action::RequestStop || s.retired);
    }
    static void sleep(void *ctx, unsigned ms) {
        auto &s = self(ctx);
        assert(!s.entered && ms == 1 && ++s.sleeps <= Boot::TimeoutMs);
        s.ms += ms;
        if (s.onSleep) s.onSleep(s);
    }
    static uint64_t now(void *ctx) { assert(!self(ctx).entered); return self(ctx).ms; }
    static uint64_t count(void *ctx) { assert(!self(ctx).entered); return self(ctx).wdog; }
    Boot::Hooks hooks() { return {this, allow, now, sleep, count}; }
    void prepare() {
        assert(owner.prepare(gen, hooks()) == Result::Ok && owner.notified && maps == 1);
        cold = false;
    }
    void start() {
        prepare();
        addPeer();
        authenticated = true;
        assert(owner.begin(gen, AdspBoot::Accepted) && owner.lifecycle().baseline);
    }
    void online() {
        start();
        in[9] = Smp2p::Ready;
        assert(owner.ready(gen) == AdspBoot::Started);
        retired = true;
    }
    static void ack(Live &s) { if (s.action == Action::RequestStop) s.in[9] = Smp2p::StopAck; }
};

static void grants() {
    Live m;
    auto &o = m.owner;
    const auto gen = m.gen;
    assert(o.prepare(0, m.hooks()) == Result::Stale);
    auto h = m.hooks();
    h.allows = nullptr;
    assert(o.prepare(gen, h) == Result::Invalid);
    h = m.hooks(); h.nowMs = nullptr;
    assert(o.prepare(gen, h) == Result::Invalid);
    h = m.hooks(); h.sleepMs = nullptr;
    assert(o.prepare(gen, h) == Result::Invalid && !m.enters);
    m.token = 1;
    assert(o.prepare(gen, m.hooks()) == Result::Busy && !m.writes);
    assert(o.prepare(7, m.hooks()) == Result::Stale && o.publish() == Result::Stale);
    assert(o.prepare(gen + 1, m.hooks()) == Result::Stale);
    m.token = 0;
    m.prepare();
    const auto calls = m.calls;
    assert(o.publish() == Result::Stale && o.prepare(gen + 1, m.hooks()) == Result::Stale);
    assert(!o.begin(7, AdspBoot::Accepted) && o.ready(gen) == AdspBoot::Fault && !o.stop(gen));
    o.disconnect(7);
    assert(m.calls == calls && o.clear(gen) == Result::Stale);
    // Even an accepted reply cannot replace the current service grant.
    assert(!o.begin(gen, AdspBoot::Accepted) && o.report().last == Result::Denied);
    m.authenticated = true;
    assert(!o.begin(gen, AdspBoot::Accepted) && m.bells == 1 && m.enters == 2);
    o.disconnect(gen);
    assert(o.prepare(gen, m.hooks()) == Result::Stale && o.prepare(gen - 1, m.hooks()) == Result::Stale);
    ++m.gen;
    m.cold = true;
    assert(o.prepare(m.gen, m.hooks()) == Result::Denied); // Inherited 429.

    for (auto reply : {AdspBoot::Rejected, AdspBoot::Unknown}) {
        Live denied;
        denied.prepare();
        denied.authenticated = true;
        assert(!denied.owner.begin(denied.gen, reply) && denied.owner.report().last == Result::Denied);
        assert(!denied.owner.begin(denied.gen, AdspBoot::Accepted) && denied.enters == 1);
    }
    Live warm;
    warm.cold = false;
    assert(warm.owner.prepare(warm.gen, warm.hooks()) == Result::Denied && !warm.enters);

    Live reset;
    reset.online();
    reset.owner.disconnect(reset.gen);
    assert(!reset.owner.stop(reset.gen) && reset.bells == 1);
    Smp2pEdge fresh; // Rebuild the shared window as it was before either processor ran.
    ++reset.gen;
    reset.bells = 0;
    reset.cold = true;
    reset.authenticated = reset.retired = false;
    reset.start();
    assert(reset.owner.ready(reset.gen - 1) == AdspBoot::Fault && !reset.owner.lifecycle().ready);
    reset.in[9] = Smp2p::Ready;
    assert(reset.owner.ready(reset.gen) == AdspBoot::Started && reset.maps == 1);
}

static void launch() {
    Live m;
    auto &o = m.owner;
    m.prepare();
    m.authenticated = true;
    assert(o.begin(m.gen, AdspBoot::Accepted) && o.report().last == Result::Waiting);
    assert(!o.begin(m.gen, AdspBoot::Accepted) && !o.stop(m.gen));
    m.onSleep = [](Live &s) {
        if (s.sleeps == 1) {
            s.addPeer();
            s.in[1] = 1; // SSR negotiation changes the AP word and rings again.
            s.addRx();
            s.d[1] = 8;
        } else if (s.sleeps == 2) s.in[9] = Smp2p::Handover;
        else if (s.sleeps == 3) s.in[9] = Smp2p::Ready;
    };
    assert(o.ready(m.gen) == AdspBoot::HandedOver && m.sleeps == 3 && m.bells == 2);
    assert(o.lifecycle().ready && o.lifecycle().handover && m.ap[1] == 1 && m.d[1] == 8);
    const auto calls = m.calls;
    assert(o.ready(7) == AdspBoot::Fault && !o.stop(7) && o.clear(7) == Result::Stale && m.calls == calls);
    m.retired = true;
    m.onBell = Live::ack;
    assert(o.stop(m.gen) && m.bells == 4 && !m.ap[9] && m.sleeps == 3);
    assert(o.lifecycle().stopBaseline == Smp2p::Ready && o.lifecycle().stopValue == Smp2p::StopAck);
    assert(o.lifecycle().stopAck && o.lifecycle().cleared && !o.lifecycle().ready);
    assert(o.report().request == Result::Ok && o.report().clear == Result::Ok && o.report().monitored);
    assert(!o.stop(m.gen) && o.clear(m.gen) == Result::Stale && o.ready(m.gen) == AdspBoot::Fault);
    o.disconnect(m.gen);
    assert(!o.lifecycle().baseline && m.bells == 4);

    Live late;
    late.start();
    late.in[9] = Smp2p::Ready;
    assert(late.owner.ready(late.gen) == AdspBoot::Started);
    late.ms += 6000;
    late.token = 2;
    assert(late.owner.ready(late.gen) == AdspBoot::Waiting && !late.sleeps);
    late.token = 0;
    late.in[9] |= Smp2p::Handover;
    assert(late.owner.ready(late.gen) == AdspBoot::HandedOver);
    late.in[9] = Smp2p::Fatal | Smp2p::Ready | Smp2p::Handover;
    assert(late.owner.ready(late.gen) == AdspBoot::Fault && late.owner.lifecycle().fatal);
    assert(!late.owner.stop(late.gen) && late.bells == 1);

    Live restart;
    restart.start();
    restart.in[4] = Smp2p::RestartDone;
    assert(restart.owner.ready(restart.gen) == AdspBoot::Fault && restart.owner.lifecycle().lost);
    assert(restart.ap[4] == Smp2p::RestartAck && restart.bells == 2);
}

static void deadlines() {
    static_assert(Live::Boot::TimeoutMs == 5000);
    for (auto elapsed : {4999u, 5000u}) {
        Live m;
        m.start();
        m.ms += elapsed;
        m.in[9] = Smp2p::Ready | Smp2p::Handover;
        const auto peer = m.owner.ready(m.gen);
        assert(peer == (elapsed == 4999 ? AdspBoot::HandedOver : AdspBoot::Fault));
        assert(m.owner.report().timeout == (elapsed == 5000));
        assert(!m.owner.begin(m.gen, AdspBoot::Accepted));
    }
    Live inherited;
    inherited.prepare();
    inherited.addPeer();
    inherited.in[9] = Smp2p::Ready | Smp2p::Handover;
    inherited.authenticated = true;
    assert(inherited.owner.begin(inherited.gen, AdspBoot::Accepted));
    inherited.onSleep = [](Live &s) { s.ms += 4999; };
    assert(inherited.owner.ready(inherited.gen) == AdspBoot::Fault && inherited.owner.report().timeout);
    assert(!inherited.owner.lifecycle().baseline && !inherited.owner.stop(inherited.gen));

    Live stalled;
    stalled.start();
    stalled.token = 2;
    stalled.onSleep = [](Live &s) { --s.ms; };
    assert(stalled.owner.ready(stalled.gen) == AdspBoot::Fault && stalled.owner.report().timeout);
    assert(stalled.sleeps == 5000 && stalled.writes == 4 && stalled.bells == 1);

    Live backward;
    backward.online();
    backward.onSleep = [](Live &s) { s.ms -= 2; s.in[9] = Smp2p::StopAck; };
    assert(!backward.owner.stop(backward.gen) && backward.owner.report().clockLost);
    assert(backward.owner.lifecycle().cleared && !backward.owner.lifecycle().stopAck && !backward.ap[9]);

    Live late;
    late.online();
    late.onSleep = [](Live &s) { s.ms += 4999; s.in[9] = Smp2p::StopAck; };
    assert(!late.owner.stop(late.gen) && late.owner.report().timeout && late.sleeps == 1);
    assert(late.owner.report().clear == Result::Ok && !late.owner.lifecycle().stopAck && late.bells == 3);
    assert(!late.owner.stop(late.gen) && late.owner.clear(late.gen) == Result::Stale);

    Live crossed;
    crossed.online();
    crossed.onBell = Live::ack;
    crossed.grant = [](Live &s) {
        if (s.action == Action::Service && s.entered) s.ms += 5000;
        return true;
    };
    assert(!crossed.owner.stop(crossed.gen) && crossed.owner.report().timeout);
    assert(crossed.owner.report().clear == Result::Ok && !crossed.ap[9]);
}

static void watchdog() {
    Live early;
    early.prepare();
    ++early.wdog;
    early.authenticated = true;
    assert(!early.owner.begin(early.gen, AdspBoot::Accepted) && early.enters == 1);
    assert(early.owner.report().watchdogChanged && early.owner.report().watchdogStart == 12);

    Live running;
    running.online();
    ++running.wdog;
    assert(!running.owner.stop(running.gen) && running.bells == 1 && !running.ap[9]);

    for (auto race : {Action::RequestStop, Action::ClearStop}) {
        Live m;
        m.online();
        m.onBell = race == Action::RequestStop ? +[](Live &s) {
            if (s.action == Action::RequestStop) { Live::ack(s); ++s.wdog; }
        } : +[](Live &s) {
            Live::ack(s);
            if (s.action == Action::ClearStop) ++s.wdog;
        };
        assert(!m.owner.stop(m.gen) && m.bells == 3 && !m.ap[9]);
        assert(m.owner.report().watchdogChanged && m.owner.report().watchdogLast == 13);
        assert(m.owner.report().clear == Result::Ok && m.owner.lifecycle().cleared);
    }

    Live unmonitored;
    auto h = unmonitored.hooks();
    h.watchdog = nullptr;
    assert(unmonitored.owner.prepare(unmonitored.gen, h) == Result::Ok);
    unmonitored.authenticated = true;
    unmonitored.addPeer();
    assert(unmonitored.owner.begin(unmonitored.gen, AdspBoot::Accepted));
    unmonitored.in[9] = Smp2p::Ready;
    assert(unmonitored.owner.ready(unmonitored.gen) == AdspBoot::Started);
    unmonitored.retired = true;
    unmonitored.onBell = Live::ack;
    assert(unmonitored.owner.stop(unmonitored.gen) && !unmonitored.owner.report().monitored);
}

static void shutdown() {
    Live busy;
    busy.online();
    busy.token = 1;
    busy.onSleep = [](Live &s) {
        if (s.sleeps == 1) s.token = 0;
        if (s.sleeps == 2) s.in[9] = Smp2p::StopAck;
        if (s.sleeps == 3) s.token = 0;
    };
    busy.grant = [](Live &s) {
        if (s.action == Action::ClearStop && s.sleeps == 2) s.token = 2;
        return true;
    };
    assert(busy.owner.stop(busy.gen) && busy.bells == 3 && busy.sleeps == 3 && !busy.ap[9]);

    Live stale;
    stale.online();
    stale.in[9] |= Smp2p::StopAck;
    assert(!stale.owner.stop(stale.gen) && stale.owner.report().request == Result::PeerFault);
    assert(!stale.ap[9] && stale.bells == 1 && stale.owner.report().clear == Result::Stale);

    Live fatal;
    fatal.online();
    fatal.onSleep = [](Live &s) { s.in[9] = Smp2p::Fatal | Smp2p::StopAck; };
    assert(!fatal.owner.stop(fatal.gen) && fatal.owner.report().last == Result::PeerFault);
    assert(fatal.owner.lifecycle().fatal && !fatal.owner.lifecycle().stopAck);
    assert(fatal.owner.report().clear == Result::Ok && fatal.bells == 3 && !fatal.ap[9]);

    Live blocked;
    blocked.online();
    blocked.onSleep = [](Live &s) { s.ms += 4999; s.token = 1; };
    assert(!blocked.owner.stop(blocked.gen) && blocked.owner.report().clear == Result::Busy);
    assert(blocked.ap[9] && blocked.bells == 2);
    blocked.token = 0;
    blocked.in[9] = Smp2p::StopAck;
    assert(blocked.owner.clear(7) == Result::Stale && blocked.ap[9]);
    assert(blocked.owner.clear(blocked.gen) == Result::Ok && !blocked.ap[9] && blocked.bells == 3);
    assert(!blocked.owner.lifecycle().stopAck && !blocked.owner.stop(blocked.gen));

    Live active;
    active.online();
    active.retired = false;
    assert(!active.owner.stop(active.gen) && active.owner.report().request == Result::Denied);
    assert(active.bells == 1 && !active.ap[9]);

    Live denied;
    denied.online();
    denied.cleanup = false;
    denied.onBell = Live::ack;
    assert(!denied.owner.stop(denied.gen) && denied.owner.report().clear == Result::Denied);
    denied.cleanup = true;
    assert(denied.ap[9] && denied.bells == 2 && denied.owner.clear(denied.gen) == Result::Stale);

    Live underLock;
    underLock.online();
    underLock.grant = [](Live &s) { return s.action != Action::RequestStop || !s.entered; };
    assert(!underLock.owner.stop(underLock.gen) && underLock.owner.report().request == Result::Denied);
    assert(!underLock.ap[9] && !underLock.token && underLock.bells == 1);

    Live atClear;
    atClear.online();
    atClear.onBell = Live::ack;
    atClear.grant = [](Live &s) {
        if (s.action == Action::ClearStop && !s.entered) s.in[9] |= Smp2p::Fatal;
        return true;
    };
    assert(!atClear.owner.stop(atClear.gen) && atClear.owner.report().clear == Result::Ok);
    assert(atClear.owner.lifecycle().fatal && !atClear.owner.lifecycle().stopAck && !atClear.ap[9]);

    Live revoked;
    revoked.online();
    revoked.grant = [](Live &s) { return s.action != Action::RequestStop || !s.ap[9]; };
    assert(!revoked.owner.stop(revoked.gen) && revoked.owner.report().request == Result::Denied);
    assert(revoked.ap[9] && revoked.bells == 1 && revoked.owner.clear(revoked.gen) == Result::Stale);

    Live uncertain;
    uncertain.online();
    uncertain.lose = true;
    assert(!uncertain.owner.stop(uncertain.gen) && uncertain.owner.report().request == Result::UnlockFailed);
    uncertain.owner.disconnect(uncertain.gen);
    assert(uncertain.ap[9] && uncertain.bells == 1 && uncertain.owner.clear(uncertain.gen) == Result::Stale);
}

static void transfer() {
    Live s;
    auto snapshot = [&]() {
        auto reader = SmemWindow{s.mem, sizeof(s.mem)};
        auto r = reader.reader();
        Survey current{};
        assert(!current.scan(r));
        return current;
    };
    const auto initial = snapshot();
    assert(initial.coldTx(false) && !initial.coldTx(true));
    assert(s.owner.prepare(s.gen, s.hooks()) == Result::Ok);
    const auto valid = snapshot();
    const auto can = [&](const Survey &sample) { return s.owner.canTransfer(s.gen, 0, sample); };
    assert(can(valid) && !can(initial) && !valid.coldTx(false));
    assert(!s.owner.canTransfer(s.gen + 1, 0, valid));
    assert(!s.owner.canTransfer(s.gen, HoujiSmemChanged, valid));
    for (unsigned i = 0; i < 4; ++i) {
        s.d[i] = 8;
        const auto moved = snapshot();
        assert(!can(valid)); // Cursor moved after the survey.
        s.d[i] = 0;
        assert(!can(moved)); // Returning to zero cannot repair that sample.
    }
    auto stale = valid;
    stale.present |= 1u << Survey::Rx;
    assert(!can(stale));
    stale = valid;
    stale.valid &= ~(1u << Survey::Out);
    assert(!can(stale));
    stale = valid;
    stale.offsets[Survey::Out] -= 8;
    assert(!can(stale));
    stale = valid;
    stale.part.uncached += 8;
    assert(!can(stale));
    s.cold = false;
    assert(!can(valid));
    s.cold = true;
    s.ap[9] = 1;
    assert(!can(valid));
    s.ap[9] = 0;
    s.closeAt = s.calls + 1;
    assert(!can(valid));
    s.addPeer();
    assert(!can(valid) && !can(snapshot()));
    assert(s.bells == 1 && s.writes == 2 && s.enters == 1 && s.exits == 1);
}

static void handoff() {
    Live s;
    Live::Boot deferred(s, nullptr);
    assert(!deferred.attach(nullptr) && deferred.attach(s.mem) && !deferred.attach(s.mem));
    assert(s.owner.prepare(s.gen, s.hooks()) == Result::Ok);
    assert(s.owner.recheck(s.gen + 1) == Result::Stale);
    assert(s.owner.recheck(s.gen) == Result::Ok && s.bells == 1 && s.maps == 1 && !s.entered);
    s.token = 2;
    assert(s.owner.recheck(s.gen) == Result::Busy && s.token == 2);
    s.token = 0;
    s.addPeer();
    assert(s.owner.recheck(s.gen) == Result::Invalid && !s.token && s.bells == 1);
    assert(!s.owner.begin(s.gen, AdspBoot::Accepted));
    Live lost;
    assert(lost.owner.prepare(lost.gen, lost.hooks()) == Result::Ok);
    lost.lose = true;
    assert(lost.owner.recheck(lost.gen) == Result::UnlockFailed && !lost.entered);
    Live revoked;
    assert(revoked.owner.prepare(revoked.gen, revoked.hooks()) == Result::Ok);
    revoked.grant = [](Live &l) { return !l.entered; };
    assert(revoked.owner.recheck(revoked.gen) == Result::Denied && !revoked.token);
    Live changed;
    assert(changed.owner.prepare(changed.gen, changed.hooks()) == Result::Ok);
    changed.ap[9] = 1;
    assert(changed.owner.recheck(changed.gen) == Result::Invalid && changed.ap[9] == 1);
    assert(changed.owner.recheck(changed.gen) == Result::Stale);
}

static void glinkLease() {
    Live m;
    GlinkAdapter link;
    struct Lease { Live &edge; GlinkAdapter &adapter; } lease{m, link};
    GlinkAdapter::Owner owner{
        m.mem, sizeof(m.mem), &lease,
        [](void *ctx, uint64_t gen) {
            auto &l = *static_cast<Lease *>(ctx);
            return l.edge.owner.checkGlink(gen, !l.adapter.bound());
        },
        [](void *ctx, uint32_t client, uint32_t signal) {
            return MappedEdge::ring(&static_cast<Lease *>(ctx)->edge, client, signal);
        }
    };
    m.prepare();
    const auto locks = m.enters;
    assert(!link.bind(m.gen, owner) && m.enters == locks && !m.kicks);
    m.authenticated = true;
    assert(m.owner.begin(m.gen, AdspBoot::Accepted));
    assert(!link.bind(m.gen, owner)); // No item 443 yet.
    m.addPeer();
    assert(!link.bind(m.gen + 1, owner));
    assert(link.bind(m.gen, owner) && !m.kicks);
    assert(m.owner.recheck(m.gen) == Result::Stale);
    Battmgr::Result event{};
    using Step = GlinkAdapter::Step;
    auto poll = [&]() { return link.service({m.gen, m.ms++}, event); };
    assert(poll() == Step::Idle && !m.kicks);
    m.in[9] = Smp2p::Ready;
    assert(poll() == Step::Idle && !m.kicks); // Late item 480.
    m.addRx();
    assert(poll() == Step::Progress && m.kicks == 1 && m.d[1] == 8);
    assert(m.owner.lifecycle().ready && m.owner.checkGlink(m.gen, false));
    m.authenticated = false;
    assert(poll() == Step::Reconnect && !link.bound() && m.kicks == 1);
    m.authenticated = true;
    assert(!link.bind(m.gen, owner) && !m.owner.checkGlink(m.gen, false));
    Live inherited;
    inherited.prepare();
    inherited.authenticated = true;
    inherited.addPeer();
    inherited.in[9] = Smp2p::Ready;
    assert(inherited.owner.begin(inherited.gen, AdspBoot::Accepted));
    assert(!inherited.owner.checkGlink(inherited.gen, true));
}

int main() {
    glinkLease();
    transfer();
    handoff();
    coldPreflight();
    publication();
    grants();
    launch();
    deadlines();
    watchdog();
    shutdown();
}
