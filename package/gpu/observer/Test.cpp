// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include "GpuPowerObserve.h"
#include "GpuReadPolicy.h"

struct Fixture {
    unsigned count, fail, closed, last;
};
static int readRegister(void *opaque, unsigned win, uint32_t off, uint32_t *word) {
    auto &f = *static_cast<Fixture *>(opaque);
    assert(hgr_allowed(win, off));
    assert(f.last <= win);
    f.last = win;
    ++f.count;
    *word = 0;
    if (f.count == f.fail) {
        *word = UINT32_MAX;
        return 0;
    }
    if (win == GGP_GCC) *word = off == 4 ? 0x80000003 : 1;
    if (win == GGP_GPUCC && off == 0x9168) *word = 1u << 31;
    if (win == GGP_GPUCC && off == 0x7000) *word = 1;
    if (f.count == f.closed) *word = off == 0x9108 ? 1 : off == 0x911c ? 0x80000000 : 0;
    return 0;
}
static ggp_report run(Fixture &f) {
    ggp_report r = {};
    const ggp_io io = {&f, readRegister};
    ggp_observe(&io, &r);
    return r;
}
namespace { void testPrepare(); }
int main() {
    testPrepare();
    unsigned words = 0;
    for (unsigned w = 0; w <= GGP_WINDOWS; ++w)
        for (unsigned i = 0; i < 0x10000; ++i) words += hgr_allowed(w, i);
    assert(words == 13);
    Fixture f = {};
    auto r = run(f);
    assert(f.count == 13 && r.stage == GGP_OBSERVED && r.valid_fields == 0x1fff);
    for (unsigned i = 1; i <= 13; ++i) {
        f = {0, i, 0, 0};
        assert(run(f).stage == GGP_IO_ERROR && f.count == i);
    }
    for (unsigned i = 1; i <= 7; ++i) {
        f = {0, 0, i, 0};
        r = run(f);
        assert(r.stage == (i == 1 ? GGP_CFG_OFF : i == 4 || i == 5 ? GGP_CX_OFF : GGP_CLOCK_OFF));
        assert(f.last < GGP_SMMU && (i != 1 || !f.last));
    }
}

// Replay RAM25 cold state and the prior 20F66 GR0 capture on this handset.
#include "CxPrepare.h"
namespace {
using namespace nx_gpu;
struct Hardware {
    unsigned reads, failAt, changed, deny, gr0;
    bool collapsed, lostVote, wrong, lostCx, badBranch;
};
static int at(void *ctx, unsigned win, uint32_t off, uint32_t *v) {
    Hardware &m = *static_cast<Hardware *>(ctx);
    assert(hgr_allowed(win, off));
    if (++m.reads == m.failAt) return 1;
    *v = 0;
    if (win == GGP_GCC) *v = On | (off == 0x18 ? 1 : 3);
    if (win == GGP_GPUCC) {
        if (off == Hw) *v = 0x2800010a | ((m.changed && !m.collapsed) ? On : 0);
        if (off == Cx) *v = m.changed ? (m.lostCx ? 0x0022f800 : 0xf822f800) : Cold;
        if (off == Ahb && m.badBranch) *v = 8;
        if (off == Vote) *v = (m.changed == 3 && !m.lostVote) ? 1 : On;
    }
    if (win == GGP_SMMU) {
        assert(m.changed == 3 && !m.collapsed && !m.lostVote && !m.lostCx);
        ++m.gr0;
        if (!off) *v = 0x2f0406;
        if (off == 0x20) *v = m.wrong ? 0 : 0x4c017e18;
        if (off == 0x24) *v = 0x40000016;
        if (off == 0x28) *v = 0x5511;
    }
    return 0;
}
static int set(void *ctx, uint32_t off, uint32_t before, uint32_t after) {
    Hardware &m = *static_cast<Hardware *>(ctx);
    assert(permitted(off, before, after));
    assert(off == (m.changed == 0 ? Cx : m.changed == 1 ? Ahb : Vote));
    if (m.deny == m.changed+1) return 1;
    ++m.changed;
    return 0;
}
static Result replay(Hardware &m) {
    CxIo bus = {{&m, at}, set, [](unsigned us){ assert(us == 1 || us == 10); }};
    ggp_report r = {}, s = {};
    ggp_observe(&bus.io, &r);
    Progress p = {};
    Result rc = prepare(bus, r, s, p);
    assert(p.waited <= 2503 && p.writes == m.changed);
    if (rc == Ready) assert(s.valid_fields == 0x1f7f && m.gr0 == 5);
    return rc;
}
void testPrepare() {
    Hardware m = {};
    assert(replay(m) == Ready);
    const unsigned reads = m.reads;
    for (unsigned i = 1; i <= reads; ++i) {
        m = {}; m.failAt = i;
        assert(replay(m) != Ready && m.reads == i);
    }
    for (unsigned i = 1; i <= 3; ++i) {
        m = {}; m.deny = i;
        assert(replay(m) == WriteError && !m.gr0 && m.changed == i-1);
    }
    m = {}; m.collapsed = true; assert(replay(m) == DomainTimeout && !m.gr0 && m.changed == 1);
    m = {}; m.lostVote = true; assert(replay(m) == VoteTimeout && !m.gr0);
    m = {}; m.lostCx = true; assert(replay(m) == DomainLost && !m.gr0);
    m = {}; m.wrong = true; assert(replay(m) == GlobalMismatch);
    m = {}; m.badBranch = true; assert(replay(m) == BranchState && m.changed == 1);
    for (unsigned i=0; i < 0x9800; ++i) {
        assert(permitted(i, 0, 1) == (i == Ahb || i == Vote));
        assert(permitted(i, Cold, Cold - 1) == (i == Cx));
        assert(!permitted(i, 1, 0) && !permitted(i, 0, 2));
    }
}
}
