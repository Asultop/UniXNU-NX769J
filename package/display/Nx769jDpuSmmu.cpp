// SPDX-License-Identifier: BSD-2-Clause-Patent
// Display-owned SM8650 DPU stream mapping. Never edit an SMR, S2CR or CBAR.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <kern/task.h>
#include <pexpert/pexpert.h>
#include <libkern/libkern.h>

#include "Nx769jDpuSmmu.h"
#include "Nx769jScanoutMode.h"
#include "dpu/z60u/NX721JDpuRoute26.h"
#include "dpu/z60u/ZornDpuPages26.h"
#include "../usb/AppsSmmuLock.h"

extern "C" {
volatile uint32_t nx769j_display_dpu_state = 0;
}

namespace {
using namespace nx769j_dpu_smmu;

constexpr uint32_t kReady = 1u << 31;
// Match the APPS SMMU DMA domain. Do not require the optional ASIDPNE
// hint to stick. No context fault IRQ or stall handler is installed.
constexpr uint32_t kActive = 0x27; // CFRE, AFE, TRE, M
constexpr uint32_t kTcr2Fields = 0x38017u; // SEP, AS, PASIZE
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
unsigned gPageCount[kSlots];
// K80 ZornDpuSmmu26::tryPresent cold binding audit. The display lock
// serializes the scratch space. Keep its 64 KiB off the kernel stack.
ZornDpuPages26 gPageAudit{};
uint64_t gTablePhysical;
constexpr unsigned kGopSlots = 4;
static_assert(kSlotBytes == ZornDpuPages26::MaxPages * 4096u && kGopSlots <= kSlots);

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

bool tlbFlush(const char *stage = nullptr)
{
    writeCb(0x610, gProbe.asid); // TLBIASID, all display leaves are non-global.
    writeCb(0x7f0, 0);
    for (uint32_t spin = 0; spin < 100000; ++spin)
        if ((read32(gCb + 0x7f4) & 1u) == 0) return true;
    if (stage) printf("NX769J DISPLAY SMMU readback=%s off=7f4 busy=1\n", stage);
    return false;
}

bool checkWord(uint32_t offset, uint32_t expected, const char *stage)
{
    const uint32_t actual = read32(gCb + offset);
    if (actual == expected) return true;
    if (stage) {
        // Never put a TTBR, table address or ASID in a refusal record.
        if (offset == 0x20 || offset == 0x24) {
            const uint32_t diff = actual ^ expected;
            printf("NX769J DISPLAY SMMU readback=%s off=%x base_diff=%u asid_diff=%u\n",
                   stage, offset, unsigned(offset == 0x20 || (diff & 0xffffu)),
                   unsigned(offset == 0x24 && (diff >> 16)));
        } else {
            printf("NX769J DISPLAY SMMU readback=%s off=%x want=%x got=%x\n",
                   stage, offset, expected, actual);
        }
    }
    return false;
}

bool matches(const Context &context, const char *stage = nullptr)
{
    for (size_t i = 0; i < sizeof(kOffsets) / sizeof(kOffsets[0]); ++i)
        if (!checkWord(kOffsets[i], context.words[i], stage)) return false;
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

// Read only. A new overlapping stream or peer in our context bank is
// invisible to a check of the selected SMR/S2CR pair alone.
bool routeUnchanged()
{
    NxDpuRoute26::Route r{};
    const auto read = [](uint32_t off) { return read32(kSmmuBase + off); };
    const auto result = NxDpuRoute26::sample(read, r, gProbe.smr);
    if (result == NxDpuRoute26::Result::Confirmed && r.slot == gProbe.slot &&
        r.bank == gProbe.bank && r.s2cr == gProbe.s2cr && r.attributes == gProbe.cba2r &&
        read(0x1000u + 4 * r.bank) == gProbe.cbar) return true;
    static unsigned rejects;
    const auto n = ++rejects;
    if (!(n & (n - 1)))
        printf("NX769J Z60U DPU route=refused census=%u count=%u\n", unsigned(result), n);
    return false;
}

void reportInspection(const char *stage, const Inspection &d)
{
    printf("NX769J DISPLAY SMMU inspect=%s why=%s cr0=%x id=%x/%x/%x valid_seen=%u "
           "slot=%x smr=%x s2cr=%x peer=%x/%x/%x\n",
           stage, d.reason ? d.reason : "changed", d.cr0, d.id0, d.id1, d.id2,
           d.seen, d.slot, d.smr, d.s2cr, d.peer, d.peerSmr, d.peerRoute);
    if (d.slot != UINT32_MAX)
        printf("NX769J DISPLAY SMMU bank=%u cbar=%x cba2r=%x sctlr=%x fsr=%x tlb=%x\n",
               d.s2cr & 255u, d.cbar, d.cba2r, d.sctlr, d.fsr, d.tlb);
}

bool mapSlot(unsigned slot, const uint64_t *pages, unsigned count)
{
    // The display work loop releases an idle slot before completing its old
    // descriptor. A failed release must keep that descriptor pinned.
    if (!ready() || gOccupied[slot] == (count != 0)) return false;
    if (!routeUnchanged() || read32(gCb) != kActive || !matches(gInstalled) ||
        (read32(gCb + 0x58) & kFaults) || (read32(gCb + 0x7f4) & 1u) ||
        read32(kSmmuBase + 0x800 + 4 * gProbe.slot) != gProbe.smr ||
        read32(kSmmuBase + 0xc00 + 4 * gProbe.slot) != gProbe.s2cr) {
        __atomic_store_n(&nx769j_display_dpu_state, 0, __ATOMIC_RELEASE);
        printf("NX769J DISPLAY SMMU slot=%u context-lost\n", slot);
        return false;
    }
    // The GOP owns slots 0..3. Companion apertures 4..7 are independent
    // aliases by design. Compare every incoming GOP page to all GOP slots,
    // the complete splash and every page of the contiguous table allocation.
    if (count && slot < kGopSlots &&
        !gPageAudit.disjoint(pages, count, kSplash, kSplashEnd, kTableBytes / 4096u,
            [](unsigned i) { return gTablePhysical + uint64_t(i) * 4096u; },
            slotTable(gTables, 0), kGopSlots, gLeafAttrs | 3u)) {
        static unsigned rejects;
        const auto n = ++rejects;
        if (!(n & (n - 1)))
            printf("NX769J Z60U DPU pages=refused slot=%u count=%u\n", slot, n);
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
    gPageCount[slot] = count;
    gOccupied[slot] = count != 0;
    return true;
}
} // namespace

// The presenter calls this at admission and before retiring an old slot.
// Neither a busy mapping writer nor a changed route grants a receipt.
extern "C" bool nx769j_display_dpu_route(void)
{
    if (!ready() || !gLock || !IOLockTryLock(gLock)) return false;
    const bool valid = ready() && routeUnchanged() && read32(gCb) == kActive &&
        matches(gInstalled) && !(read32(gCb + 0x58) & kFaults) && !(read32(gCb + 0x7f4) & 1u);
    // A conclusive loss of the display domain cannot be repaired by a
    // later matching read. Existing mappings stay pinned. Lock contention
    // above is a transient refusal and never revokes the domain.
    if (!valid) __atomic_store_n(&nx769j_display_dpu_state, 0, __ATOMIC_RELEASE);
    IOLockUnlock(gLock);
    return valid;
}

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

// Only called while preparing a companion or checking a completed offer.
// This never reprograms a stream or clears a fault behind the active scanout.
extern "C" bool nx769j_display_dpu_live(unsigned slot)
{
    if (!ready() || slot < 4 || slot > 6 || !gLock || !IOLockTryLock(gLock)) return false;
    const bool ok = ready() && gOccupied[slot] && read32(gCb)==kActive &&
        matches(gInstalled) && !(read32(gCb+0x58)&kFaults) &&
        read32(kSmmuBase+0x800+4*gProbe.slot)==gProbe.smr &&
        read32(kSmmuBase+0xc00+4*gProbe.slot)==gProbe.s2cr;
    IOLockUnlock(gLock);
    return ok;
}

extern "C" void nx769j_display_dpu_start(void)
{
    using namespace nx769j_dpu_smmu;
    if (__atomic_exchange_n(&gStarted, true, __ATOMIC_ACQ_REL)) return;
    uint32_t enabled = 1, coherent = 1, walkCoherent = 0;
    const uint32_t directMode = nx769j_scanout_mode();
    PE_parse_boot_argn("nx769j-display-smmu", &enabled, sizeof(enabled));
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
    Inspection first{};
    if (!guard.ready() || !inspect(read32, gProbe, &first)) {
        reportInspection("initial", first);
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
    // CBA2R.VA64 and CBAR already select the inherited S1 view. Preserve
    // its non-owned TCR2 bits (including TBI) exactly, as in QcomUsbDmaDomain.
    // AS selects the AArch64 ASID format before TTBR0. The chosen ASID
    // remains in the collision-checked low range. All readbacks stay exact.
    const uint32_t tcr2 = (old.words[0] & ~kTcr2Fields) | 0x38010u | gProbe.paSize;
    gInstalled = {{tcr2, tcr, uint32_t(tablePhysical),
                   uint32_t(tablePhysical >> 32) | (gProbe.asid << 16), coherent ? 0xffu : 0x44u}};

    Probe current{};
    Inspection second{};
    if (!inspect(read32, current, &second) || first.cr0 != second.cr0 || first.id0 != second.id0 ||
        first.id1 != second.id1 || first.id2 != second.id2 ||
        current.slot != gProbe.slot || current.bank != gProbe.bank ||
        current.smr != gProbe.smr || current.s2cr != gProbe.s2cr ||
        current.pages != gProbe.pages || current.asid != gProbe.asid || current.sctlr != gProbe.sctlr ||
        current.cbar != gProbe.cbar || current.cba2r != gProbe.cba2r ||
        !routeUnchanged() || !matches(old)) {
        reportInspection("recheck", second);
        releaseResources();
        printf("NX769J DISPLAY SMMU start=context-changed\n");
        return;
    }
    printf("NX769J DISPLAY SMMU selected slot=%u bank=%u smr=%x s2cr=%x cbar=%x cba2r=%x sctlr=%x\n",
           gProbe.slot, gProbe.bank, gProbe.smr, gProbe.s2cr, gProbe.cbar, gProbe.cba2r, gProbe.sctlr);
    program(gInstalled);
    bool installed = matches(gInstalled, "config") && tlbFlush("sync");
    if (installed) {
        writeCb(0, kActive);
        installed = checkWord(0, kActive, "enable");
    }
    uint32_t waitedUs = 0;
    uint32_t fault = read32(gCb + 0x58);
    while (installed && !(fault & kFaults) && waitedUs < 50000) {
        IODelay(500);
        waitedUs += 500;
        fault = read32(gCb + 0x58);
    }
    if (!installed || (fault & kFaults) || !checkWord(0, kActive, "settled") ||
        !matches(gInstalled, "settled")) {
        const bool restored = restoreContext(old);
        // If hardware could still walk the new tables, retain their allocation.
        if (restored) releaseResources();
        printf("NX769J DISPLAY SMMU start=%s fsr=0x%x us=%u restored=%u\n",
               (fault & kFaults) ? "fault" : "install-readback-failed", fault, waitedUs, unsigned(restored));
        return;
    }

    gTablePhysical = tablePhysical;
    __atomic_store_n(&nx769j_display_dpu_state, kReady | gProbe.bank, __ATOMIC_RELEASE);
    printf("NX769J DISPLAY SMMU start=ok stream=%04x slot=%u bank=%u window=0x%x "
           "table=0x%llx groups=%u valid=%u bits=%u asid=%u fsr=0x%x us=%u\n",
           kStream, gProbe.slot, gProbe.bank, kWindow, static_cast<unsigned long long>(tablePhysical),
           gProbe.groups, gProbe.valid, gProbe.inputBits, gProbe.asid, fault, waitedUs);
}

extern "C" void nx769j_display_dpu_retire(void)
{
    // Keep SMMU resources owned by the resident display backend. Retire only
    // the lifecycle publication; a future carrier must restore the saved
    // context before freeing tables or handing the window back.
    __atomic_store_n(&nx769j_display_dpu_state, 0, __ATOMIC_RELEASE);
}

// Only a published slot in the current display domain may be used as a fence key.
extern "C" const uint64_t *nx769j_display_dpu_checked_leaves(uint32_t iova, unsigned pages)
{
    using namespace nx769j_dpu_smmu;
    unsigned slot = (iova - kWindow) / kSlotBytes;
    if (iova < kWindow || slot >= kSlots || iova != kWindow + slot*kSlotBytes ||
        !ready() || !gLock || !IOLockTryLock(gLock)) return nullptr;
    const bool valid = ready() && gOccupied[slot] && (!pages || pages == gPageCount[slot]) &&
        read32(gCb)==kActive && matches(gInstalled) && !(read32(gCb+0x58)&kFaults) &&
        read32(kSmmuBase+0x800+4*gProbe.slot)==gProbe.smr &&
        read32(kSmmuBase+0xc00+4*gProbe.slot)==gProbe.s2cr;
    auto result = valid ? slotTable(gTables,slot) : nullptr;
    IOLockUnlock(gLock);
    return result;
}
extern "C" const uint64_t *nx769j_display_dpu_leaves(uint32_t iova) {
    return nx769j_display_dpu_checked_leaves(iova,0);
}
