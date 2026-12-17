// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J stage 1: bounded read-only GCC and TLMM snapshots, no radio or link operations.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include "WifiRadio.h"

namespace {
template<class Visit>
void withReadOnly(uint64_t address, unsigned length, Visit visit) {
    IODeviceMemory *mem = IODeviceMemory::withRange(address, length);
    IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache) : nullptr;
    if (map && map->getVirtualAddress() && map->getLength() >= length) {
        auto base = reinterpret_cast<const volatile uint32_t *>(map->getVirtualAddress());
        visit(base);
    }
    if (map) map->release();
    if (mem) mem->release();
}

auto load(const volatile uint32_t *base) {
    return [base](unsigned offset) {
        uint32_t value = base[offset / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return value;
    };
}
} // namespace

extern "C" void nx769j_wifi_survey(void);
extern "C" void nx769j_wifi_survey(void) {
    auto arg = [](const char *key, unsigned expected) {
        unsigned v = 0;
        return PE_parse_boot_argn(key, &v, sizeof(v)) && v == expected;
    };
    unsigned other = 0;
    if (!arg("nx769j-wifi-ro", 1) || !arg("nx769j-cdc", 1) || !arg("nx769j-cdc-early", 1) || !arg("nx769j-cdc-wd", 1) ||
        !arg("nx769j-bcl", 1) || !arg("nx769j-ufs-ro", 1) || !arg("nx769j-root", 1) ||
        !arg("data-persist", 0) || !arg("sheng-data-persist", 0) ||
        PE_parse_boot_argn("wifi", &other, sizeof(other))) return;

    nx_wifi::Report r = {};
    auto status = nx_wifi::Status::Map;
    withReadOnly(nx_wifi::Base, nx_wifi::Size, [&](const volatile uint32_t *base) {
        status = nx_wifi::inspect(load(base), r);
    });
    printf("NX769J WIFI gcc status=%u reads=%u core=%x phy=%x off=%x writes=0\n",
           unsigned(status), r.reads, r.core, r.phy, r.off);

    if (!arg("nx769j-bt-ro", 1) || PE_parse_boot_argn("bluetooth", &other, sizeof(other))) return;
    nx_radio::Clocks clocks{};
    auto bt = nx_wifi::Status::Map;
    withReadOnly(nx_radio::Gcc, nx_radio::Length, [&](const volatile uint32_t *base) {
        bt = nx_radio::inspectClocks(load(base), clocks);
    });
    printf("NX769J BT gcc status=%u reads=%u se=%x off=%x writes=0\n",
           unsigned(bt), clocks.reads, clocks.se, clocks.off);
    // qcom_cmd_db_find (sheng QcomRpmh.c) parses a plain byte copy, so stage the
    // read-only cmd-db window in kernel memory once. reads counts the words read.
    unsigned valid = 0, reads = 0;
    auto *words = static_cast<uint32_t *>(IOMalloc(nx_radio::CmdDbSize));
    if (words) {
        withReadOnly(nx_radio::CmdDbBase, nx_radio::CmdDbSize, [&](const volatile uint32_t *base) {
            for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) {
                words[i] = base[i];
                ++reads;
            }
        });
        if (reads == nx_radio::CmdDbSize / 4) {
            __asm__ volatile("dmb oshld" ::: "memory");
            valid = nx_radio::identify(reinterpret_cast<const uint8_t *>(words), nx_radio::CmdDbSize);
        }
        IOFree(words, nx_radio::CmdDbSize);
    }
    printf("NX769J WCN rails valid=%x reads=%u writes=0\n", valid, reads);
    if (valid != 0xff || status != nx_wifi::Status::Stable || bt != nx_wifi::Status::Stable) return;

    using namespace nx_radio;
    Pins pins{};
    auto result = nx_wifi::Status::Map;
    withReadOnly(PinsBase + RadioFirst * PinStride, RadioSize, [&](const volatile uint32_t *radio) {
        withReadOnly(PinsBase + PcieFirst * PinStride, PcieSize, [&](const volatile uint32_t *pcie) {
            result = inspectPins([&](unsigned pin, unsigned reg) {
                const bool link = pin >= PcieFirst;
                const unsigned offset = (pin - (link ? PcieFirst : RadioFirst)) * PinStride + reg;
                if (offset + 4 > (link ? PcieSize : RadioSize)) return uint32_t(UINT32_MAX);
                return load(link ? pcie : radio)(offset);
            }, pins);
        });
    });
    printf("NX769J WCN pins status=%u reads=%u mux=%x oe=%x in=%x latch=%x writes=0\n",
           unsigned(result), pins.reads, pins.mux, pins.oe, pins.input, pins.latch);
}
