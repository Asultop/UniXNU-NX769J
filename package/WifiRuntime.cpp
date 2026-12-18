// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifdef KERNEL
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <kern/cpu_data.h>
#include "WifiControl.h"
#include "WifiNet.h"
#endif
#include "WifiRuntime.h"
#include "WifiDma.h"
#include "WcnPower.h"

namespace nx_wifi {
namespace {
using transport::active;
constexpr unsigned capacity = 32768;
Owner owner;
nw_board board;
lx_platform platform;
DmaArena arena;
bool attempted, opened, mastering, running, fault, quarantined;
uint32_t irqRange, pending;
uint64_t startedMs;

void poll() {
    nw_wifi_irq_mode(active.resources.polling ? 0 : 1);
    const uint32_t bits = __atomic_exchange_n(&pending, 0u, __ATOMIC_ACQ_REL);
    if (bits) nw_wifi_irq_pending(bits);
    nw_wifi_poll();
}

// Cold starts only. NX769J Linux drivers/bus/mhi/common.h defines BHIOFF
// and BHI_EXECENV. Require the primary boot loader before allowing DMA.
bool bootRomReady(const transport::Resources &r) {
    const auto *bar = static_cast<const volatile uint32_t *>(r.bar);
    for (unsigned i = 0; i < 100; ++i) {
        const uint32_t bhi = bar[0x28 / 4];
        if (bhi == UINT32_MAX || (bhi & 3) || bhi > 0x20000 - 0x40) return false;
        if (bhi) return bar[(bhi + 0x28) / 4] == 0;
        platform.sleep_ms(5);
    }
    return false;
}

bool master(bool enable) {
    const auto &r = active.resources;
    uint32_t command, after;
    if (r.read(4, 2, &command) || command == 0xffff || !(command & 2) ||
        (enable && (command & 4))) return false;
    command = enable ? command | 4u : command & ~4u;
    return !r.write(4, 2, command) && !r.read(4, 2, &after) && after == command;
}

bool maskMsi() {
    const auto &r = active.resources;
    uint32_t value;
    if (r.read(active.msi, 4, &value) || (value & 0xff) != 5) return false;
    if (!(value & 0x10000)) return true;
    return !r.write(active.msi, 4, value & ~0x10000u) &&
           !r.read(active.msi, 4, &value) && (value & 0x100ff) == 5;
}

bool msiReady() {
    const auto &r = active.resources;
    uint32_t ctl;
    return !r.read(active.msi, 4, &ctl) && ctl == (active.msiIdentity | 0x00510000u) &&
           active.targetReady(false);
}

Result quarantine() {
    quarantined = true;
    return Result::Quarantined;
}

Result unwind(Result result) {
#ifdef KERNEL
    net::detach();
#endif
    if (opened) owner.closeControl();
    if (running) nw_wifi_stop(); // Failed nw_wifi_start already calls nw_wifi_stop.
    running = false;
    __atomic_store_n(&irqRange, 0u, __ATOMIC_RELEASE);
    if (mastering) {
        // pci_free_irq_vectors only clears shim state. Mask the real endpoint.
        const bool masked = maskMsi();
        if (!master(false) || !masked) return quarantine();
    }
    if (!owner.release()) return quarantine();
    if (arena.live) platform.free(arena.live);
    arena = {};
    board = {};
    active = {};
    if (sheng_wcn_power_put(SHENG_WCN_WLAN)) return quarantine();
    return result;
}
} // namespace

bool interrupt(uint32_t device, uint32_t event) {
    const uint32_t range = __atomic_load_n(&irqRange, __ATOMIC_ACQUIRE);
    const uint32_t bit = event - (range & 0xffff);
    if (!range || device != transport::its_device || bit >= 32) return false;
    __atomic_fetch_or(&pending, 1u << bit, __ATOMIC_RELEASE);
    return true;
}

Result start(const Owner &ops, const nw_wifi_events &events, const lx_platform &services) {
    if (attempted || active.msi) return Result::Busy;
    if (!ops.acquire || !ops.release || !ops.openControl || !ops.closeControl ||
        !services.alloc || !services.free || !services.now_ms || !services.sleep_ms ||
        !services.busy_delay_us || !services.now_ns || !services.boottime_ns ||
        !services.log || !services.halt || !services.preempt_disable || !services.preempt_enable ||
        !events.scan_done || !events.connect_done || !events.link_lost ||
        (!events.rx && !events.rx_packet)) return Result::Invalid;
    if (sheng_wcn_power_get(SHENG_WCN_WLAN)) return Result::Power;
    attempted = true;
    owner = ops;
    platform = services;
    transport::Resources r{};
    if (!owner.acquire(r) || (uintptr_t(r.bar) & 3) || !transport::bind(r, board, platform))
        return unwind(Result::Link);
    if (!bootRomReady(r)) return unwind(Result::Link);

    auto *spans = static_cast<DmaArena::Span *>(platform.alloc(capacity * sizeof(DmaArena::Span)));
    if (!spans) return unwind(Result::Memory);
    arena = {spans, 0, capacity, static_cast<uint8_t *>(r.arena), r.arenaIova, r.arenaBytes};
    platform.dma_alloc = [](size_t n, uint64_t *bus) { return arena.allocate(n, bus); };
    platform.dma_free = [](size_t n, void *p, uint64_t bus) {
        if (p && !arena.release(n, p, bus)) fault = true;
    };
    platform.dma_map = [](void *p, size_t n, int) { return arena.map(p, n); };
    platform.dma_sync = [](uint64_t bus, size_t n, int) {
        if (arena.find(bus - arena.iova, n) == arena.count) fault = true;
        DmaArena::sync();
    };
    platform.poll = poll;
    // lx_ioremap otherwise casts arbitrary physical addresses into kernel VAs.
    board.map_phys = [](uint64_t pa, size_t n) -> void * {
        const auto &res = active.resources;
        if (!n || n > res.barBytes || pa - res.barAddress > res.barBytes - n) return nullptr;
        return static_cast<uint8_t *>(res.bar) + (pa - res.barAddress);
    };
    nw_wifi_set_platform(&platform);
    nw_wifi_set_events(&events);
    opened = true;
    if (!owner.openControl()) return unwind(Result::Control);
    mastering = true;
    if (!master(true)) return unwind(Result::Master);
    __atomic_store_n(&irqRange, r.polling ? 0u : 0x10000u | r.firstEvent, __ATOMIC_RELEASE);
    nw_wifi_irq_mode(r.polling ? 0 : 1);
    if (nw_wifi_start(&platform, &board)) return unwind(Result::Driver);
    running = true;
    startedMs = platform.now_ms();
    if (fault || !msiReady()) return unwind(Result::Fault);
    return Result::Ok;
}

bool stationReady() {
    return running && nw_wifi_stats.stage >= 4;
}

Result step(unsigned &waitMs) {
    waitMs = 0;
    if (!running) return quarantined ? Result::Quarantined : Result::Busy;
    const bool busy = nw_wifi_step();
    if (fault) return unwind(Result::Fault);
    // Same asynchronous registration budget as caihong. A synchronous
    // driver call must still return before the executor can check its clock.
    if (!stationReady() && platform.now_ms() - startedMs >= 25000)
        return unwind(Result::Timeout);
    if (!busy && !__atomic_load_n(&pending, __ATOMIC_ACQUIRE))
        waitMs = nw_wifi_wait_ms(active.resources.polling ? 1 : 10);
    return Result::Ok;
}

Result stop() {
    if (!running) return quarantined ? Result::Quarantined : Result::Busy;
    return unwind(Result::Ok);
}

#ifdef KERNEL
Result start(const Link &link, const nw_wifi_events &events) {
    if (attempted || active.msi) return Result::Busy;
    if (!link.wake) return Result::Invalid;
    control::wakeWorker = link.wake;
    const Owner ops{link.acquire, link.release, control::open, control::close};
    lx_platform native{};
    native.now_ns = []() {
        uint64_t ns;
        absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
        return ns;
    };
    native.boottime_ns = []() {
        uint64_t ns;
        absolutetime_to_nanoseconds(mach_continuous_time(), &ns);
        return ns;
    };
    native.now_ms = []() -> uint64_t { return platform.now_ns() / 1000000; };
    native.sleep_ms = [](unsigned ms) { IOSleep(ms); };
    native.busy_delay_us = [](unsigned us) { IODelay(us); };
    native.log = [](int level, const char *line) {
        net::observeLog(line);
        IOLog("NX769J ath12k[%d] %s\n", level, line);
    };
    native.halt = []() { for (;;) IOSleep(1000); };
    native.alloc = [](size_t n) -> void * {
        if (!n || n > SIZE_MAX - 16) return nullptr;
        auto *p = static_cast<uint8_t *>(IOMalloc(n + 16));
        if (!p) return nullptr;
        *reinterpret_cast<size_t *>(p) = n + 16;
        return p + 16;
    };
    native.free = [](void *ptr) {
        if (!ptr) return;
        auto *p = static_cast<uint8_t *>(ptr) - 16;
        IOFree(p, *reinterpret_cast<size_t *>(p));
    };
    native.preempt_disable = []() { _disable_preemption(); };
    native.preempt_enable = []() { _enable_preemption(); };
    return start(ops, events, native);
}
#endif
} // namespace nx_wifi
