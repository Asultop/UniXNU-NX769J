// SPDX-License-Identifier: BSD-2-Clause-Patent
// 24A446. One transport owner for the diagnostic and authenticated root builds.
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <libkern/crypto/sha2.h>
#include <libkern/libkern.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include "GccUfs.h"
#include "RootDiagnostics.h"
#include "TransferPoll.h"
#include "SmmuTakeover.h"
#include "Nx769jUfsReadOnly.h"

namespace {
#include "RootTransportLayout.h"

// One caller, one DMA slot. Keep mappings and DMA pinned even after timeout.
static struct {
    uintptr_t hc;
    uint8_t *virt;
    uint64_t phys;
    bool ready, poisoned;
} gHost;
static UfsRootDiagnostics gRootDiagnostic;

static uintptr_t mapRegisters(uint64_t base, uint64_t size)
{
    IODeviceMemory *memory = IODeviceMemory::withRange(base, size);
    if (!memory) return 0;
    IOMemoryMap *mapping = memory->map(kIOMapAnywhere | kIOMapInhibitCache);
    memory->release();
    return mapping ? mapping->getVirtualAddress() : 0;
}

static uint32_t read32(uintptr_t base, unsigned offset)
{
    return *reinterpret_cast<volatile uint32_t *>(base + offset);
}

static void write32(uintptr_t base, unsigned offset, uint32_t value)
{
    __asm__ volatile("dsb sy" ::: "memory");
    *reinterpret_cast<volatile uint32_t *>(base + offset) = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

static void hostWrite(unsigned offset, uint32_t value) { write32(gHost.hc, offset, value); }
static IOReturn recordTransport(IOReturn result, uint32_t ocs)
{
    gRootDiagnostic.result = static_cast<uint32_t>(result);
    gRootDiagnostic.ocs = ocs;
    return result;
}

static void cacheCivac(const void *buffer, size_t length)
{
    uintptr_t start = reinterpret_cast<uintptr_t>(buffer);
    for (uintptr_t p = start & ~uintptr_t(63); p < start + length; p += 64)
        __asm__ volatile("dc civac, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

static void cacheInvalidate(const void *buffer, size_t length)
{
    uintptr_t start = reinterpret_cast<uintptr_t>(buffer);
    __asm__ volatile("dsb sy" ::: "memory");
    for (uintptr_t p = start; p < start + length; p += 64)
        __asm__ volatile("dc ivac, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

#include "RootQueue.h"
static bool hostInterruptMode() { return false; }
static uint32_t hostCompletionCount(unsigned) { return 0; }
static void hostWaitCompletion(unsigned, uint32_t, uint64_t) { IODelay(10); }
static void hostWaitDone(uint64_t) {}
#include "RootCommands.h"

static IOReturn hostRead4k(uint8_t lun, uint64_t lba, uint32_t blocks, void *dst)
{
    if (!gHost.ready || lun || !dst || !nxUfsReadRange(lba, blocks)) return kIOReturnBadArgument;
    gRootDiagnostic.lba = lba;
    uint8_t cdb[10] = {0x28};
    putBe32(cdb + 2, static_cast<uint32_t>(lba));
    cdb[8] = static_cast<uint8_t>(blocks);
    uint32_t status;
    IOReturn result = hostScsi(0, cdb, sizeof(cdb), true, blocks * 4096, 1000000, &status);
    if (result == kIOReturnSuccess) memcpy(dst, ufsSlot(0).data, blocks * 4096);
    return result;
}

#include "RootLayout.h"
static RootLayout layout;

static const char *startTransport()
{
    auto &d = gRootDiagnostic;
    d.stage = "controller map";
    gHost.hc = mapRegisters(UFS_HC_BASE, UFS_HC_SIZE);
    if (!gHost.hc) return d.stage;
    d.cap = read32(gHost.hc, 0);
    d.version = read32(gHost.hc, 8);
    d.hcs = read32(gHost.hc, 0x30);
    d.hce = read32(gHost.hc, 0x34);
    printf("NX769J UFS RO HC cap=%08x ver=%08x hcs=%08x hce=%08x\n", d.cap, d.version, d.hcs, d.hce);
    if (!d.cap || d.cap == UINT32_MAX || !(d.hce & 1)) return "controller unavailable";

    d.stage = "DMA allocation";
    IOBufferMemoryDescriptor *dma = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
        IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryPhysicallyContiguous) | IOOptionBits(kIOMemoryMapperNone),
        kDmaBytesOneSlot, 4096);
    if (!dma) return d.stage;
    IOByteCount contiguous = 0;
    gHost.virt = static_cast<uint8_t *>(dma->getBytesNoCopy());
    gHost.phys = dma->getPhysicalSegment(0, &contiguous, kIOMemoryMapperNone);
    if (!gHost.virt || !gHost.phys || (gHost.phys & 4095) || contiguous < kDmaBytesOneSlot ||
        (!(d.cap & (1U << 24)) && gHost.phys > 0x100000000ULL - kDmaBytesOneSlot)) return "DMA geometry";
    bzero(gHost.virt, kDmaBytesOneSlot);
    cacheCivac(gHost.virt, kDmaBytesOneSlot);
    hostSlotGeometryRegionA(1);

    // Plan before stopping the queue. Only the exact UFS SID can be assigned
    // an exclusive idle bank. CPU1 owns the live USB stream (SID 0x40).
    d.stage = "SMMU planning";
    uintptr_t smmu = mapRegisters(0x15000000, 0xd0000);
    if (!smmu) return "SMMU map";
    auto read = [smmu](unsigned reg) { return read32(smmu, reg); };
    auto write = [smmu](unsigned reg, uint32_t val) { write32(smmu, reg, val); };
    UfsSmmuPlan plan = planUfsSmmu(0x60, gHost.phys, kDmaBytesOneSlot, read);
    printf("NX769J UFS RO SMMU slot=%u bank=%u reuse=%u dma=%llx\n", plan.slot, plan.bank,
           unsigned(plan.reuse), (unsigned long long)gHost.phys);
    if (plan.error) return plan.error;
    d.stage = "queue takeover";
    const char *why = nullptr;
    if (!hostStopQueue(&why)) return why;
    why = configureUfsSmmu(plan, 0x60, read, write);
    if (why) return why;
    if (!hostStartQueue(&why)) return why;
    d.stage = "NOP OUT";
    if (hostNop() != kIOReturnSuccess) return d.stage;
    d.stage = "power query";
    if (hostQueryRead(3, 2, &d.power) != kIOReturnSuccess) return d.stage;
    uint32_t status;
    if ((d.power & 255) != 0x11) {
        d.stage = "device wake";
        const uint8_t active[6] = {0x1b, 0, 0, 0, 0x10, 0};
        if (hostScsi(0xd0, active, 6, false, 0, 500000, &status) != kIOReturnSuccess) return d.stage;
        IOSleep(50);
    }
    d.stage = "LUN ready";
    const uint8_t ready[6] = {};
    for (unsigned attempt = 0; attempt < 20 && !gHost.poisoned; ++attempt) {
        if (hostScsi(0, ready, 6, false, 0, 200000, &status) == kIOReturnSuccess) {
            gHost.ready = true;
            break;
        }
        IOSleep(10);
    }
    if (!gHost.ready) return d.stage;
    d.stage = "READ CAPACITY";
    const uint8_t capacity[10] = {0x25};
    if (hostScsi(0, capacity, 10, true, 8, 500000, &status) != kIOReturnSuccess) return d.stage;
    const uint8_t *data = ufsSlot(0).data;
    uint32_t last = loadBe32(data), bytes = loadBe32(data + 4);
    printf("NX769J UFS RO LUN0 last=%u bytes=%u power=%x\n", last, bytes, d.power);
    if (last != kNxLastLba || bytes != 4096) return "unexpected LUN 0 capacity";
    return nullptr;
}

static void reportDigest(const char *name, uint32_t lba)
{
    SHA256_CTX ctx;
    uint8_t digest[32];
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, gScratch, 4096);
    SHA256_Final(digest, &ctx);
    char hex[65];
    for (unsigned i = 0; i < 32; ++i) snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    printf("NX769J UFS RO %s lba=%u sha256=%s\n", name, lba, hex);
}

static const char *inspect()
{
    const char *why = startTransport();
    if (why) return why;
    if (!findRootLayout(&layout, &why)) return why;
    printf("NX769J UFS RO unixnu first=%u last=%u header=%08x entries=%08x\n",
           unsigned(layout.userdataFirst), unsigned(layout.userdataLast), layout.gptHeaderCrc, layout.gptEntriesCrc);
    reportDigest("manifest", kNxFirst);
    printf("NX769J UFS RO SHNGROOT status=%u windows=%u objects=%u bytes=%llu\n", layout.manifestStatus,
           layout.windows, layout.objects, (unsigned long long)layout.imageBytes);
    if (layout.manifestStatus) return "invalid root manifest";
#if NX769J_VERIFIED_ROOT
    return nullptr;
#else
    // Match the two sector samples saved over EDL. Never follow an unchecked
    // manifest offset or report disk contents over the diagnostic console.
    gRootDiagnostic.stage = "volume samples";
    const struct { const char *name; uint32_t lba; } samples[] = {
        {"OS", 115634373}, {"SystemOS", 116991705},
    };
    for (const auto &sample : samples) {
        const RootWindow *window = nullptr;
        for (unsigned i = 0; i < layout.windows; ++i)
            if (!strcmp(layout.window[i].name, sample.name)) window = &layout.window[i];
        uint64_t offset = uint64_t(sample.lba - kNxFirst) * 4096;
        if (!window || offset < window->offset || offset - window->offset + 4096 > window->size)
            return "sample outside volume";
        if (hostRead4k(0, sample.lba, 1, gScratch) != kIOReturnSuccess) return "volume sample read";
        reportDigest(sample.name, sample.lba);
    }
    return nullptr;
#endif
}
} // namespace

#if NX769J_VERIFIED_ROOT
#include "Nx769jRootMedia.h"
#endif

extern "C" void native_source_storage_start(void)
{
    uint32_t enabled = 0;
    static bool attempted;
    if (attempted || !PE_parse_boot_argn("nx769j-ufs-ro", &enabled, sizeof(enabled)) || enabled != 1) return;
    attempted = true;
    printf("NX769J UFS RO begin\n");
    const char *why = inspect();
    auto &d = gRootDiagnostic;
    if (why) {
        printf("UFS ROOT FAILURE: %s\nstage=%s result=%08x\n", why, d.stage, d.result);
        printf("NX769J UFS RO failure cmd=%u op=%x ocs=%x scsi=%x sense=%x protocol=%u db=%x is=%x\n",
               d.command, d.opcode, d.ocs, d.scsi, d.sense, d.protocol, d.dbSeen, d.isSeen);
        return;
    }
    printf("NX769J UFS RO complete commands=%u\n", d.command);
#if NX769J_VERIFIED_ROOT
    nxStartRootMedia();
#endif
}
