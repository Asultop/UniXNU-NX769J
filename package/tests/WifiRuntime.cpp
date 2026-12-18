// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline endpoint and Ath12kWifi lifecycle model. Link the real board power
// manager and optionally the component's real nw_pci vector allocator.
#include "../WifiRuntime.h"
#include "../Nx769jWcnPower.h"
#include "../QcomRpmh.h"
#include "../battery/adsp/Drv2.h"
#include <cassert>
#include <cstdlib>
#include <cstring>

namespace nx769j_power { Drv2 appsDrv2{}; }
using namespace nx_wifi;
#ifdef NX_WIFI_PCI
extern "C" int nx_wifi_test_vectors(const nw_board *, uint32_t, uint32_t);
#endif

static const char *scenario;
static bool is(const char *name) { return !std::strcmp(name, scenario); }
static uint32_t cfg[1024], bar[0x200000 / 4];
alignas(4096) static uint8_t dma[65536];
static uint8_t image[] = {0x42};
static const lx_platform *platform;
static unsigned rails, opened, closed, links, releases, stops, interrupts, polls;
static uint64_t ticks;
static int readCfg(int off, int width, uint32_t *value) {
    *value = 0;
    std::memcpy(value, reinterpret_cast<uint8_t *>(cfg) + off, width);
    return 0;
}
static int writeCfg(int off, int width, uint32_t value) {
    if (off == 4) {
        assert(width == 2);
        if (is("master") && (value & 4)) return -1;
        if (is("stuck") && !(value & 4)) return -1;
    }
    if (off == 0x54 && is("msi")) return -1;
    std::memcpy(reinterpret_cast<uint8_t *>(cfg) + off, &value, width);
    return 0;
}

static void bindSupply() {
    using namespace nx_radio;
    static uint32_t db[CmdDbSize / 4];
    db[1] = QCOM_CMD_DB_MAGIC;
    db[2] = 4;
    db[3] = (8u << 16) | (8 * 24);
    for (unsigned i = 0; i < 8; ++i) {
        std::memcpy(db + 36 + 6 * i, supplies[i].key, 8);
        db[40 + 6 * i] = 0x41000 + i * 0x100;
    }
    WcnProvider provider{
        nullptr, [](void *, unsigned, unsigned) { return 0; },
        [](void *, const RadioSupply &, uint32_t) { ++rails; return 0; },
        [](void *, const RadioSupply &, uint32_t) { assert(rails && releases); --rails; return 0; },
        true, {0, 1, 7, 6, 4, 5, 3, 2}};
    assert(!bindWcnPower(provider, reinterpret_cast<const uint8_t *>(db), sizeof(db)));
}
static bool acquire(transport::Resources &r) {
    assert(rails == 8);
    ++links;
    cfg[0] = 0x110717cb;
    cfg[1] = 0x100002;
    cfg[4] = 0x60400004;
    cfg[0x34 / 4] = 0x50;
    cfg[0x50 / 4] = is("msi32") || is("masked32") || is("poll") ? 0x010a7005 : 0x008a7005;
    if (is("masked32")) cfg[0x5c / 4] = 0x04461000;
    cfg[0x70 / 4] = 0x00020010;
    bar[0x28 / 4] = is("bhi") ? 0x1ffff0 : is("no-rom") ? 0 : 0x100;
    bar[0x128 / 4] = is("rddm") ? 3 : 0;
    transport::Blob f{image, sizeof(image)};
    r = {readCfg, writeCfg, bar, 0x60400000, sizeof(bar), dma, 0xa0001000, sizeof(dma),
         0x100, 0x1401, 0x1401, 0xaffff040, 32, 1000, f, f, f, f};
    if (is("poll") || is("poll-alias")) {
        r.polling = true;
        r.firstEvent = 0;
        r.doorbellIova = is("poll") ? 0xaffff000 : r.arenaIova;
    }
    return !is("link");
}
static bool release() {
    assert(rails == 8 && !(cfg[1] & 4) && !(cfg[0x50 / 4] & 0x10000) && opened == closed);
    ++releases;
    return !is("release");
}

extern "C" {
struct nw_wifi_stats nw_wifi_stats{};
void nw_wifi_set_platform(const lx_platform *p) { platform = p; }
void nw_wifi_set_events(const nw_wifi_events *e) { assert(e->scan_done); }
void nw_wifi_irq_mode(int val) { assert(val == !is("poll")); }
void nw_wifi_irq_pending(uint32_t bits) { interrupts |= bits; }
void nw_wifi_poll() { ++polls; }
int nw_wifi_step() {
    platform->poll();
    if (is("sync")) platform->dma_sync(0, 1, 0);
    if (is("timeout")) ticks += 25000;
    else nw_wifi_stats.stage = 4;
    return 0;
}
unsigned nw_wifi_wait_ms(unsigned max) { return max; }
void nw_wifi_stop() { ++stops; }
int nw_wifi_start(const lx_platform *p, const nw_board *b) {
    assert(p == platform && opened && !closed && (cfg[1] & 4));
    assert(b->map_phys(0x60400000, 16) == bar);
    assert(!b->map_phys(0x605fffff, 2) && !b->map_phys(0, 4));
    if (is("driver")) { nw_wifi_stop(); return -1; }
    uint32_t lo, hi, data;
    assert(!b->msi_target(&lo, &hi, &data));
#ifdef NX_WIFI_PCI
    int allocated = nx_wifi_test_vectors(b, lo, data);
    if (is("msi") || is("masked32")) {
        assert(!allocated && !(cfg[0x50 / 4] & 0x10000));
        nw_wifi_stop();
        return -1;
    }
    assert(allocated == 1);
#else
    b->cfg_write(0x54, 4, lo);
    if (is("msi32") || is("masked32") || is("poll")) {
        b->cfg_write(0x58, 4, data);
        b->cfg_write(0x50, 4, 0x015b7005);
    } else {
        b->cfg_write(0x58, 4, hi);
        b->cfg_write(0x5c, 4, data);
        b->cfg_write(0x50, 4, 0x00db7005);
    }
#endif
    if (is("msi")) assert(!(cfg[0x50 / 4] & 0x10000));
    uint64_t bus, small;
    std::memset(dma, 0xa5, sizeof(dma));
    auto *buf = static_cast<uint8_t *>(p->dma_alloc(12289, &bus));
    assert(buf == dma + 12288 && bus == 0xa0004000 && !buf[0] && !buf[12288]);
    assert(p->dma_alloc(63, &small) == dma && small == 0xa0001000);
    assert(p->dma_map(buf + 1, 12288, 0) == bus + 1);
    assert(!p->dma_map(buf + 1, 12289, 0) && !p->dma_map(dma + 63, 1, 0));
    assert(!p->dma_alloc(SIZE_MAX, nullptr) && !p->dma_alloc(65536, nullptr));
    p->dma_sync(bus + 1, 12288, 0);
    p->dma_free(0, dma, 0);
    p->dma_free(12289, buf, bus);
    assert(!p->dma_map(buf, 1, 0));
    assert(p->dma_alloc(32768, &bus) == dma + 28672);
    p->dma_free(32768, dma + 28672, bus);
    if (is("double-free")) p->dma_free(0, dma + 28672, 0);
    return 0;
}
}

int main(int argc, char **argv) {
    assert(argc == 2);
    scenario = argv[1];
    Owner owner{acquire, release, [] { ++opened; return !is("control"); }, [] { ++closed; }};
    lx_platform host{};
    host.alloc = [](size_t n) -> void * { return is("memory") ? nullptr : std::malloc(n); };
    host.free = std::free;
    host.now_ms = host.now_ns = host.boottime_ns = []() -> uint64_t { return ticks; };
    host.sleep_ms = [](unsigned ms) { ticks += ms; };
    host.busy_delay_us = [](unsigned) {};
    host.log = [](int, const char *) {};
    host.halt = host.preempt_disable = host.preempt_enable = [] {};
    nw_wifi_events events{};
    events.scan_done = [] {};
    events.connect_done = events.link_lost = [](int) {};
    events.rx = [](const uint8_t *, size_t) {};
    assert(!interrupt(0x1401, 32));
    assert(start({}, events, host) == Result::Invalid);
    assert(start(owner, events, host) == Result::Power && !links);
    bindSupply();
    auto result = start(owner, events, host);
    assert(start(owner, events, host) == Result::Busy);
    if (is("link") || is("bhi") || is("rddm") || is("poll-alias")) assert(result == Result::Link && !opened);
    else if (is("no-rom")) assert(result == Result::Link && ticks == 500 && !opened);
    else if (is("memory")) assert(result == Result::Memory && !opened);
    else if (is("control")) assert(result == Result::Control && closed);
    else if (is("master")) assert(result == Result::Master && !stops);
    else if (is("driver")) assert(result == Result::Driver && stops == 1);
#ifdef NX_WIFI_PCI
    else if (is("msi") || is("masked32")) assert(result == Result::Driver && stops == 1);
#else
    else if (is("msi") || is("masked32")) assert(result == Result::Fault && stops == 1);
#endif
    else if (is("double-free")) assert(result == Result::Fault && stops == 1);
    else {
        assert(result == Result::Ok && !stops && !stationReady());
        assert(!interrupt(0x1400, 32) && !interrupt(0x1401, 31) && !interrupt(0x1401, 64));
        if (is("poll")) assert(!interrupt(0x1401, 0) && !interrupt(0x1401, 32));
        else assert(interrupt(0x1401, 32) && interrupt(0x1401, 63) && interrupt(0x1401, 32));
        unsigned wait;
        result = step(wait);
        assert(interrupts == (is("poll") ? 0u : 0x80000001u) && polls == 1);
        if (is("sync")) assert(result == Result::Fault);
        else if (is("timeout")) assert(result == Result::Timeout && !stationReady());
        else {
            assert(result == Result::Ok && wait == (is("poll") ? 1u : 10u) && stationReady());
            result = stop();
            if (is("stuck") || is("release")) {
                assert(result == Result::Quarantined && rails == 8);
                assert(releases == unsigned(is("release")) && stop() == Result::Quarantined);
                return 0;
            }
            assert(result == Result::Ok);
        }
        assert(stops == 1);
    }
    assert(!interrupt(0x1401, 32) && !rails && releases == 1 && opened == closed);
}
