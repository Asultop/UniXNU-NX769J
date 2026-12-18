// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline model of the exclusive PCIe0 lease. Build with WifiPcieLink.cpp,
// drivers/Ath12kWifi/include and the generated Nx769jWifiProfile.inc.
#include "../WifiPcieLink.h"
#include "../WcnPower.h"
#include <cassert>
#include <cstring>
#include <map>
using namespace nx_wifi;

static const char *scenario;
static bool is(const char *name) { return !std::strcmp(scenario, name); }
static constexpr uint32_t cfg = 0x60100000, dbi = 0x60000000, parf = 0x1c00000;
static constexpr uint32_t phy = 0x1c06000, atu = 0x60001000;
static unsigned votes, attempts, writes, words, reads, delay, withdrawn;
static bool low, high, lost;
static std::map<uint32_t, uint32_t> reg;
static uint32_t bar[0x200000 / 4];
alignas(4096) static uint8_t dma[8192];
static uint8_t bytes[] = {1};
extern "C" unsigned sheng_wcn_power_owners() { return votes; }

static bool reserve(void *, transport::Resources &r) {
    ++attempts;
    reg[0x16b004] = 0x80000000;
    reg[0x16c000] = 0x80000000;
    reg[0x1ff1100] = 1;
    reg[0x16b070] = 2;
    reg[0xf110000] = 0x3c3;
    reg[0xf110004] = 2;
    reg[0xf15e000] = 0x201;
    reg[0xf15f000] = 7;
    reg[0xf160000] = 3;
    reg[dbi] = 0x123417cb;
    reg[parf + 0x2c00] = 1;
    reg[cfg] = 0x110717cb;
    reg[cfg + 4] = 0x100000;
    reg[cfg + 16] = 4;
    reg[cfg + 0x34] = 0x50;
    reg[cfg + 0x50] = 0x008a7005;
    reg[cfg + 0x70] = 0x00020010;
    if (is("clocks")) reg[0x16b038] = 0x80000000;
    if (is("reference")) reg[0x1ff1100] = 0;
    if (is("reset")) reg[0xf15e004] = 2;
    if (is("warm")) reg[parf + 0x1b0] = 0x100;
    if (is("phy")) reg[phy + 0x214] = 64;
    if (is("pipe")) reg[0x16b048] = 0x80000000;
    if (is("foreign")) reg[parf + 0x2004] = 0x101;
    if (is("atu")) reg[atu + 0x204] = 0x80000000;
    if (is("endpoint")) reg[cfg] = 0x110817cb;
    if (is("crs")) reg[cfg] = 0xffff0001;
    if (is("active")) reg[cfg + 4] |= 4;
    transport::Blob f{bytes, 1};
    r = {nullptr, nullptr, bar, 0x60400000, sizeof(bar), dma, 0xa0000000, sizeof(dma),
         0x100, 0x1401, 0x1401, 0xaffff040, 32, 1000, f, f, f, f};
    if (is("ipa")) r.doorbellIova = 0xb0000040;
    return !is("denied");
}

static bool read(void *, uint32_t pa, unsigned width, uint32_t &v) {
    assert(!lost);
    ++reads;
    if (is("clocks") || is("reference")) assert(pa < 0x170000 || pa == 0x1ff1100);
    if (pa >= cfg && pa < cfg + 4096) assert(reg[atu + 4] == 0x80000000);
    if (pa == cfg + 16 && low) v = is("size") ? 0xfff00004 : 0xffe00004;
    else if (pa == cfg + 20 && high) v = UINT32_MAX;
    else {
        v = reg[pa & ~3u] >> (8 * (pa & 3));
        if (width < 4) v &= (1u << (8 * width)) - 1;
    }
    return true;
}

static bool write(void *, uint32_t pa, unsigned width, uint32_t v) {
    assert(!lost);
    ++writes;
    // Only private controller windows, GPIO94 and the PIPE mux are writable.
    assert(pa == 0xf15e004 || pa == 0x16b070 || (pa >= parf && pa < parf + 0x3000) ||
           (pa >= phy && pa < phy + 0x2000) || (pa >= dbi && pa < dbi + 0x2000) ||
           (pa >= cfg && pa < cfg + 4096));
    if (pa >= phy && pa < phy + 0x2000) {
        assert(words < 114 && !(reg[0xf15e004] & 2) && reg[0x16b070] == 2);
        const auto &word = transport::nx769jWifiPhySequence[words++];
        assert(pa == phy + word.offset && v == word.value);
        if (is("lost") && words == 17) lost = true;
    }
    if (pa == 0xf15e004) assert(words == 114 && delay >= 100000 && reg[0x16b070] == 0);
    if (pa == parf + 0x1b0) {
        assert(delay >= 120000 && reg[0xf15e004] == 2);
        if (!is("link")) reg[dbi + 0xf28] = 0x400;
        if (!is("dll")) reg[dbi + 0x80] = 0x20000000;
    }
    if (pa == cfg + 4 || pa == dbi + 4) {
        assert(width == 2 && (pa != cfg + 4 || v == 2));
        reg[pa] = (reg[pa] & 0xffff0000) | v;
        return true;
    }
    if (pa == cfg + 16 || pa == cfg + 20) {
        assert(!(reg[cfg + 4] & 7));
        (pa == cfg + 16 ? low : high) = v == UINT32_MAX;
    }
    if (pa == atu + 4 && is("window")) return true;
    assert(width == 4);
    reg[pa] = v;
    return true;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    scenario = argv[1];
    pcie::Lease ops{nullptr, reserve, [](void *) { return !lost; },
                    [](void *) { ++withdrawn; return !is("withdraw"); },
                    read, write, [](void *, unsigned us) { delay += us; }};
    transport::Resources r{};
    assert(!pcie::install({}) && pcie::install(ops) && !pcie::install(ops));
    assert(!pcie::acquire(r) && !attempts && !reads && !writes);
    votes = 1;
    const bool ok = pcie::acquire(r);
    using S = pcie::Stage;
    S expected = S::Ready;
    if (is("denied") || is("ipa")) expected = S::Reserve;
    if (is("clocks") || is("reference")) expected = S::Clocks;
    if (is("reset")) expected = S::Reset;
    if (is("warm")) expected = S::Controller;
    if (is("phy") || is("lost")) expected = S::Phy;
    if (is("pipe") || is("atu")) expected = S::Pipe;
    if (is("link") || is("dll")) expected = S::Training;
    if (is("foreign")) expected = S::Route;
    if (is("window")) expected = S::Config;
    if (is("endpoint") || is("active") || is("crs")) expected = S::Endpoint;
    if (is("size")) expected = S::Bar;
    assert(pcie::stage() == expected && ok == (expected == S::Ready));
    if (expected <= S::Controller) assert(!writes);
    if (expected == S::Reserve) assert(!reads);
    if (is("lost")) assert(words == 17);
    if (is("link") || is("dll")) assert(delay == 1120000);
    if (is("crs")) assert(delay == 320000);
    if (is("foreign")) assert(reg[parf + 0x2004] == 0x101 && !reg[parf + 0x2054]);
    if (is("size")) assert(!low && !high && reg[cfg + 16] == 4 && !reg[atu + 0x204]);
    uint32_t v;
    if (ok) {
        assert(words == 114 && reg[parf + 0x2054] == 0x01000100 && !reg[parf + 0x2c00]);
        assert(reg[atu + 8] == cfg && reg[atu + 0x10] == 0x601fffff && reg[atu + 0x14] == 0x01000000);
        assert(reg[atu + 0x208] == 0x60400000 && reg[atu + 0x210] == 0x605fffff);
        assert(reg[dbi + 0x20] == 0x60506040 && reg[cfg + 4] == 0x100002);
        transport::Binding candidate{r, 0, 0, 0};
        assert(transport::discover(candidate));
        assert(r.read(3, 2, &v) && r.read(4096, 4, &v) && r.write(-1, 4, 0));
        reg[dbi + 0x80] = 0;
        assert(r.read(0, 4, &v));
    }
    assert(!pcie::acquire(r) && attempts == 1);
    assert(pcie::release() == !is("withdraw") && pcie::release() == !is("withdraw"));
    assert(withdrawn == 1 && (!r.read || r.read(0, 4, &v)));
    assert(pcie::stage() == (is("withdraw") ? S::Quarantined : S::Released));
}
