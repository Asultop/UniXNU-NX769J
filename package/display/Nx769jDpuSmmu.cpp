// SPDX-License-Identifier: BSD-2-Clause-Patent
// Display-owned SM8650 DPU stream mapping. Never edit an SMR, S2CR or CBAR.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <kern/task.h>
#include <pexpert/pexpert.h>
#include <libkern/libkern.h>

#include "Nx769jDpuSmmu.h"
#include "../usb/AppsSmmuLock.h"

extern "C" {
volatile uint32_t nx769j_display_dpu_state = 0;
}

namespace {
using namespace nx769j_dpu_smmu;

constexpr uint32_t kReady = 1u << 31;
constexpr uint32_t kActive = 0x1027; // ASIDPNE, CFRE, AFE, TRE, M. No fault IRQ handler.
constexpr uint32_t kOffsets[] = {0x10, 0x30, 0x20, 0x24, 0x38};
struct Context {
    uint32_t words[sizeof(kOffsets) / sizeof(kOffsets[0])];
};

IOMemoryMap *gSmmuMap;
IOBufferMemoryDescriptor *gTablesDesc;
uint64_t *gTables;
uint64_t gCb;
IOLock *gLock;
uint64_t gLeafAttrs;
Probe gProbe;
Context gInstalled;
bool gStarted;
bool gOccupied[kSlots];

// All callers supply a physical register address, including context-bank reads.
volatile uint32_t *reg(uint64_t address)
{
    if (address < kSmmuBase || address - kSmmuBase >= kSmmuBytes || (address & 3u))
        return nullptr;
    return reinterpret_cast<volatile uint32_t *>(gSmmuMap->getVirtualAddress()) +
           (address - kSmmuBase) / 4;
}

uint32_t read32(uint64_t address)
{
    volatile uint32_t *word = reg(address);
    return word ? *word : 0xffffffffu;
}

void writeCb(uint32_t offset, uint32_t value)
{
    volatile uint32_t *word = reg(gCb + offset);
    if (!word) return;
    *word = value;
#if defined(__aarch64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

void clean(const void *start, size_t length)
{
#if defined(__aarch64__)
    for (size_t offset = 0; offset < length; offset += 64)
        __asm__ volatile("dc civac, %0" :: "r"(static_cast<const uint8_t *>(start) + offset) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    (void)start;
    (void)length;
#endif
}

bool tlbFlush()
{
    writeCb(0x610, gProbe.asid); // TLBIASID, all display leaves are non-global.
    writeCb(0x7f0, 0);
    for (uint32_t spin = 0; spin < 100000; ++spin)
        if ((read32(gCb + 0x7f4) & 1u) == 0) return true;
    return false;
}

bool matches(const Context &context)
{
    for (size_t i = 0; i < sizeof(kOffsets) / sizeof(kOffsets[0]); ++i)
        if (read32(gCb + kOffsets[i]) != context.words[i]) return false;
    return true;
}

void program(const Context &context)
{
    // Program the translation format before TTBR0, while SCTLR.M is clear.
    for (size_t i = 0; i < sizeof(kOffsets) / sizeof(kOffsets[0]); ++i)
        writeCb(kOffsets[i], context.words[i]);
}

bool restoreContext(const Context &old)
{
    writeCb(0, gProbe.sctlr);
    if (read32(gCb) != gProbe.sctlr) return false;
    program(old);
    const uint32_t fsr = read32(gCb + 0x58) & kFaults;
    if (fsr) writeCb(0x58, fsr);
    if (fsr & (1u << 30)) writeCb(0x8, 1);
    return tlbFlush() && matches(old) && read32(gCb) == gProbe.sctlr &&
           !(read32(gCb + 0x58) & kFaults);
}

void releaseResources()
{
    if (gLock) IOLockFree(gLock);
    gLock = nullptr;
    gTables = nullptr;
    OSSafeReleaseNULL(gTablesDesc);
    OSSafeReleaseNULL(gSmmuMap);
}

bool ready()
{
    return (__atomic_load_n(&nx769j_display_dpu_state, __ATOMIC_ACQUIRE) & kReady) != 0;
}

bool mapSlot(unsigned slot, const uint64_t *pages, unsigned count)
{
    // The display work loop releases an idle slot before completing its old
    // descriptor. A failed release must keep that descriptor pinned.
    if (!ready() || gOccupied[slot] == (count != 0)) return false;
    if (read32(gCb) != kActive || !matches(gInstalled) || (read32(gCb + 0x58) & kFaults) ||
        read32(kSmmuBase + 0x800 + 4 * gProbe.slot) != gProbe.smr ||
        read32(kSmmuBase + 0xc00 + 4 * gProbe.slot) != gProbe.s2cr) {
        __atomic_store_n(&nx769j_display_dpu_state, 0, __ATOMIC_RELEASE);
        printf("NX769J DISPLAY SMMU slot=%u context-lost\n", slot);
        return false;
    }
    if (!fillSlot(gTables, slot, pages, count, gLeafAttrs, gProbe.inputBits)) return false;
    uint64_t *table = slotTable(gTables, slot);
    clean(table, kSlotTables * 4096u);
    if (!tlbFlush() || (read32(gCb + 0x58) & kFaults)) {
        // Never return this IOVA. Clear unpublished leaves before the caller
        // releases the new buffer. Leave all other live scanouts intact.
        __atomic_store_n(&nx769j_display_dpu_state, 0, __ATOMIC_RELEASE);
        if (count) {
            fillSlot(gTables, slot, nullptr, 0, gLeafAttrs, gProbe.inputBits);
            clean(table, kSlotTables * 4096u);
            tlbFlush();
        }
        printf("NX769J DISPLAY SMMU slot=%u count=%u sync-failed\n", slot, count);
        return false;
    }
    gOccupied[slot] = count != 0;
    return true;
}
} // namespace

extern "C" uint32_t nx769j_display_dpu_map(unsigned slot, const uint64_t *pages, unsigned count)
{
    using namespace nx769j_dpu_smmu;
    if (!ready() || slot >= kSlots || count > kSlotBytes / 4096u ||
        (pages == nullptr) != (count == 0)) return 0;
    IOLockLock(gLock);
    const bool synced = mapSlot(slot, pages, count);
    IOLockUnlock(gLock);
    return synced ? kWindow + slot * kSlotBytes : 0;
}

extern "C" void nx769j_display_dpu_start(void)
{
    using namespace nx769j_dpu_smmu;
    if (__atomic_exchange_n(&gStarted, true, __ATOMIC_ACQ_REL)) return;
    uint32_t enabled = 1, coherent = 1, walkCoherent = 0, directMode = 2;
    PE_parse_boot_argn("nx769j-display-smmu", &enabled, sizeof(enabled));
    PE_parse_boot_argn("dpu-scanout", &directMode, sizeof(directMode));
    if (directMode != 2 || enabled != 1) {
        printf("NX769J DISPLAY SMMU start=skipped direct=%u enabled=%u\n", directMode, enabled);
        return;
    }
    PE_parse_boot_argn("nx769j-display-smmu-coh", &coherent, sizeof(coherent));
    PE_parse_boot_argn("nx769j-display-smmu-walk-coh", &walkCoherent, sizeof(walkCoherent));
    IODeviceMemory *memory = IODeviceMemory::withRange(kSmmuBase, kSmmuBytes);
    gSmmuMap = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    if (!gSmmuMap || !gSmmuMap->getVirtualAddress() || gSmmuMap->getLength() < kSmmuBytes) {
        releaseResources();
        printf("NX769J DISPLAY SMMU start=map-failed\n");
        return;
    }

    gTablesDesc = IOBufferMemoryDescriptor::inTaskWithOptions(
        kernel_task,
        static_cast<IOOptionBits>(kIODirectionInOut) |
            static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous) |
            static_cast<IOOptionBits>(kIOMemoryMapperNone),
        kTableBytes, 4096);
    gLock = IOLockAlloc();
    if (!gTablesDesc || !gLock) {
        releaseResources();
        printf("NX769J DISPLAY SMMU start=table-alloc-failed\n");
        return;
    }
    gTables = static_cast<uint64_t *>(gTablesDesc->getBytesNoCopy());
    IOByteCount length = 0;
    const uint64_t tablePhysical = gTablesDesc->getPhysicalSegment(0, &length, kIOMemoryMapperNone);
    gLeafAttrs = (1ull << 11) | (1ull << 10) | (1ull << 6) | (coherent ? 3ull << 8 : 0);

    AppsSmmuLock guard;
    if (!guard.ready() || !inspect(read32, gProbe)) {
        printf("NX769J DISPLAY SMMU start=refused id0=%x id1=%x id2=%x\n",
               read32(kSmmuBase + 0x20), read32(kSmmuBase + 0x24), read32(kSmmuBase + 0x28));
        releaseResources();
        return;
    }
    if (length < kTableBytes || !buildTables(gTables, kTableBytes, tablePhysical, gLeafAttrs, gProbe.inputBits)) {
        releaseResources();
        printf("NX769J DISPLAY SMMU start=table-physical-failed\n");
        return;
    }
    clean(gTables, kTableBytes);

    gCb = kSmmuBase + (gProbe.pages + gProbe.bank) * 4096u;
    Context old{};
    for (size_t i = 0; i < sizeof(kOffsets) / sizeof(kOffsets[0]); ++i)
        old.words[i] = read32(gCb + kOffsets[i]);
    const uint32_t tcr = 32u | (walkCoherent ? 0x3500u : 0u) | (1u << 23);
    gInstalled = {{gProbe.paSize | (7u << 15), tcr, uint32_t(tablePhysical),
                   uint32_t(tablePhysical >> 32) | (gProbe.asid << 16), coherent ? 0xffu : 0x44u}};

    Probe current{};
    if (!inspect(read32, current) || current.slot != gProbe.slot || current.bank != gProbe.bank ||
        current.pages != gProbe.pages || current.asid != gProbe.asid || current.sctlr != gProbe.sctlr ||
        current.cbar != gProbe.cbar || current.cba2r != gProbe.cba2r || !matches(old)) {
        releaseResources();
        printf("NX769J DISPLAY SMMU start=context-changed\n");
        return;
    }
    program(gInstalled);
    bool installed = matches(gInstalled) && tlbFlush();
    if (installed) {
        writeCb(0, kActive);
        installed = read32(gCb) == kActive;
    }
    uint32_t waitedUs = 0;
    uint32_t fault = read32(gCb + 0x58);
    while (installed && !(fault & kFaults) && waitedUs < 50000) {
        IODelay(500);
        waitedUs += 500;
        fault = read32(gCb + 0x58);
    }
    if (!installed || (fault & kFaults) || read32(gCb) != kActive || !matches(gInstalled)) {
        const bool restored = restoreContext(old);
        // If hardware could still walk the new tables, retain their allocation.
        if (restored) releaseResources();
        printf("NX769J DISPLAY SMMU start=%s fsr=0x%x us=%u restored=%u\n",
               (fault & kFaults) ? "fault" : "install-readback-failed", fault, waitedUs, unsigned(restored));
        return;
    }

    __atomic_store_n(&nx769j_display_dpu_state, kReady | gProbe.bank, __ATOMIC_RELEASE);
    printf("NX769J DISPLAY SMMU start=ok stream=%04x slot=%u bank=%u window=0x%x "
           "table=0x%llx groups=%u valid=%u bits=%u asid=%u fsr=0x%x us=%u\n",
           kStream, gProbe.slot, gProbe.bank, kWindow, static_cast<unsigned long long>(tablePhysical),
           gProbe.groups, gProbe.valid, gProbe.inputBits, gProbe.asid, fault, waitedUs);
}
