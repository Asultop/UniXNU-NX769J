// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include "GpuPowerObserve.h"
#include "GpuReadPolicy.h"
#include "GmuPerf.h"
#include "GmuBandwidth.h"
#include <cstring>
#include <initializer_list>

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
static void testBandwidth() {
    namespace bw = nx_gpu::bandwidth;
    // Synthetic command DB with the four stock BCM descriptors. The live
    // reader must reject changed or missing fields before allocating an image.
    uint32_t mem[128]{};
    mem[1] = 0x0c0330db;
    mem[2] = 5;
    mem[3] = (4u << 16) | 96;
    for (unsigned i = 0; i < 4; ++i) {
        const auto &r = bw::Routes[i];
        auto *record = mem + 36 + 6 * i;
        std::memcpy(record, r.name, 8);
        record[4] = r.address;
        record[5] = 8 | (i << 19);
        mem[60 + 2*i] = r.unit;
        mem[61 + 2*i] = r.width | (uint32_t(r.vcd) << 16);
    }
    auto valid = [&]() {
        nx769j_power::CmdDb db{mem, 0};
        return bw::identify(db);
    };
    assert(valid());
    for (unsigned i = 0; i < 4; ++i) {
        for (unsigned off : {36 + 6*i, 40 + 6*i, 41 + 6*i, 60 + 2*i, 61 + 2*i}) {
            mem[off] ^= 1;
            assert(!valid());
            mem[off] ^= 1;
        }
    }
    bw::Table t;
    std::memset(&t, 0xa5, sizeof(t));
    bw::build(t);
    assert(t.words[0] == 3 && t.words[5] == 7 && t.words[159] == 0);
    assert(t.words[12] == bw::Commit && t.words[18] == 0x60004001);
    assert(t.words[32] == bw::Commit && t.words[74] == 0x60000000 && t.words[82] == 0x60000004);
    assert(bw::vote(0, 0, UINT32_MAX) == 0x6fffffff);
}

static void testDcvs() {
    using namespace nx_gpu::dcvs;
    uint16_t gfx[] = {0,52,56,60,64,80,128,144,192,224,256,320,384,416,432};
    using namespace nx_gpu::perf;
    uint16_t system[] = {0,16,64,128,192,256,320,384,416,480};
    Table table{};
    assert(build(Version, {gfx,15}, {system,10}, {system,10}, table));
    assert(table.words[0] == 0x3a0f && table.words[5] == 0 && table.words[6] == UINT32_MAX);
    assert(table.words[8] == 0x00340201 && table.words[10] == 231000 && table.words[49] == 1000000);
    assert(table.words[50] == 3 && table.words[51] == 2 && table.words[57] == 625000);
    table.words[0] = 1;
    assert(!build(Version-1, {gfx,15}, {system,10}, {system,10}, table));
    assert(!build(Version, {gfx,15}, {system,10}, {system,8}, table));
    assert(!build(Version, {gfx,15}, {system,2}, {system,10}, table));
    assert(!build(Version, {nullptr,15}, {system,10}, {system,10}, table));
    assert(table.words[0] == 1);
    Command cmd{};
    assert(inspect(gfx, 15, cmd) && cmd.performance == 1 && cmd.bandwidth == 0xffff0001);
    gfx[13] = 415;
    assert(!inspect(gfx, 15, cmd) && !cmd.header);
    assert(!inspect(nullptr, 15, cmd) && !inspect(gfx, 14, cmd));
    for (unsigned i = 0; i < Count; ++i) {
        assert(prepare(i, Levels[i].bus, false, NoAverage, cmd) == Result::Prepared);
        assert(cmd.header == 30 && cmd.ack == 1 && cmd.performance == 14-i);
        assert(cmd.bandwidth == (0xffff0000u | Levels[i].bus));
    }
    assert(prepare(14, 1, true, 100, cmd) == Result::Invalid && !cmd.header);
    assert(prepare(Unchanged, 0, false, 0, cmd) == Result::Skip && !cmd.header);
    assert(prepare(Unchanged, 10, true, 33000, cmd) == Result::Prepared);
    assert(cmd.performance == Unchanged && cmd.bandwidth == 0x800001ff);
    assert(quantize(true, 66000) == 0x100 && quantize(true, NoAverage) == 0xffff0000u);
}
int main() {
    testDcvs();
    testBandwidth();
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
