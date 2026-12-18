// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single cold NX769J PCIe0 worker. Uses the stock Kiwi pinctrl and GCC
// branches, caihong's reset timing and the NX769J SMMU and ITS resources.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include "WifiPlatformDma.h"
#include "battery/adsp/ProxyPower.h"
#include "../drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650GeniUart.h"

extern "C" bool sm8650_apps_smmu_lock(void);
extern "C" void sm8650_apps_smmu_unlock(void);

namespace nx_wifi::platform {
namespace {
using nx769j_power::AppsRsc;
Providers providers;
const char *reason;
void (*wakeWorker)();
bool attempted;

void delay(unsigned us) {
    if (us >= 1000) IOSleep(us / 1000);
    if (us % 1000) IODelay(us % 1000);
}

struct Window {
    uint32_t base, size;
    IOMemoryMap *map;
    uintptr_t va;
    bool open(uint32_t pa, uint32_t length, bool ro = false) {
        if (map) return false;
        IODeviceMemory *mem = IODeviceMemory::withRange(pa, length);
        if (!mem) return false;
        map = mem->map(kIOMapAnywhere | kIOMapInhibitCache | (ro ? kIOMapReadOnly : 0));
        mem->release();
        if (!map || !map->getVirtualAddress() || map->getLength() < length ||
            (map->getVirtualAddress() & 3)) {
            close();
            return false;
        }
        base = pa;
        size = length;
        va = map->getVirtualAddress();
        return true;
    }
    void close() {
        if (map) map->release();
        *this = {};
    }
};

// Once bound, the WCN controller retains DRV2 independently of PCIe.
Window drv;
uint32_t *readCommandDb() {
    Window db{};
    if (!db.open(nx_radio::CmdDbBase, nx_radio::CmdDbSize, true)) return nullptr;
    auto *copy = static_cast<uint32_t *>(IOMallocData(nx_radio::CmdDbSize));
    if (copy) {
        auto *source = reinterpret_cast<const volatile uint32_t *>(db.va);
        for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) copy[i] = source[i];
        __asm__ volatile("dmb oshld" ::: "memory");
    }
    db.close();
    return copy;
}

struct Hardware {
    Window windows[15]; // 14 link windows and the optional read-only RC0 SM
    unsigned count;
    bool claimed, link, routed, unsafe;
    const uint32_t *commands;
    IOBufferMemoryDescriptor *arena, *tables, *sink;
    Port port;
    crm::Lease bandwidth;
    bool voted;
    Translation dma;
    transport::Resources firmware;

    bool pinned() const {
        const auto &w = providers.wcn;
        return claimed && providers.owned(providers.context) && w.owned(w.context);
    }

    bool owned() const {
        const auto &g = providers.interconnect;
        return pinned() && (providers.coldCrm || g.owned(g.context)) &&
               !bandwidth.quarantined() && (!voted || bandwidth.owned());
    }

    bool sameCommands(const uint8_t *db, size_t bytes) const {
        if (!pinned() || !commands || db != reinterpret_cast<const uint8_t *>(commands) ||
            bytes != nx_radio::CmdDbSize) return false;
        auto *fresh = readCommandDb();
        if (!fresh) return false;
        const bool same = !__builtin_memcmp(db, fresh, bytes);
        IOFreeData(fresh, bytes);
        return same && pinned();
    }

    bool map(uint32_t pa, unsigned size, bool ro = false) {
        if (!owned() || count == sizeof(windows) / sizeof(*windows) ||
            !windows[count].open(pa, size, ro)) return false;
        ++count;
        return true;
    }

    uintptr_t address(uint32_t pa, unsigned width) const {
        if (!owned() || (pa & (width - 1))) return 0;
        for (unsigned i = 0; i < count; ++i) {
            const Window &w = windows[i];
            if (transport::contains(w.base, w.size, pa, width)) return w.va + (pa - w.base);
        }
        return 0;
    }

    bool load(uint32_t pa, unsigned width, uint32_t &v) const {
        const uintptr_t p = address(pa, width);
        if (!p) return false;
        if (width == 4) v = *reinterpret_cast<volatile uint32_t *>(p);
        else if (width == 2) v = *reinterpret_cast<volatile uint16_t *>(p);
        else if (width == 1) v = *reinterpret_cast<volatile uint8_t *>(p);
        else return false;
        __asm__ volatile("dmb oshld" ::: "memory");
        return true;
    }

    uint32_t read(uint32_t pa) const {
        uint32_t v;
        return load(pa, 4, v) ? v : UINT32_MAX;
    }

    bool write(uint32_t pa, uint32_t v, unsigned width = 4) {
        const uintptr_t p = address(pa, width);
        if (!p) return false;
        if (width == 4) *reinterpret_cast<volatile uint32_t *>(p) = v;
        else if (width == 2) *reinterpret_cast<volatile uint16_t *>(p) = uint16_t(v);
        else if (width == 1) *reinterpret_cast<volatile uint8_t *>(p) = uint8_t(v);
        else return false;
        __asm__ volatile("dsb sy" ::: "memory");
        return true;
    }

    bool update(uint32_t pa, uint32_t mask, uint32_t bits) {
        if (pa >= vote && pa < vote + 4096) {
            auto *reg = reinterpret_cast<volatile uint32_t *>(address(pa, 4));
            return reg && sm8650_gcc_update32(reg, mask, bits);
        }
        const auto old = read(pa);
        if (old == UINT32_MAX || !write(pa, (old & ~mask) | bits)) return false;
        const auto check = read(pa);
        return check != UINT32_MAX && (check & mask) == bits;
    }

    static void delay(unsigned us) { platform::delay(us); }

    bool takeBandwidth() {
        if (!owned() || voted || !map(crm::Base, crm::Size) ||
            (!providers.coldCrm && !map(crm::ClockBase, crm::ClockSize, true))) return false;
        const crm::Io io{this,
            [](void *ctx, unsigned off, uint32_t &word) {
                return (off < crm::Size || off == crm::CurrentPerf) &&
                    static_cast<Hardware *>(ctx)->load(crm::Base + off, 4, word);
            },
            [](void *ctx, unsigned off, uint32_t word) {
                return off < crm::Size && static_cast<Hardware *>(ctx)->write(crm::Base + off, word);
            },
            [](void *, unsigned us) { platform::delay(us); }};
        voted = bandwidth.claim(providers.interconnect, io, reinterpret_cast<const uint8_t *>(commands),
                                nx_radio::CmdDbSize, iccMaster, iccSlave);
        return voted && owned();
    }

    bool enterD0() { return voted && owned() && bandwidth.d0(); }

    bool dropBandwidth() {
        if (!bandwidth.release()) return false;
        voted = false;
        return true;
    }

    sm8650_apps_smmu_io bus() {
        return {this,
            [](void *ctx, uint32_t off) {
                return static_cast<Hardware *>(ctx)->read(SM8650_APPS_SMMU_BASE + off);
            },
            [](void *ctx, uint32_t off, uint32_t value) {
                static_cast<Hardware *>(ctx)->write(SM8650_APPS_SMMU_BASE + off, value);
            }};
    }

    bool prepareDma(Msi &msi) {
        reason = "dma-allocation";
        const IOOptionBits options = IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryMapperNone);
        tables = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, options, tableBytes, 16384);
        arena = IOBufferMemoryDescriptor::inTaskWithOptions(
            kernel_task, options | kIOMapWriteCombineCache, arenaBytes, 16384);
        if (!tables || !arena || !tables->getBytesNoCopy() || !arena->getBytesNoCopy() ||
            (uintptr_t(arena->getBytesNoCopy()) & 4095)) return false;
        auto physical = [&](bool table, unsigned off) -> uint64_t {
            IOByteCount length = 0;
            const auto pa = (table ? tables : arena)->getPhysicalSegment(off, &length, kIOMemoryMapperNone);
            return length >= 4096 ? pa : 0;
        };
        uint64_t root = 0;
        auto *words = static_cast<uint64_t *>(tables->getBytesNoCopy());
        if (providers.polling) {
            reason = "msi-private-page";
            // Own a complete native page. Map only its first 4 KiB for
            // endpoint writes and keep it outside both packet allocators.
            constexpr unsigned size = 16384;
            sink = IOBufferMemoryDescriptor::inTaskWithOptions(
                kernel_task, options | kIOMapWriteCombineCache, size, size);
            if (!sink || !sink->getBytesNoCopy()) return false;
            IOByteCount length = 0;
            msi.sink = sink->getPhysicalSegment(0, &length, kIOMemoryMapperNone);
            if (length < 4096 || !msi.valid(true)) return false;
            __builtin_memset(sink->getBytesNoCopy(), 0, size);
        }
        reason = "dma-pages";
        if (!build(words, physical, root, msi)) return false;
        __builtin_memset(arena->getBytesNoCopy(), 0, arenaBytes);
        for (unsigned i = 0; i < tableBytes / 8; i += 8)
            __asm__ volatile("dc civac, %0" :: "r"(words + i) : "memory");
        __asm__ volatile("dsb sy" ::: "memory");

        reason = "smmu-domain";
        if (!sm8650_apps_smmu_lock()) return false;
        const bool ok = dma.attach(bus(), root, delay);
        if (!ok) unsafe = !dma.detach(bus(), delay);
        sm8650_apps_smmu_unlock();
        return ok;
    }

    bool claim() {
        reason = "pcie-icc";
        if (!commands || claimed) return false;
        claimed = providers.claim(providers.context, iccMaster, iccSlave);
        if (!claimed) return false;
        if (providers.coldCrm) {
            if (!port.mapCold(*this, reason)) return false;
            reason = "pcie-crm-map";
            if (!map(crm::ClockBase, crm::ClockSize, true) || !map(crm::SmBase, crm::SmSize, true) ||
                !map(crm::Base, crm::Size, true)) return false;
            reason = "pcie-crm-cold";
            const bool adopted = crm::cold::adopt(*this, providers.interconnect,
                reinterpret_cast<const uint8_t *>(commands), nx_radio::CmdDbSize);
            // The only writable CRM mapping is opened later by takeBandwidth
            // after GDSCs. Keep SM and CLK read-only through the last put.
            windows[--count].close();
            if (!adopted) return false;
            reason = "pcie-changed";
            if (!port.cold(*this)) return false;
            const auto &b = providers.interconnect.prior;
            printf("NX769J WIFI crm cold version=%x cfg=%x/%x active=%x perf=%u writes=0\n",
                   b.version, b.cfg1, b.cfg2, b.active, b.currentPerf);
        } else if (!port.admit(*this, providers.interconnect, commands, reason)) return false;
        reason = "wcn-vote";
        return true;
    }

    bool reserve(transport::Resources &r) {
        if (!owned() || sheng_wcn_power_owners() != 1 || link) return false;
        link = true;
        reason = "pcie-map";
        if (!map(0x110000, 4096) || !map(0x1ff1000, 4096) ||
            !map(SM8650_APPS_SMMU_BASE, SM8650_APPS_SMMU_SIZE)) return false;
        reason = "pcie-not-cold";
        if (!port.cold(*this)) return false;
        Msi msi{};
        if (!providers.polling) {
            reason = "its-reservation";
            routed = true; // drain even an incomplete route
            if (!providers.route(providers.context, transport::its_device, 32,
                [](uint32_t device, uint32_t event) {
                    if (nx_wifi::interrupt(device, event)) wakeWorker();
                }, msi.vectors) || !msi.valid(false)) return false;
        }
        if (!prepareDma(msi)) return false;
        reason = "pcie-changed";
        if (!port.cold(*this) || !port.enable(*this, reason)) return false;
        reason = "pcie-windows";
        if (!map(0x1c00000, 0x3000) || !map(0x1c06000, 0x2000) || !map(0x60000000, 0x2000) ||
            !map(0x60100000, 4096) || !map(bar, barBytes)) return false;
        r = {nullptr, nullptr, reinterpret_cast<void *>(address(bar, 4)), bar, barBytes,
             arena->getBytesNoCopy(), pool, arenaBytes, transport::rid, transport::sid,
             transport::its_device, 0, 0, 0, firmware.amss, firmware.m3, firmware.board, firmware.regdb};
        msi.publish(r, msiPage);
        reason = "pcie-training";
        return owned() && dma.healthy(bus());
    }

    bool withdraw() {
        if (!claimed) return true;
        if (!owned() || !port.quiesce(*this) || (routed && !providers.drain(providers.context)) ||
            unsafe) return false;
        if (dma.touched) {
            if (!sm8650_apps_smmu_lock()) return false;
            const bool detached = dma.detach(bus(), delay);
            sm8650_apps_smmu_unlock();
            if (!detached) return false;
        }
        if (!bandwidth.leaveD0() || !port.restore(*this)) return false;
        link = false;
        return true;
    }

    // Called under the WCN lock only after the link has quiesced and the
    // last WCN request has been restored, or on a partial cold admission.
    bool release() {
        if (!claimed) return true;
        if (link || !providers.owned(providers.context) || !providers.release(providers.context))
            return false;
        claimed = false;
        if (sink) sink->release();
        if (arena) arena->release();
        if (tables) tables->release();
        while (count) windows[--count].close();
        return true;
    }
};
Hardware hw;

bool bindRails(const uint32_t *copy) {
    reason = "wcn-command-db";
    Commands plan{};
    if (!plan.resolve(copy, nx_radio::CmdDbSize)) {
        printf("NX769J WIFI cmd-db count=0 valid=0 writes=0\n");
        return false;
    }
    const auto &v = plan.vrm;
    const auto &b = plan.bcm;
    printf("NX769J WIFI cmd-db count=13 valid=1 ldob15=%x ldoc3=%x ldok6=%x smpc1=%x "
           "smpc3=%x smpc6=%x smpc2=%x smpi4=%x SN4=%x SH1=%x SH0=%x MC0=%x ACV=%x writes=0\n",
           v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], b[0], b[1], b[2], b[3], b[4]);
    auto grant = providers.wcn;
    reason = "wcn-grant-missing";
    if (!grant.owned || !grant.ready || !grant.wlanQualified ||
        !grant.owned(grant.context) || !grant.ready(grant.context, SHENG_WCN_WLAN)) return false;
    reason = "wcn-map";
    if (!drv.open(AppsRsc::Base, AppsRsc::Size)) return false;
    grant.session = {&hw,
        [](void *) { return hw.claim(); },
        [](void *) { return hw.owned(); },
        [](void *) { return !hw.link; },
        [](void *) { return hw.release(); }};
    reason = "wcn-baseline";
    if (grant.owned(grant.context) &&
        !nx_radio::bindWcnDrv2(grant, reinterpret_cast<volatile uint32_t *>(drv.va),
                               drv.size, copy, nx_radio::CmdDbSize)) return true;
    drv.close();
    return false;
}
} // namespace

bool install(const Providers &p) {
    const auto &g = p.interconnect;
    if (attempted || providers.claim || !p.wcn.owned || !p.wcn.ready ||
        !p.wcn.wlanQualified || p.wcn.session.claim || p.wcn.session.owned ||
        p.wcn.session.quiesced || p.wcn.session.release ||
        !p.claim || !p.owned || !p.release ||
        (p.coldCrm ? !crm::cold::vacant(g) : (!g.owned || !g.authenticate)) ||
        (p.polling ? (p.route || p.drain) : (!p.route || !p.drain)))
        return false;
    providers = p;
    return true;
}

const char *status() { return reason ? reason : "idle"; }

Result start(const transport::Resources &f, void (*wake)(), const nw_wifi_events &events) {
    if (attempted) return Result::Busy;
    if (!wake) return Result::Invalid;
    const transport::Blob files[] = {f.amss, f.m3, f.board, f.regdb};
    for (const auto &file : files)
        if (!file.data || !file.bytes || file.bytes > 32u * 1024 * 1024) return Result::Invalid;
    auto *copy = readCommandDb();
    if (!bindRails(copy)) {
        if (copy) IOFreeData(copy, nx_radio::CmdDbSize);
        return Result::Power;
    }
    attempted = true;
    hw.commands = copy;
    hw.firmware = f;
    wakeWorker = wake;
    const pcie::Lease lease{&hw,
        [](void *, transport::Resources &r) { return hw.reserve(r); },
        [](void *) { return hw.owned() && hw.dma.healthy(hw.bus()); },
        [](void *) { return hw.withdraw(); },
        [](void *, uint32_t pa, unsigned width, uint32_t &v) {
            return accessible(pa, width, false) && hw.load(pa, width, v);
        },
        [](void *, uint32_t pa, unsigned width, uint32_t v) {
            return accessible(pa, width, true) && hw.write(pa, v, width);
        },
        [](void *, unsigned us) { delay(us); }};
    reason = "wcn-vote";
    Result result = pcie::start(lease, wake, events);
    hw.commands = nullptr;
    IOFreeData(copy, nx_radio::CmdDbSize);
    if (result == Result::Power && !nx_radio::wlanPowerReleased()) result = Result::Quarantined;
    if (result == Result::Ok) reason = providers.polling ? "driver-polling" : "driver-accepted";
    else if (result == Result::Quarantined) reason = "quarantined";
    else if (result != Result::Power && result != Result::Link) reason = "worker-start";
    return result;
}
} // namespace nx_wifi::platform
