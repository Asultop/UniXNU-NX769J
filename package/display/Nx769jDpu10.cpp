// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Kizashi3/UniXNU-houji aa0e91cedb653b026528236248b071912d810ac6
// drivers/HoujiDisplayHid/HoujiDpu10Backend.cpp, adapted for SM8650 NX769J.
// The primary display work loop owns MMIO, start, present, poll and restore.
// The panel owner qualifies the inherited cadence before DPU10 takes over.

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#include "NativeDpuBackend.h"
#include "NativeAdrenoScanoutSync.h"
#include "Nx769jDpuTiming.h"
#include "dpu/z60u/NX721JScanout26.h"
#include "dpu/z60u/NX769JManual60.h"
#include "dpu/z60u/NX769JQseed.h"
#include "Nx769jCanvas.h"

#ifndef HOUJI_DPU10_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/libkern.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>
extern "C" volatile uint32_t *nx769j_manual_refresh_window(uint32_t *);
#endif



extern "C" const uint64_t *nx769j_display_dpu_leaves(uint32_t iova);
extern "C" const uint64_t *nx769j_display_dpu_checked_leaves(uint32_t iova, unsigned expectedPages);
extern "C" bool nx769j_display_dpu_route(void);

extern "C" IOReturn armcpu_spi_attach(uint32_t, bool, void (*)(void *), void *,
                                        uint32_t *, uint64_t *);
extern "C" IOReturn armcpu_spi_mask(uint32_t, bool);
extern "C" void sheng_dpu_vblank_arm(bool);

namespace {

// SM8650 MDSS + MDP register map (all offsets relative to MDSS physical base 0x0ae00000).
// MDP base is 0x0ae01000 (+0x1000 from MDSS).
constexpr uint64_t kMdssPhysBase         = 0x0ae00000ULL;
constexpr uint64_t kMdssMapBytes         = 0x00038000ULL;

// MDSS TOP (MDSS-relative)
constexpr uint32_t kMdssHwVersion        = 0x0000u;
constexpr uint32_t kMdssUbwcDecHwVer     = 0x0058u;
constexpr uint32_t kMdssUbwcStaticReg    = 0x0144u;
constexpr uint32_t kMdssUbwcCtrl2Reg     = 0x0150u;
constexpr uint32_t kMdssUbwcPredModeReg  = 0x0154u;

// CTL_0 (MDSS-relative = 0x1000 + 0x15000 = 0x16000)
constexpr uint32_t kCtlFlush             = 0x16018u;
constexpr uint32_t kMdpFrameCount        = 0x360a4u;
constexpr uint32_t kIntfConfig           = 0x36004u;
constexpr uint32_t kIntfFrameCount       = 0x360acu;
constexpr uint32_t kIntfAutoRef          = 0x362b4u;

// SSPP register offsets (pipe-relative; VIG0..3 at MDSS 0x5000 + i*0x2000)
constexpr uint32_t kSsppSrcSize          = 0x0000u;
constexpr uint32_t kSsppSrcImgSize       = 0x0004u;
constexpr uint32_t kSsppSrcXy            = 0x0008u;
constexpr uint32_t kSsppOutSize          = 0x000cu;
constexpr uint32_t kSsppOutXy            = 0x0010u;
constexpr uint32_t kSsppSrc0Addr         = 0x0014u;
constexpr uint32_t kSsppSrc2Addr         = 0x001cu;
constexpr uint32_t kSsppSrcYstride0      = 0x0024u;
constexpr uint32_t kSsppSrcYstride1      = 0x0028u;
constexpr uint32_t kSsppSrcFormat        = 0x0030u;
constexpr uint32_t kSsppSrcUnpackPat     = 0x0034u;
constexpr uint32_t kSsppSrcOpMode        = 0x0038u;
constexpr uint32_t kSsppUbwcStaticCtrl   = 0x0044u;
constexpr uint32_t kSsppFetchConfig      = 0x0048u;
constexpr uint32_t kSsppUbwcMetaStatus   = 0x012cu;
constexpr uint32_t kSsppUbwcErrorStatus  = 0x0138u;

// SM8650 UBWC 4.0 HBB=16 constants (verified against Linux mainline ubwc_config.c & dpu_hw_sspp.c)
constexpr uint32_t kUbwcHbb              = 16u;
constexpr uint32_t kDpuFetchCfgReset     = 0x00000087u;
constexpr uint32_t kMdpOpBwcEn           = 1u << 0;
constexpr uint32_t kMdpOpPeOverride      = 1u << 31;
constexpr uint32_t kUbwcFetchMode        = 2u << 30;
constexpr uint32_t kUbwcBgraUnpackWzyx   = 0x03010002u;
constexpr uint32_t kUbwcStaticCtrlRgb40  = 1u << 30;
constexpr uint32_t kSsppFetchCfgUbwc     = kDpuFetchCfgReset | ((kUbwcHbb - 13u) << 18);

constexpr unsigned kMaxPipes             = 2u;
constexpr unsigned kUbwcMaxEntries       = 64u;
constexpr unsigned kScanoutMaxSlots      = 4u;
constexpr uint32_t kBootPhys             = 0xe3940000u;
constexpr uint32_t kSlotWindow           = 0x10000000u;
constexpr uint32_t kSlotBytes            = 32u << 20;
constexpr unsigned kPanelWidth           = 1116u;
constexpr unsigned kPanelHeight          = 2480u;
static_assert(NxScanout26::Width == kPanelWidth && NxScanout26::Height == kPanelHeight &&
              NxScanout26::Slots == kScanoutMaxSlots);
constexpr native_dpu::Geometry kPanel{0, 0, kPanelWidth, kPanelHeight, 0, 0, kPanelWidth, kPanelHeight};
static_assert(NxQseed::Width == NxCanvas::W && NxQseed::Height == NxCanvas::H &&
              NxQseed::PanelWidth == kPanelWidth && NxQseed::PanelHeight == kPanelHeight);
constexpr native_dpu::Geometry kCanvas{0,0,NxCanvas::W,NxCanvas::H,0,0,NxCanvas::W,NxCanvas::H};

constexpr uint32_t kSsppSwPixExtC0Lr     = 0x0100u;
constexpr uint32_t kSsppSwPixExtC0Tb     = 0x0104u;
constexpr uint32_t kSsppSwPixExtC0Req    = 0x0108u;
constexpr uint32_t kSsppSwPixExtC1Lr     = 0x0110u;
constexpr uint32_t kSsppSwPixExtC1Tb     = 0x0114u;
constexpr uint32_t kSsppSwPixExtC1Req    = 0x0118u;
constexpr uint32_t kSsppSwPixExtC3Lr     = 0x0120u;
constexpr uint32_t kSsppSwPixExtC3Tb     = 0x0124u;
constexpr uint32_t kSsppSwPixExtC3Req    = 0x0128u;
constexpr uint32_t kPixelExt[] = {
    kSsppSwPixExtC0Lr, kSsppSwPixExtC0Tb, kSsppSwPixExtC0Req,
    kSsppSwPixExtC1Lr, kSsppSwPixExtC1Tb, kSsppSwPixExtC1Req,
    kSsppSwPixExtC3Lr, kSsppSwPixExtC3Tb, kSsppSwPixExtC3Req,
};

struct PipeBaseline {
    uint32_t ext[9]{};
    uint32_t off = 0;
    uint32_t delta = 0;
    uint32_t ystHi = 0;
    uint32_t srcSize = 0;
    uint32_t srcImgSize = 0;
    uint32_t srcXy = 0;
    uint32_t outSize = 0;
    uint32_t outXy = 0;
    uint32_t src0Addr = 0;
    uint32_t srcFormat = 0;
    uint32_t unpackPat = 0;
    uint32_t opMode = 0;
    uint32_t ubwcCtrl = 0;
    uint32_t fetchCfg = 0;
};

struct UbwcEntry {
    uint64_t physical = 0;
    IOMemoryDescriptor *compDesc = nullptr;
    uint32_t totalBytes = 0;
    uint32_t pixelOffset = 0;
    uint32_t pixelPitch = 0;
    uint32_t flagPitch = 0;
    uint32_t users = 0;
    uint64_t owner = 0;
    uint64_t generation = 0;
    uint64_t compPa = 0;
    bool pending = false;
};

struct Dpu10State {
    IOMemoryMap *mmioMap = nullptr;
    volatile uint32_t *mmio = nullptr;
    volatile uint32_t *dsi = nullptr;
    NxManual60::Owner manual{};
    NxQseed::Plan qseed{};
    bool started = false;
    bool pipeUbwcActive = false;
    // Only a post-start boot flip followed by dual-pipe confirmation can
    // produce this receipt. The initial inherited image is insufficient.
    bool bootReturned = false;
    // A CPU-only session never posts. Keep the inherited pair's independent
    // counter receipt out of the flip, FPS and page retirement statistics.
    uint32_t inheritedSource = 0, inheritedStart = UINT32_MAX, inheritedEnd = UINT32_MAX;
    bool ubwcReady = false;
    // Only the serialized display loop may complete decoder recovery.
    bool recovering = false;
    uint32_t faultSource = 0, faultFrame = UINT32_MAX, ackMask = 0;
    uint32_t ackFrame = UINT32_MAX;
    bool replacing = false;
    bool recurrenceLogged = false;
    bool checkExt = false;
    bool pending = false;
    uint32_t pipeCount = 0, flushMask = 0;
    uint32_t bootPhys = kBootPhys, bootStride = kPanelWidth * 4u;
    uint32_t width = kPanelWidth, height = kPanelHeight;
    PipeBaseline pipes[kMaxPipes]{};
    uint32_t ubwcDecVer = 0, bootUbwcStatic = 0, bootUbwcCtrl2 = 0, bootUbwcPred = 0;
    native_dpu::SurfaceKey deferredFence{};
    uint32_t flipFc = UINT32_MAX, flipSource = 0;
    uint64_t flipStartAbs = 0;
    Nx769jDpuTiming timing{};
    native_dpu::LayerDesc shown{}, staged{};
    uint32_t lastIntfFc = UINT32_MAX;
    uint64_t confirmAbs = 0;
    uint64_t presents = 0, fastFlips = 0, ubwcFlips = 0, latches = 0;
    uint32_t lastUbwcErr = 0, ubwcErrors = 0;
};

Dpu10State gDpu{};
bool logicalCanvas;
// Only the primary presenter mutates the retained queue. The Adreno writer
// sees the corresponding gLive/gStaged keys under KeyGuard.
NxScanout26::Queue gQueue{};
UbwcEntry gUbwcEntries[kUbwcMaxEntries]{};
uint64_t gScanoutSlotPa[kScanoutMaxSlots]{};
IOLock *gUbwcLock = nullptr;
IOSimpleLock *gScanoutLock = nullptr;
uint64_t gMappingSerial[kScanoutMaxSlots]{}, gSerial = 0;
native_dpu::SurfaceKey gReserved{}, gStaged{}, gLive{}, gPreview{};

// GPU submissions already own the producer mutex. Keep these bounded sections
// free of MMIO, sleeping locks, descriptor operations and Adreno calls.
struct KeyGuard {
    IOInterruptState state;
    KeyGuard() : state(IOSimpleLockLockDisableInterrupt(gScanoutLock)) {}
    ~KeyGuard() { IOSimpleLockUnlockEnableInterrupt(gScanoutLock, state); }
};

inline uint32_t rd32(uint32_t off) {
    return gDpu.mmio ? gDpu.mmio[off / 4u] : 0u;
}

inline void wr32(uint32_t off, uint32_t val) {
    if (gDpu.mmio) gDpu.mmio[off / 4u] = val;
}

inline void dsb() {
#ifdef HOUJI_DPU10_HOST_TEST
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#else
    __asm__ volatile("dsb sy" ::: "memory");
#endif
}

struct ScalePort {
    static uint32_t read(uint32_t off) { return rd32(off); }
    static void write(uint32_t off, uint32_t word) { wr32(off, word); dsb(); }
};

// SM8650 DPU10. All offsets are relative to MDSS, not the MDP sub-block.
// INTR2_EN is MDP + 0x008 on this SoC. INTID 115 is shared inside MDSS.
// Only an otherwise idle parent and a single exclusive GIC owner qualify.
constexpr uint32_t kMdssGicIntId = 32u + 83u;
constexpr uint32_t kMdssHwIntrStatus = 0x10u, kMdssIntrMdpBit = 1u;
constexpr uint32_t kMdpIntr2En = 0x1008u, kMdpIntrEn = 0x1010u;
constexpr uint32_t kMdpIntrStatus = 0x1014u, kMdpIntrClear = 0x1018u;
constexpr uint32_t kIntfIntrEn = 0x361c0u, kIntf1TearIntrEn = 0x36800u;
constexpr uint32_t kIntf1TearIntrStatus = 0x36804u, kIntf1TearIntrClear = 0x36808u;
constexpr uint32_t kMdpIntrPp0DoneBit = 1u << 8, kIntf1TearRdPtrBit = 1u << 2;

struct Vblank {
    IOSimpleLock *lock = nullptr;
    void (*callback)(void *) = nullptr;
    void *context = nullptr;
    uint64_t lastAbs = 0, edges = 0, transfers = 0;
    uint32_t inFlight = 0, empty = 0;
    bool attached = false, armed = false, fault = false;
    bool stopped = true, reported = false;
};
Vblank vb;

bool timingValid() {
    return !gDpu.manual.uncertain && rd32(kIntfAutoRef) == gDpu.manual.expected();
}

bool mdssAvailable() {
    return gDpu.mmio && rd32(kMdssHwVersion) == 0xa0000000u &&
           timingValid() &&
           !(rd32(kMdssHwIntrStatus) & ~kMdssIntrMdpBit) &&
           !rd32(kMdpIntrEn) && !rd32(kMdpIntr2En) &&
           !rd32(kIntfIntrEn) && !rd32(kIntf1TearIntrEn);
}

void vblankOffLocked() {
    if (!vb.armed) return;
    vb.armed = false;
    const uint32_t tear = rd32(kIntf1TearIntrEn), mdp = rd32(kMdpIntrEn);
    if (tear == UINT32_MAX || mdp == UINT32_MAX) {
        vb.fault = true;
        (void)armcpu_spi_mask(kMdssGicIntId, true);
        return;
    }
    wr32(kIntf1TearIntrEn, tear & ~kIntf1TearRdPtrBit);
    wr32(kMdpIntrEn, mdp & ~kMdpIntrPp0DoneBit);
    wr32(kIntf1TearIntrClear, kIntf1TearRdPtrBit);
    wr32(kMdpIntrClear, kMdpIntrPp0DoneBit);
    dsb();
    // The owner calls arm(false) before removing display power. Retain the
    // result so a later unregister/stop never needs to read a dark panel.
    vb.stopped = !(rd32(kIntf1TearIntrEn) & kIntf1TearRdPtrBit) &&
                 !(rd32(kMdpIntrEn) & kMdpIntrPp0DoneBit);
    if (!vb.stopped) {
        vb.fault = true;
        (void)armcpu_spi_mask(kMdssGicIntId, true);
    }
}

void houjiMdssVblankIrq(void *) {
    void (*callback)(void *) = nullptr;
    void *context = nullptr;
    const auto flags = IOSimpleLockLockDisableInterrupt(vb.lock);
    // A GIC delivery can trail the disabling write and outlive panel
    // power. The permanent ArmCpu handler must never touch MDSS then.
    if (!vb.armed) {
        if (!vb.fault && ++vb.empty >= 64u) {
            vb.fault = true;
            (void)armcpu_spi_mask(kMdssGicIntId, true);
        }
        IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
        return;
    }
    const uint32_t top = rd32(kMdssHwIntrStatus);
    if (top & ~kMdssIntrMdpBit) vb.fault = true;
    if (!vb.fault && vb.armed && (top & kMdssIntrMdpBit)) {
        const uint32_t tear = rd32(kIntf1TearIntrStatus), mdp = rd32(kMdpIntrStatus);
        if (tear == UINT32_MAX || mdp == UINT32_MAX) vb.fault = true;
        else {
            const bool edge = (tear & kIntf1TearRdPtrBit) != 0;
            const bool done = (mdp & kMdpIntrPp0DoneBit) != 0;
            if (edge) wr32(kIntf1TearIntrClear, kIntf1TearRdPtrBit);
            if (done) wr32(kMdpIntrClear, kMdpIntrPp0DoneBit);
            dsb();
            if (edge || done) vb.empty = 0;
            else if (++vb.empty >= 64u) vb.fault = true;
            if (done) ++vb.transfers;
            // A PP completion alone is not a new refresh, and cannot retire
            // a slot. The existing dual-VIG latch proof stays authoritative.
            if (edge && vb.callback) {
                __atomic_store_n(&vb.lastAbs, mach_absolute_time(), __ATOMIC_RELEASE);
                ++vb.edges;
                callback = vb.callback;
                context = vb.context;
                __atomic_add_fetch(&vb.inFlight, 1u, __ATOMIC_ACQ_REL);
            }
        }
    } else if (!vb.fault && ++vb.empty >= 64u) {
        vb.fault = true;
    }
    if (vb.fault) {
        // This exclusive route is no longer usable. Leave unrelated child
        // status bits alone and let the GOP watchdog take over.
        (void)armcpu_spi_mask(kMdssGicIntId, true);
        if (top != UINT32_MAX) vblankOffLocked();
        else vb.armed = false;
    }
    IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
    if (callback) {
        callback(context);
        __atomic_sub_fetch(&vb.inFlight, 1u, __ATOMIC_RELEASE);
    }
}

void attachVblank() {
    // Probe can sleep. Never attach from GOP's callback registration lock.
    if (vb.attached || vb.fault || !mdssAvailable()) return;
    if (!vb.lock) vb.lock = IOSimpleLockAlloc();
    if (!vb.lock) return;
    uint32_t delivery = 0;
    uint64_t target = ~0ull;
    const auto rc = armcpu_spi_attach(kMdssGicIntId, false, houjiMdssVblankIrq, nullptr,
                                      &delivery, &target);
    if (rc != kIOReturnSuccess) return;
    const auto flags = IOSimpleLockLockDisableInterrupt(vb.lock);
    vb.attached = true;
    if ((delivery & 7u) != 3u || target > 0x700u || (target & 255u) || target == 0x100 ||
        !mdssAvailable()) vb.fault = true;
    if (vb.fault) (void)armcpu_spi_mask(kMdssGicIntId, true);
    const bool live = !vb.fault;
    IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
    IOLog("HOUJI-DPU10 native MDSS intid=%u route=%llx active=%u\n",
          kMdssGicIntId, (unsigned long long)target, unsigned(live));
    (void)live;
}

// Sample counters once from the presenter, never log on the IRQ stack.
void reportFirstVblank() {
    if (!vb.lock || vb.reported) return;
    const auto flags = IOSimpleLockLockDisableInterrupt(vb.lock);
    const uint64_t edges = vb.edges, done = vb.transfers;
    vb.reported = edges != 0;
    IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
    if (edges) IOLog("HOUJI-DPU10 IRQ intid=%u rdptr=%llu pp0=%llu\n",
                     kMdssGicIntId, (unsigned long long)edges, (unsigned long long)done);
    (void)done;
}

void restorePipeLinear(unsigned idx) {
    const auto &p = gDpu.pipes[idx];
    const uint32_t base = p.off;
    // Linear scanout returns every changed extension word to its inherited value.
    for (unsigned c=0; c<9; ++c) wr32(base+kPixelExt[c], p.ext[c]);
    wr32(base + kSsppSrcImgSize,      p.srcImgSize);
    wr32(base + kSsppSrc2Addr,        0u);
    wr32(base + kSsppSrcYstride1,     0u);
    wr32(base + kSsppFetchConfig,     p.fetchCfg);
    wr32(base + kSsppUbwcStaticCtrl,  p.ubwcCtrl);
    wr32(base + kSsppSrcFormat,       p.srcFormat);
    wr32(base + kSsppSrcUnpackPat,    p.unpackPat);
    wr32(base + kSsppSrcOpMode,       p.opMode);
}

void programPipeUbwcFull(unsigned idx, uint32_t iova, const native_dpu::UbwcInfo &ubwc) {
    const auto &p = gDpu.pipes[idx];
    const uint32_t base = p.off;
    // Houji aa0e91ce programPipeUbwcFull. Both inherited NX bases are equal
    // and SRC_XY is already 0/558. Keep the scaler and mixer untouched.
    const uint32_t reqSize = p.srcSize;
    wr32(base + kSsppSrcImgSize,      (gDpu.height << 16) | gDpu.width);
    wr32(base + kSsppSrc0Addr,        iova + ubwc.pixelOffset);
    wr32(base + kSsppSrc2Addr,        iova);
    wr32(base + kSsppSrcYstride0,     ubwc.pixelPitch);
    wr32(base + kSsppSrcYstride1,     ubwc.flagPitch);
    wr32(base + kSsppFetchConfig,     kSsppFetchCfgUbwc);
    wr32(base + kSsppUbwcStaticCtrl,  kUbwcStaticCtrlRgb40);
    wr32(base + kSsppSrcFormat,       (p.srcFormat & ~(3u << 30)) | kUbwcFetchMode);
    wr32(base + kSsppSrcUnpackPat,    kUbwcBgraUnpackWzyx);
    wr32(base + kSsppSwPixExtC0Lr,    0u);
    wr32(base + kSsppSwPixExtC0Tb,    0u);
    wr32(base + kSsppSwPixExtC0Req,   reqSize);
    wr32(base + kSsppSwPixExtC1Lr,    0u);
    wr32(base + kSsppSwPixExtC1Tb,    0u);
    wr32(base + kSsppSwPixExtC1Req,   reqSize);
    wr32(base + kSsppSwPixExtC3Lr,    0u);
    wr32(base + kSsppSwPixExtC3Tb,    0u);
    wr32(base + kSsppSwPixExtC3Req,   reqSize);
    wr32(base + kSsppSrcOpMode,       (p.opMode & ~(kMdpOpBwcEn | kMdpOpPeOverride)) | kMdpOpBwcEn | kMdpOpPeOverride);
}

bool validUbwcGeometry(uint32_t totalBytes, uint32_t pixelOffset, uint32_t pixelPitch,
                       uint32_t flagPitch, uint64_t right, uint64_t bottom) {
    return totalBytes <= (64u << 20) && pixelOffset >= 4096u && pixelOffset < totalBytes &&
           !(pixelOffset & 4095u) && pixelPitch && pixelPitch <= 0xffffu && !(pixelPitch & 255u) &&
           flagPitch && flagPitch <= 0xffffu && !(flagPitch & 63u) && right && bottom &&
           right <= pixelPitch / 4u && bottom <= (totalBytes - pixelOffset) / pixelPitch &&
           (right + 15u) / 16u <= flagPitch && (bottom + 3u) / 4u <= pixelOffset / flagPitch;
}

bool panelUbwc(uint32_t total, uint32_t off, uint32_t pitch, uint32_t flag) {
    return total == 0xafa000u && off == 81920u && pitch == 4608u && flag == 128u &&
           validUbwcGeometry(total, off, pitch, flag, kPanelWidth, kPanelHeight);
}

uint32_t counterSource() {
    const auto automatic = rd32(kIntfAutoRef), config = rd32(kIntfConfig);
    if (automatic == UINT32_MAX || config == UINT32_MAX) return 0;
    // RAM32 counts completed command frames on INTF1. Never compare a
    // pre-handoff MDP frame with a post-CTL_START interface frame.
    if (gDpu.manual.active) return automatic == NxManual60::Manual ? kIntfFrameCount : 0;
    return ((automatic | config) & 0x80000000u) ? kMdpFrameCount : kIntfFrameCount;
}

uint32_t dpu10FrameCounter(void *) {
    if (!gDpu.started || !gDpu.mmio) return UINT32_MAX;
    const auto source = counterSource();
    if (!source) return UINT32_MAX;
    const auto frame = rd32(source);
    return counterSource() == source ? frame : UINT32_MAX;
}

unsigned slotOf(uint32_t iova) {
    const uint32_t off = iova - kSlotWindow;
    return (off % kSlotBytes) ? kScanoutMaxSlots : off / kSlotBytes;
}

bool validPa(uint64_t pa) {
    return pa && pa < (1ull << 36) && !(pa & 4095u);
}

bool validKey(const native_dpu::SurfaceKey &key) {
    const auto slot = slotOf(key.iova);
    if (slot >= kScanoutMaxSlots || !key.pages || key.pages >= kSlotBytes / 4096 ||
        !validPa(key.first) || !validPa(key.middle) || !validPa(key.last) ||
        !validPa(key.anchorPa) || !key.mappingSerial ||
        __atomic_load_n(&gScanoutSlotPa[slot], __ATOMIC_ACQUIRE) != key.anchorPa) return false;
    // The SMMU owner checks both exact length and domain in one observation.
    const auto *ptes = nx769j_display_dpu_checked_leaves(key.iova, key.pages);
    if (!ptes) return false;
    auto mapped = [ptes](unsigned i, uint64_t pa) {
        const auto entry = __atomic_load_n(ptes + i, __ATOMIC_ACQUIRE);
        return (entry & 3u) == 3u && (entry & 0x0000fffffffff000ull) == pa;
    };
    return mapped(0, key.first) && mapped(key.pages / 2, key.middle) &&
           mapped(key.pages - 1, key.last) &&
           !(__atomic_load_n(ptes + key.pages, __ATOMIC_ACQUIRE) & 1u);
}

// Legacy uses an LRU count in SurfaceKey. Producer proof caches must key on
// an immutable mapping identifier across evictions and display restarts.
native_dpu::SurfaceKey withSerial(native_dpu::SurfaceKey key) {
    const auto slot = slotOf(key.iova);
    key.mappingSerial = slot < kScanoutMaxSlots ?
        __atomic_load_n(&gMappingSerial[slot], __ATOMIC_ACQUIRE) : 0;
    return key;
}

NativeAdrenoScanoutSurface producerKey(const native_dpu::SurfaceKey &k) {
    return {k.first, k.middle, k.last, k.iova, k.pages, k.mappingSerial};
}

bool dpu10QuerySurfaceFences(void *, const native_dpu::SurfaceKey *keys, uint32_t count,
                             uint32_t *issued, uint32_t *retired, uint32_t *status) {
    if (!status || !issued || !retired) return false;
    *status = native_dpu::kFenceInvalidKey;
    if (!gDpu.started || !keys || count != 1 || !validKey(*keys)) return false;
    const auto key = producerKey(withSerial(*keys));
    return key.mapping && native_adreno_surface_fences(&key, 1, issued, retired, status);
}

bool dpu10ScanoutBusy(void *, uint64_t surfaceKey) {
    if (!surfaceKey || !gScanoutLock) return false;
    KeyGuard guard;
    auto uses = [surfaceKey](const native_dpu::SurfaceKey &key) {
        return key.first == surfaceKey || key.anchorPa == surfaceKey;
    };
    return uses(gStaged) || uses(gLive) || uses(gReserved) || uses(gPreview);
}

uint32_t dpu10ActiveScanoutKeys(void *, native_dpu::SurfaceKey *outKeys, uint32_t maxKeys) {
    if (!outKeys || !maxKeys || !gScanoutLock) return 0u;
    KeyGuard guard;
    uint32_t n = 0;
    if (gLive.first) outKeys[n++] = gLive;
    if (n < maxKeys && gStaged.first) outKeys[n++] = gStaged;
    if (n < maxKeys && gReserved.first) outKeys[n++] = gReserved;
    if (n < maxKeys && gPreview.first && gPreview.mappingSerial != gLive.mappingSerial &&
        gPreview.mappingSerial != gStaged.mappingSerial && gPreview.mappingSerial != gReserved.mappingSerial)
        outKeys[n++] = gPreview;
    return n;
}

void dpu10ReserveScanout(void *, const native_dpu::SurfaceKey *keys, uint32_t count) {
    if (!gScanoutLock || (count && (count != 1 || !keys || !validKey(*keys)))) return;
    const auto next = count ? withSerial(*keys) : native_dpu::SurfaceKey{};
    bool released;
    {
        KeyGuard guard;
        released = gReserved.first && gReserved.mappingSerial != next.mappingSerial;
        gReserved = next;
    }
    if (released) native_adreno_scanout_released();
}

native_dpu::LayerDesc bootLayer() {
    native_dpu::LayerDesc boot{};
    boot.active = true;
    boot.format = native_dpu::kFmtBgra8;
    boot.geom = kPanel;
    boot.iova = kBootPhys;
    boot.stride = kPanelWidth * 4u;
    return boot;
}

bool decoderStable() {
    return gDpu.ubwcDecVer == rd32(kMdssUbwcDecHwVer) &&
           gDpu.bootUbwcStatic == rd32(kMdssUbwcStaticReg) &&
           gDpu.bootUbwcCtrl2 == rd32(kMdssUbwcCtrl2Reg) &&
           gDpu.bootUbwcPred == rd32(kMdssUbwcPredModeReg);
}

bool pipeTopology(bool tile) {
    if (rd32(kMdssHwVersion) != 0xa0000000u || rd32(0x160f4u) != 2u ||
        rd32(0x160e8u) != 3u || rd32(0x160fcu) != 0x30000u ||
        (tile && !decoderStable())) return false;
    return true;
}

enum SampleFailure : unsigned { Mapping, Counter, Topology, GeometryMismatch,
                                Decoder, Transition, FailureCount };
static bool failedSample(SampleFailure reason, uint32_t a=0, uint32_t b=0, uint32_t c=0) {
    static uint32_t misses[FailureCount];
    const auto n=++misses[reason];
    if (n<=3 || !(n & (n-1)))
        IOLog("HOUJI-DPU10 sample reason=%u a=%x b=%x c=%x count=%u\n",unsigned(reason),a,b,c,n);
    (void)a; (void)b; (void)c;
    return false;
}

bool pipeError(uint32_t base) {
    const uint32_t status = rd32(base + kSsppUbwcErrorStatus);
    const uint32_t meta = rd32(base + kSsppUbwcMetaStatus);
    const uint32_t err = status | meta;
    if (!err) return false;
    if (err != gDpu.lastUbwcErr) ++gDpu.ubwcErrors;
    gDpu.lastUbwcErr = err;
    failedSample(Decoder, base, status, meta);
    if (__atomic_exchange_n(&gDpu.ubwcReady, false, __ATOMIC_ACQ_REL) &&
        gDpu.started && gDpu.pipeUbwcActive) {
        gDpu.faultSource = 0;
        gDpu.faultFrame = UINT32_MAX;
        gDpu.ackMask = 0;
        gDpu.ackFrame = UINT32_MAX;
        gDpu.replacing = false;
        gDpu.recurrenceLogged = false;
        __atomic_store_n(&gDpu.recovering, true, __ATOMIC_RELEASE);
    }
    return true;
}

bool matchesPipes(const native_dpu::LayerDesc &L, bool checkStatus=true) {
    const bool tile = L.ubwc.active;
    const bool scaled = gDpu.qseed.valid && L.iova != kBootPhys;
    ScalePort scale;
    if (gDpu.qseed.valid && (tile || !gDpu.qseed.matches(scale, scaled)))
        return failedSample(GeometryMismatch, L.iova);
    if (!pipeTopology(tile)) return failedSample(Topology, tile);
    for (unsigned i = 0; i < kMaxPipes; ++i) {
        const auto &p = gDpu.pipes[i];
        const auto read = [&p](unsigned off) { return rd32(p.off + off); };
        if (checkStatus && pipeError(p.off)) return false;
        if (gDpu.checkExt && !scaled) {
            for (unsigned c=0;c<9;++c)
                if (read(kPixelExt[c])!=(tile ? (c%3==2 ? p.srcSize : 0u) : p.ext[c]))
                    return failedSample(GeometryMismatch,p.off,kPixelExt[c],read(kPixelExt[c]));
        }
        if ((!scaled && (read(kSsppSrcSize) != p.srcSize || read(kSsppSrcXy) != p.srcXy)) ||
            read(kSsppSrcImgSize) != (tile ? (kPanelHeight<<16)|kPanelWidth : p.srcImgSize) || read(kSsppOutSize) != p.outSize ||
            read(kSsppOutXy) != p.outXy || read(kSsppSrc0Addr) != L.iova + (tile ? L.ubwc.pixelOffset : 0) ||
            read(kSsppSrc2Addr) != (tile ? L.iova : 0u) ||
            read(kSsppSrcYstride0) != L.stride || read(kSsppSrcYstride1) != (tile ? L.ubwc.flagPitch : 0u) ||
            read(kSsppSrcFormat) != (p.srcFormat | (tile ? kUbwcFetchMode : 0u)) ||
            read(kSsppSrcUnpackPat) != (tile ? kUbwcBgraUnpackWzyx : p.unpackPat) ||
            read(kSsppSrcOpMode) != (p.opMode | (tile ? kMdpOpBwcEn | kMdpOpPeOverride : 0u)) ||
            read(kSsppUbwcStaticCtrl) != (tile ? kUbwcStaticCtrlRgb40 : p.ubwcCtrl) ||
            read(kSsppFetchConfig) != (tile ? kSsppFetchCfgUbwc : p.fetchCfg)) return failedSample(GeometryMismatch, p.off, read(kSsppSrc0Addr), L.iova);
    }
    return true;
}

// SDE SSPP clear_ubwc_error writes BIT(31) to the affected RECT0 status.
// Only the presenter can do this, with the current scanout still pinned.
// Never use the status-excluded layout check for acceptance.
static bool decoderRecovered(const native_dpu::LayerDesc &L, uint32_t source, uint32_t frame) {
    const bool replacement = gDpu.replacing && gDpu.pending && &L == &gDpu.staged;
    const bool boot = replacement && L.iova == kBootPhys && !L.ubwc.active;
    if ((!L.ubwc.active && !replacement) || L.ubwc.active != gDpu.pipeUbwcActive || !gDpu.started ||
        frame == UINT32_MAX || gDpu.pipeCount != kMaxPipes ||
        !timingValid() || !matchesPipes(L,false)) return false;
    uint32_t status[kMaxPipes], meta[kMaxPipes];
    bool dirty = false;
    for (unsigned i=0; i<kMaxPipes; ++i) {
        const uint32_t base=gDpu.pipes[i].off;
        status[i]=rd32(base+kSsppUbwcErrorStatus);
        meta[i]=rd32(base+kSsppUbwcMetaStatus);
        if (status[i]==UINT32_MAX || meta[i]==UINT32_MAX) return false;
        dirty |= bool(status[i] | meta[i]);
    }
    if ((!boot && !validKey(L.surface)) || !matchesPipes(L,false)) return false;
    for (unsigned i=0; i<kMaxPipes; ++i) {
        const uint32_t base=gDpu.pipes[i].off;
        if (rd32(base+kSsppUbwcErrorStatus)!=status[i] ||
            rd32(base+kSsppUbwcMetaStatus)!=meta[i]) return false;
    }
    if (counterSource()!=source || rd32(kCtlFlush) || rd32(source)!=frame) return false;
    if (!dirty && gDpu.faultSource==source && gDpu.faultFrame!=UINT32_MAX)
        return int32_t(frame-gDpu.faultFrame)>0;
    gDpu.faultSource=source;
    gDpu.faultFrame=frame;
    for (unsigned i=0; i<kMaxPipes; ++i) {
        const uint32_t base=gDpu.pipes[i].off;
        if (!status[i] || (gDpu.ackMask & (1u<<i))) continue;
        if (counterSource()!=source || rd32(kCtlFlush) || rd32(source)!=frame ||
            rd32(base+kSsppUbwcErrorStatus)!=status[i] ||
            rd32(base+kSsppUbwcMetaStatus)!=meta[i]) return false;
        gDpu.ackMask |= 1u<<i;
        gDpu.ackFrame=frame;
        wr32(base+kSsppUbwcErrorStatus, 1u<<31);
        dsb();
        const uint32_t after = rd32(base+kSsppUbwcErrorStatus);
        IOLog("HOUJI-DPU10 ack pipe=%x status=%x meta=%x fc=%u after=%x iova=%x pending=%u\n",
              base,status[i],meta[i],frame,after,L.iova,unsigned(gDpu.pending));
        (void)after;
    }
    return false;
}

// The frame counter brackets both pipes. Admission can cross one boundary,
// but a confirmation always needs a clean sample after the posted baseline.
bool observe(const native_dpu::LayerDesc &L, uint32_t &frame, bool admission, uint32_t expectedSource = 0, bool presenter = false) {
    if (L.iova != kBootPhys && !validKey(L.surface)) return failedSample(Mapping,L.iova);
    const uint32_t source = counterSource();
    if (!source || (expectedSource && source != expectedSource) || rd32(kCtlFlush))
        return failedSample(Counter,source,expectedSource,rd32(kCtlFlush));
    frame = rd32(source);
    const bool recover = __atomic_load_n(&gDpu.recovering,__ATOMIC_ACQUIRE);
    if (recover && (!presenter || !decoderRecovered(L,source,frame))) return false;
    for (unsigned i = 0; i < 2; ++i) {
        if (frame == UINT32_MAX || !matchesPipes(L) || !matchesPipes(L) ||
            rd32(kCtlFlush) || counterSource() != source) return false;
        const uint32_t end = rd32(source);
        if (end == frame) {
            if (recover) {
                if ((L.iova!=kBootPhys && !validKey(L.surface)) || counterSource()!=source ||
                    rd32(kCtlFlush) || rd32(source)!=frame) return false;
                gDpu.lastUbwcErr = 0;
                gDpu.replacing = false;
                __atomic_store_n(&gDpu.recovering,false,__ATOMIC_RELEASE);
                __atomic_store_n(&gDpu.ubwcReady,true,__ATOMIC_RELEASE);
                IOLog("HOUJI-DPU10 recovered fc=%u mask=%x\n",frame,gDpu.ackMask);
            }
            return true;
        }
        if (!admission || end != frame + 1u || recover) return failedSample(Transition,source,frame,end);
        frame = end;
    }
    return false;
}

struct ManualPort {
    bool resume = false;
    static uint32_t ordered(uint32_t word) {
#ifndef HOUJI_DPU10_HOST_TEST
        __asm__ volatile("dmb oshld" ::: "memory");
#endif
        return word;
    }
    static uint32_t read(uint32_t off) { return ordered(rd32(off)); }
    static uint32_t dsi(uint32_t off) { return ordered(gDpu.dsi ? gDpu.dsi[off / 4] : UINT32_MAX); }
    static void write(uint32_t off, uint32_t value) {
        wr32(off, value);
#ifdef HOUJI_DPU10_HOST_TEST
        if (off == NxManual60::CtlClear) wr32(NxManual60::CtlStatus, rd32(NxManual60::CtlStatus) & ~value);
#endif
        dsb();
    }
    static void ack(uint32_t value) {
#ifdef HOUJI_DPU10_HOST_TEST
        gDpu.dsi[NxManual60::DsiIrq / 4] &= ~(value & NxManual60::Done);
#else
        gDpu.dsi[NxManual60::DsiIrq / 4] = value;
#endif
        dsb();
    }
    static uint64_t nowUs() {
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
        return ns / 1000;
    }
    static void delayMs(unsigned ms) {
#ifdef HOUJI_DPU10_HOST_TEST
        now += ms * 1000u;
#else
        IOSleep(ms);
#endif
    }
    bool lease() const {
        if (!gDpu.started || !gDpu.dsi || gDpu.shown.iova != kBootPhys ||
            gQueue.current >= 0 || gQueue.frozen || rd32(kCtlFlush) ||
            rd32(NxManual60::Start) || !nx769j_display_dpu_route()) return false;
        if (!resume) return !gDpu.pending && gQueue.pending < 0 &&
            matchesPipes(gDpu.shown) && matchesPipes(gDpu.shown);
        // The first command is complete but neither the queue nor the
        // producer gate has retired it yet. Recheck its original mapping.
        if (!gDpu.pending || gQueue.pending < 0 || gQueue.pending >= NxScanout26::Queue::Back ||
            gDpu.flipSource != kIntfFrameCount || !validKey(gDpu.staged.surface)) return false;
        const auto &b = gQueue.slots[gQueue.pending].buffer;
        const auto key = withSerial(gDpu.staged.surface);
        return key.mappingSerial == b.generation && key.anchorPa == b.identity &&
            matchesPipes(gDpu.staged) && matchesPipes(gDpu.staged);
    }
};

bool changeManual(bool enter, bool resume = false) {
    ManualPort port{resume};
    auto &m = gDpu.manual;
    const bool ok = m.change(port, enter, resume);
    IOLog("NX769J Z60U DPU manual enter=%u resume=%u ar=%x live=%x phase=%u ok=%u held=%u polls=%u busy=%x line=%x fc=%u dsi=%x\n",
          unsigned(enter), unsigned(resume), m.inherited, rd32(kIntfAutoRef), unsigned(m.phase), unsigned(ok),
          unsigned(m.uncertain), m.polls, m.busy, m.line, m.counter, port.dsi(NxManual60::DsiIrq));
    return ok;
}

bool parkCadence() {
    auto &m = gDpu.manual;
    if (m.uncertain) return false;
    if (m.live) {
        if (m.inherited == NxManual60::OneTe) {
            ManualPort port;
            if (!port.lease() || !m.qualified(port, m.inherited)) return false;
            m.live = false;
            return true;
        }
        if (!changeManual(true)) return false;
    }
    return !m.active || changeManual(false);
}

bool dpu10Start(void *, uint32_t width, uint32_t height, uint32_t hz) {
    if (gDpu.qseed.valid) {
        if (width != NxCanvas::W || height != NxCanvas::H || hz != 60 || !gDpu.manual.inherited)
            return false;
        width = kPanelWidth;
        height = kPanelHeight;
    }
    const auto &m = gDpu.manual;
    const bool manual = hz == 60 && NxManual60::known(m.inherited) && gDpu.dsi;
    if (!gDpu.mmio || !gScanoutLock || !gUbwcLock || gDpu.started ||
        width != kPanelWidth || height != kPanelHeight || m.active || m.live ||
        (!manual && (hz != 120u || m.inherited)) || !timingValid()) return false;
    if (manual) {
        ManualPort port;
        if (!nx769j_display_dpu_route() || !m.qualified(port, m.inherited)) {
            IOLog("NX769J Z60U DPU manual refused ar=%x top=%x te=%x irq=%x dsi=%x/%x/%x/%x\n",
                  rd32(kIntfAutoRef),rd32(NxManual60::CtlTop),rd32(NxManual60::Vsync),
                  rd32(NxManual60::TearIrq),port.dsi(0),port.dsi(4),port.dsi(NxManual60::DsiClock),
                  port.dsi(NxManual60::DsiIrq));
            return false;
        }
    }
    gDpu.pipeCount = 0;
    gDpu.flushMask = 0;
    for (uint32_t i = 0; i < kMaxPipes; ++i) {
        const uint32_t off = 0x5000u + i * 0x2000u;
        const uint32_t src0 = rd32(off + kSsppSrc0Addr);
        const uint32_t delta = src0 - gDpu.bootPhys;
        if (!delta) {
            auto &p = gDpu.pipes[gDpu.pipeCount];
            const uint32_t yst = rd32(off + kSsppSrcYstride0);
            p.off = off;
            p.delta = delta;
            p.ystHi = yst & 0xffff0000u;
            p.srcSize = rd32(off + kSsppSrcSize);
            p.srcImgSize = rd32(off + kSsppSrcImgSize);
            p.srcXy = rd32(off + kSsppSrcXy);
            p.outSize = rd32(off + kSsppOutSize);
            p.outXy = rd32(off + kSsppOutXy);
            p.src0Addr = src0;
            p.srcFormat = rd32(off + kSsppSrcFormat);
            p.unpackPat = rd32(off + kSsppSrcUnpackPat);
            p.opMode = rd32(off + kSsppSrcOpMode);
            p.ubwcCtrl = rd32(off + kSsppUbwcStaticCtrl);
            p.fetchCfg = rd32(off + kSsppFetchConfig);
            for (unsigned c=0; c<9; ++c) {
                p.ext[c] = rd32(off+kPixelExt[c]);
                if (p.ext[c] == UINT32_MAX || rd32(off+kPixelExt[c]) != p.ext[c]) return false;
            }
            if (yst != gDpu.bootStride || p.srcSize != ((height << 16) | (width / 2)) ||
                p.srcXy != i * (width / 2) || p.srcFormat != 0x237ffu ||
                p.unpackPat != 0x03020001u || (p.opMode & ~kMdpOpPeOverride) ||
                (p.ubwcCtrl && p.ubwcCtrl != 0xc0000101u && p.ubwcCtrl != kUbwcStaticCtrlRgb40) ||
                (p.fetchCfg != kDpuFetchCfgReset && p.fetchCfg != kSsppFetchCfgUbwc)) return false;
            gDpu.flushMask |= (1u << i);
            ++gDpu.pipeCount;
        }
    }
    gDpu.shown = bootLayer();
    const uint32_t initialSource = counterSource();
    uint32_t frame = 0;
    if (gDpu.pipeCount != kMaxPipes || gDpu.flushMask != 3 ||
        !observe(gDpu.shown, frame, true, initialSource)) return false;
    gDpu.inheritedSource = initialSource && counterSource() == initialSource ? initialSource : 0;
    gDpu.inheritedStart = frame;
    gDpu.inheritedEnd = UINT32_MAX;

    // Firmware owns the global decoder and panel. Sample its version and
    // configuration here and require them to remain invariant on tiled flips.
    gDpu.ubwcDecVer = rd32(kMdssUbwcDecHwVer);
    gDpu.bootUbwcStatic = rd32(kMdssUbwcStaticReg);
    gDpu.bootUbwcCtrl2 = rd32(kMdssUbwcCtrl2Reg);
    gDpu.bootUbwcPred = rd32(kMdssUbwcPredModeReg);
    const bool capable = !gDpu.qseed.valid &&
#if defined(D94AP_LINEAR_CONTROL)
        false &&
#endif
        (gDpu.ubwcDecVer >> 28) == 4u &&
        gDpu.bootUbwcStatic != UINT32_MAX && gDpu.bootUbwcCtrl2 != UINT32_MAX &&
        gDpu.bootUbwcPred != UINT32_MAX && decoderStable();
    gDpu.bootReturned = false;
    gDpu.confirmAbs = 0;
    gDpu.lastIntfFc = UINT32_MAX;
#if defined(D94AP_LINEAR_CONTROL)
    IOLog("NX769J-DPU10: linear control\n");
#endif
    gQueue = {};
    gDpu.timing = {};
    if (!gQueue.begin({gDpu.bootPhys, gDpu.bootStride},
                      uint64_t(gDpu.bootStride) * gDpu.height)) return false;
    gDpu.started = true;
    __atomic_store_n(&gDpu.ubwcReady, capable, __ATOMIC_RELEASE);
    IOLog("NX769J Z60U DPU queue=ready slots=%u panel=%ux%u stride=%u\n",
          kScanoutMaxSlots, gDpu.width, gDpu.height, gDpu.bootStride);
    IOLog("HOUJI-DPU10-INIT: NX769J fc=%u dec=%x reg=%x/%x/%x ubwc=%u pipes=%u mask=%x\n",
          frame, gDpu.ubwcDecVer, gDpu.bootUbwcStatic, gDpu.bootUbwcCtrl2,
          gDpu.bootUbwcPred, unsigned(capable), gDpu.pipeCount, gDpu.flushMask);
    return true;
}

void dpu10Stop(void *) {
    // The caller must first confirm restoration with houji_dpu10_restore_boot.
    if (!gDpu.started || gDpu.pending || gDpu.shown.iova != kBootPhys ||
        gQueue.current >= 0 || gQueue.pending >= 0 || gQueue.frozen) return;
    if (!parkCadence()) return;
    sheng_dpu_vblank_arm(false);
    dpu10ReserveScanout(nullptr, nullptr, 0);
    __atomic_store_n(&gDpu.ubwcReady, false, __ATOMIC_RELEASE);
    gDpu.started = false;
}

bool dpu10CanScanout(void *, const native_dpu::LayerDesc *layers, uint32_t layerCount) {
    if (!gDpu.started || !layers || layerCount != 1u) return false;
    const auto &L = layers[0];
    if (!L.active || !L.iova || L.video.enabled() || L.geom.scaled()) return false;
    if (L.format != native_dpu::kFmtBgra8) return false;
    if (L.iova == kBootPhys)
        return L.geom == kPanel && !L.ubwc.active && !L.surface.first && L.stride == gDpu.bootStride;
    if (L.iova != L.surface.iova || !validKey(L.surface)) return false;
    const uint64_t size = uint64_t(L.surface.pages) * 4096;
    if (gDpu.qseed.valid)
        return L.geom == kCanvas && !L.ubwc.active && L.surface.anchorPa == L.surface.first &&
               NxQseed::surface(L.stride, size);
    if (!(L.geom == kPanel)) return false;
    if (L.ubwc.active) {
        return (__atomic_load_n(&gDpu.ubwcReady, __ATOMIC_ACQUIRE) ||
                __atomic_load_n(&gDpu.recovering, __ATOMIC_ACQUIRE)) && decoderStable() &&
               L.stride == L.ubwc.pixelPitch && L.ubwc.totalBytes <= size &&
               panelUbwc(L.ubwc.totalBytes, L.ubwc.pixelOffset, L.ubwc.pixelPitch, L.ubwc.flagPitch);
    }
    return L.surface.anchorPa == L.surface.first && L.stride >= gDpu.width * 4u &&
           L.stride <= 0xffffu && !(L.stride & 3u) && uint64_t(L.stride) * gDpu.height <= size;
}

bool registryMatches(const native_dpu::LayerDesc &L);

// The primary work loop is the only presenter. Keep the final admission
// reason separate from an actual CTL_FLUSH or a confirmed latch.
enum Admission : unsigned { Pending, Geometry, Timing, Reservation, Contended,
                            Writer, InvalidFence, Companion, Pipes, NoProducer,
                            Retain, Route, Binding, ReasonCount };
static uint32_t refused[ReasonCount];
static bool decline(Admission reason, uint32_t value=0) {
    const unsigned n=++refused[reason];
    if(n<=2 || !(n & (n-1)))
        IOLog("HOUJI-DPU10 defer reason=%u value=%u count=%u\n",unsigned(reason),value,n);
    (void)value;
    return false;
}

// RECT0 on VIG1 reported 0x090001 through 0x320001 on R427 and
// 0xff0001 on R428. Bits 23:16 are opaque. Never interpret a small
// value as safer than a large one or treat a nonzero status as clean.
static bool observedVig1Fault(uint32_t status) {
    return (status & 0xff00ffffu) == 1u && (status & 0x00ff0000u);
}

// An already confirmed compressed image may fault again on each fetch.
// It cannot acquire a second receipt. Permit a full replacement only after
// two later edges on the same source, with a pinned old image and distinct,
// fence-checked new storage. No permit on pending, metadata or layout faults.
static bool replaceFailedImage(const native_dpu::LayerDesc &next) {
    const auto &old=gDpu.shown;
    const auto source=gDpu.faultSource;
    if (!__atomic_load_n(&gDpu.recovering,__ATOMIC_ACQUIRE) || gDpu.replacing ||
        !gDpu.started || !gDpu.pipeUbwcActive || !old.ubwc.active || gDpu.pending ||
        !gDpu.latches || gDpu.presents!=gDpu.latches || !gDpu.confirmAbs ||
        gDpu.pipeCount!=kMaxPipes || gDpu.flushMask!=3 || !source ||
        source!=counterSource() || gDpu.ackFrame==UINT32_MAX ||
        gDpu.ackMask!=2u || rd32(kCtlFlush) || next.iova==old.iova) return false;
    const uint32_t fc=rd32(source);
    if (fc==UINT32_MAX || int32_t(fc-gDpu.ackFrame)<2) return false;
    const uint32_t vig=gDpu.pipes[1].off;
    const uint32_t fault=rd32(vig+kSsppUbwcErrorStatus);
    if (!gDpu.recurrenceLogged) {
        gDpu.recurrenceLogged=true;
        IOLog("HOUJI-DPU10 recurrence fc=%u ack=%u status=%x meta=%x old=%x next=%x\n",
              fc,gDpu.ackFrame,fault,rd32(vig+kSsppUbwcMetaStatus),old.iova,next.iova);
    }
    if (vig!=0x7000u || !observedVig1Fault(fault)) return false;
    const bool boot=next.iova==kBootPhys;
    if (!boot && (old.surface.first==next.surface.first ||
                  old.surface.anchorPa==next.surface.anchorPa)) return false;
    const auto live=withSerial(old.surface), incoming=withSerial(next.surface);
    {
        KeyGuard guard;
        if (!live.mappingSerial || live.mappingSerial!=gLive.mappingSerial ||
            gLive.first!=live.first || gLive.iova!=old.iova ||
            (boot ? (gStaged.first || gReserved.first || gPreview.first) :
                    (!incoming.mappingSerial || incoming.mappingSerial!=gStaged.mappingSerial ||
                     incoming.mappingSerial==live.mappingSerial || incoming.first!=gStaged.first))) return false;
    }
    for (unsigned pass=0;pass<2;++pass) {
        if (!validKey(old.surface) || withSerial(old.surface).mappingSerial!=live.mappingSerial ||
            (!boot && (!validKey(next.surface) ||
                       withSerial(next.surface).mappingSerial!=incoming.mappingSerial)) ||
            !matchesPipes(old,false) || !timingValid() ||
            rd32(gDpu.pipes[0].off+kSsppUbwcErrorStatus) ||
            rd32(gDpu.pipes[0].off+kSsppUbwcMetaStatus) || rd32(vig+kSsppUbwcMetaStatus) ||
            rd32(vig+kSsppUbwcErrorStatus)!=fault || rd32(kCtlFlush) ||
            counterSource()!=source || rd32(source)!=fc) return false;
    }
    // The new generation must get its own post-flush, later clean edge.
    // A lingering status gets one acknowledgement on that generation only.
    gDpu.replacing=true;
    gDpu.ackMask=0;
    gDpu.ackFrame=UINT32_MAX;
    gDpu.faultFrame=fc;
    return true;
}

// NX721JScanout26 owns the transition from retained to pending to scanning.
// Its port wraps the existing DPU10 register transaction. There is no
// alternate writer, QSEED layout or fallback address in this adapter.
static NxScanout26::Target scanTarget(const native_dpu::LayerDesc &layer) {
    return {layer.iova + (layer.ubwc.active ? layer.ubwc.pixelOffset : 0u), layer.stride};
}

struct ScanoutPort {
    const native_dpu::LayerDesc &next;
    bool fastFlip;
    uint32_t frame = UINT32_MAX;
    Admission failure = Pipes;

    static uint64_t nowUs() {
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
        return ns / 1000;
    }
    static uint32_t postScan() { return gDpu.flipFc; }
    static bool bound(const native_dpu::LayerDesc &layer, const NxScanout26::Buffer &b) {
        const auto key = withSerial(layer.surface);
        const auto target = scanTarget(layer);
        return key.mappingSerial == b.generation && key.anchorPa == b.identity &&
               target.address == b.target.address && target.stride == b.target.stride &&
               uint64_t(key.pages) * 4096 == b.mappedBytes + (target.address - layer.iova);
    }
    bool binding(const NxScanout26::Buffer &b) {
        if (bound(next, b)) return true;
        failure = Binding;
        return false;
    }
    bool lease() {
        const bool boot = gDpu.shown.iova == kBootPhys;
        if (gDpu.started && gDpu.mmio && gDpu.pipeCount == kMaxPipes && gDpu.flushMask == 3 &&
            timingValid() && boot == (gQueue.current < 0) &&
            (boot || bound(gDpu.shown, gQueue.slots[gQueue.current].buffer))) return true;
        failure = Binding;
        return false;
    }
    static ZornDpuLatch26::Sample readPair(uint32_t scan, bool pending) {
        const auto a = gDpu.pipes[0].off, b = gDpu.pipes[1].off;
        return {scan, rd32(a + kSsppSrc0Addr), rd32(b + kSsppSrc0Addr),
                rd32(a + kSsppSrcYstride0), rd32(b + kSsppSrcYstride0), pending, false};
    }
    bool sample(ZornDpuLatch26::Sample &s) {
        if (!gDpu.pending) {
            if (!nx769j_display_dpu_route()) { failure = Route; return false; }
            if (next.iova != kBootPhys && !validKey(next.surface)) { failure = Binding; return false; }
            s = readPair(0, rd32(kCtlFlush) != 0);
            if (s.pending || !s.matches(gQueue.shown())) return false;
            if (!observe(gDpu.shown, frame, true, 0, true)) {
                if (!replaceFailedImage(next)) return false;
                frame = gDpu.faultFrame;
            }
            auto &m = gDpu.manual;
            if (m.inherited && !m.live) {
                ManualPort port;
                const bool entering = !m.active;
                if (entering && !changeManual(true)) return false;
                const unsigned rejected = !lease() ? 1 : !nx769j_display_dpu_route() ? 2 :
                    !m.arm(port) ? 3 : (next.iova != kBootPhys && !validKey(next.surface)) ? 4 :
                    !observe(gDpu.shown, frame, false, kIntfFrameCount, true) ? 5 :
                    frame != m.baseline ? 6 : !lease() ? 7 : 0;
                if (rejected) {
                    IOLog("NX769J Z60U arm reject=%u stage=%u reads=%u ctl=%x/%x irq=%x/%x status=%x fc=%u/%u under=%x busy=%x clk=%x\n",
                          rejected,m.armStage,m.armReads,m.ctlBefore,m.ctlAfter,m.irqBefore,m.irqAfter,
                          port.dsi(NxManual60::DsiStatus),m.baseline,port.read(NxManual60::Frames),
                          m.underruns,port.read(NxManual60::Busy),port.dsi(NxManual60::DsiClock));
                    if (entering) (void)changeManual(false);
                    return false;
                }
            }
            s.scan = frame;
            return true;
        }
        const uint32_t source = counterSource();
        if (!source || source != gDpu.flipSource || gDpu.flipFc == UINT32_MAX) {
            s.fault = true;
            return true;
        }
        frame = rd32(source);
        s = readPair(frame, rd32(kCtlFlush) != 0);
        if (frame == UINT32_MAX || counterSource() != source) return false;
        ManualPort port;
        if (gDpu.manual.active) {
            const auto result = gDpu.manual.check(port, frame);
            if (result == NxManual60::Completion::Fault) { s.fault = true; return true; }
            if (result == NxManual60::Completion::Wait) { s.pending = true; return true; }
        }
        if (s.pending) return true;
        if (frame == gDpu.flipFc) {
            // A cleared flush before the next edge cannot retire either slot.
            if (!pipeTopology(next.ubwc.active)) return false;
            for (const auto &p : gDpu.pipes) if (pipeError(p.off)) return false;
            return counterSource() == source && rd32(source) == frame;
        }
        // A Z60U pair match alone cannot promote the image. Keep NX's full
        // SMMU, decoder and counter-bracketed double VIG observation.
        if (!s.matches(scanTarget(next))) return true;
        if (!nx769j_display_dpu_route() ||
            (gDpu.shown.iova != kBootPhys && !validKey(gDpu.shown.surface)) ||
            !observe(next, frame, false, source, true) || counterSource() != source ||
            frame != s.scan || int32_t(frame - gDpu.flipFc) <= 0) return false;
        return true;
    }
    bool finishTransfer() {
        if (!gDpu.manual.active) return true;
        // The queue checked the INTF receipt within 50 ms. The two quiet
        // polls in changeManual belong to the subsequent mode transition.
        ManualPort port{true};
        const uint64_t begin = nowUs();
        if (!lease() || !port.lease() || !gDpu.manual.acknowledge(port) ||
            !changeManual(false, true) || !port.lease() || !lease()) return false;
        const uint64_t elapsed = nowUs() - begin;
        IOLog("NX769J OneTe transfer_us=%llu resume_us=%llu\n",
              (unsigned long long)(begin - gQueue.armedAt), (unsigned long long)elapsed);
        return elapsed < 50000;
    }
    void program(NxScanout26::Target);
};

bool dpu10Present(void *, const native_dpu::LayerDesc *layers, uint32_t layerCount,
                  bool fastFlip, uint64_t *outLatchHint) {
    gDpu.deferredFence = {};
    gDpu.bootReturned = false;
    gDpu.inheritedEnd = UINT32_MAX;
    if (gDpu.pending) return decline(Pending);
    if (!dpu10CanScanout(nullptr, layers, layerCount)) return decline(Geometry);
    if (!timingValid()) return decline(Timing);
    const auto &L = *layers;
    const auto key = withSerial(L.surface);
    const unsigned index = L.iova == kBootPhys ? unsigned(NxScanout26::Queue::Back) : slotOf(L.iova);
    uint32_t issued = 0, retired = 0, status = 0;
    if (L.iova != kBootPhys) {
        // Close the writer race between the first fence sample in GOP and
        // CTL_FLUSH. The producer gate becomes visible before the final check.
        bool conflict;
        {
            KeyGuard guard;
            conflict = gReserved.first && gReserved.mappingSerial != key.mappingSerial;
            if (!conflict) gStaged = key;
        }
        if (conflict) return decline(Reservation);
        const bool ready=dpu10QuerySurfaceFences(nullptr, &L.surface, 1, &issued, &retired, &status);
        const auto proof = status & 255u;
        const bool producer = issued && retired &&
            (proof == native_dpu::kFenceReadyGlobal || proof == native_dpu::kFenceReadySurface);
        if (!ready || !producer || int32_t(retired - issued) < 0) {
            { KeyGuard guard; gStaged = {}; }
            if (!dpu10ScanoutBusy(nullptr, key.first)) native_adreno_scanout_released();
            if (!ready && status == native_dpu::kFenceLockContended)
                gDpu.deferredFence = key;
            return decline(ready ? (producer ? Writer : NoProducer) :
                           status==native_dpu::kFenceLockContended ? Contended : InvalidFence,
                           ready && producer ? issued-retired : status);
        }
    }

    IOLockLock(gUbwcLock);
    const bool matching=!key.first || registryMatches(L);
    const auto target = scanTarget(L);
    const bool held = matching && (L.iova == kBootPhys || gQueue.retain(index,
        {key.anchorPa, key.mappingSerial, uint64_t(key.pages)*4096 - (target.address - L.iova),
         issued, target}));
    ScanoutPort port{L, fastFlip};
    if (!held || gQueue.submit(port, index, key.mappingSerial, retired) != NxScanout26::Outcome::Armed) {
        if (held) gQueue.discard(index);
        IOLockUnlock(gUbwcLock);
        if (key.first) {
            { KeyGuard guard; gStaged = {}; }
            if (!dpu10ScanoutBusy(nullptr, key.first)) native_adreno_scanout_released();
        }
        return decline(!matching ? Companion : !held ? Retain : port.failure, index);
    }
    { KeyGuard guard; gReserved = {}; }
    IOLockUnlock(gUbwcLock);
    ++gDpu.presents;
    if (gDpu.replacing)
        IOLog("HOUJI-DPU10 replace old=%x new=%x tiled=%u fc=%u\n",
              gDpu.shown.iova,L.iova,unsigned(L.ubwc.active),gDpu.flipFc);
    if (outLatchHint) *outLatchHint = gDpu.flipStartAbs;
    return true;
}

void ScanoutPort::program(NxScanout26::Target) {
    const auto &L = next;
    if (gDpu.qseed.valid && (L.iova == kBootPhys) != (gDpu.shown.iova == kBootPhys)) {
        ScalePort port;
        const bool scaled = L.iova != kBootPhys;
        if (!gDpu.qseed.matches(port, !scaled) || !gDpu.qseed.program(port, scaled)) {
            // Never flush a partially programmed pair. The queue has already
            // accepted the post. Keep both pins through fault recovery.
            gDpu.manual.uncertain = true;
            gDpu.flipSource = 0;
            gDpu.flipFc = UINT32_MAX;
            gDpu.flipStartAbs = mach_absolute_time();
            gDpu.staged = L;
            gDpu.pending = true;
            IOLog("NX769J Z60U QSEED fault held=1\n");
            return;
        }
        IOLog("NX769J Z60U QSEED scaled=%u stride=%u\n", unsigned(scaled), L.stride);
    }
    gDpu.checkExt = L.ubwc.active != gDpu.pipeUbwcActive || gDpu.replacing;
    if (L.ubwc.active) {
        if (fastFlip && gDpu.pipeUbwcActive && !gDpu.replacing) {
            for (unsigned p = 0; p < gDpu.pipeCount; ++p) {
                const uint32_t base = gDpu.pipes[p].off;
                wr32(base + kSsppSrc0Addr, L.iova + L.ubwc.pixelOffset);
                wr32(base + kSsppSrc2Addr, L.iova);
            }
            ++gDpu.fastFlips;
        } else {
            for (unsigned p = 0; p < gDpu.pipeCount; ++p) {
                programPipeUbwcFull(p, L.iova, L.ubwc);
            }
            gDpu.pipeUbwcActive = true;
        }
        ++gDpu.ubwcFlips;
    } else {
        if (gDpu.pipeUbwcActive) {
            for (unsigned p = 0; p < gDpu.pipeCount; ++p) {
                restorePipeLinear(p);
            }
            gDpu.pipeUbwcActive = false;
        } else if (fastFlip) {
            ++gDpu.fastFlips;
        }
        for (unsigned p = 0; p < gDpu.pipeCount; ++p) {
            const uint32_t base = gDpu.pipes[p].off;
            wr32(base + kSsppSrc0Addr, L.iova + gDpu.pipes[p].delta);
            wr32(base + kSsppSrcYstride0, gDpu.pipes[p].ystHi | (L.stride & 0xffffu));
        }
    }

    dsb();
    wr32(kCtlFlush, gDpu.flushMask);
    dsb();
    // In manual mode one CTL_START consumes the two VIG updates. Use the
    // pre-start INTF baseline since there is no autonomous second edge.
    if (gDpu.manual.active) ManualPort::write(NxManual60::Start, 1u);
    gDpu.flipSource = counterSource();
    gDpu.flipFc = gDpu.manual.active ? gDpu.manual.baseline :
        gDpu.flipSource ? rd32(gDpu.flipSource) : UINT32_MAX;
    gDpu.flipStartAbs = mach_absolute_time();
    gDpu.staged = L;
    gDpu.pending = true;
}

static void recordLatch(uint64_t posted) {
    auto &t = gDpu.timing;
    const auto micros = [](uint64_t ticks) {
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(ticks, &ns);
        return ns / 1000;
    };
    if (!t.confirmed(posted, gDpu.confirmAbs, gQueue.current >= 0, micros)) return;
    const auto &p = t.post;
    const auto &g = t.gap;
    IOLog("NX769J DPU time n=%u avg_us=%llu max_us=%llu over8=%u over16=%u over33=%u ge50=%u "
          "gap_n=%u gap_avg_us=%llu gap_max_us=%llu gap8=%u gap16=%u gap33=%u gap50=%u idle=%u\n",
          p.n, (unsigned long long)p.average(), (unsigned long long)p.peak,
          p.over8, p.over16, p.over33, p.atLeast50,
          g.n, (unsigned long long)g.average(), (unsigned long long)g.peak,
          g.over8, g.over16, g.over33, g.atLeast50, t.idle);
}

bool dpu10PollLatched(void *, uint64_t *outConfirmAbs) {
    if (!gDpu.started || !gDpu.mmio || !gDpu.pending) return false;
    if (gQueue.frozen) return false;
    ScanoutPort port{gDpu.staged, false};
    const auto outcome = gQueue.settle(port);
    if (outcome != NxScanout26::Outcome::Latched) {
        if (outcome == NxScanout26::Outcome::Frozen) {
            IOLog("NX769J Z60U DPU frozen=%u shown=%d pending=%d held=1\n",
                  unsigned(gQueue.reason), gQueue.current, gQueue.pending);
            if (gDpu.manual.inherited)
                IOLog("NX769J Z60U DPU held ar=%x start=%x flush=%x ctl=%x dsi=%x/%x fc=%u..%u underrun=%x\n",
                      rd32(kIntfAutoRef), rd32(NxManual60::Start), rd32(kCtlFlush), rd32(NxManual60::CtlStatus),
                      ManualPort::dsi(NxManual60::DsiIrq), ManualPort::dsi(NxManual60::DsiStatus),
                      gDpu.flipFc, rd32(gDpu.flipSource), rd32(NxManual60::Underrun));
        }
        return false;
    }
    const uint32_t frame = port.frame;

    bool released;
    {
        KeyGuard guard;
        released = gLive.first && gLive.mappingSerial != gStaged.mappingSerial &&
                   gLive.mappingSerial != gPreview.mappingSerial;
        gLive = gStaged;
        gStaged = {};
    }
    gDpu.checkExt=false;
    gDpu.shown = gDpu.staged;
    gDpu.staged = {};
    const uint64_t posted = gDpu.flipStartAbs;
    gDpu.flipStartAbs = 0;
    gDpu.flipSource = 0;
    gDpu.flipFc = UINT32_MAX;
    gDpu.pending = false;
    gDpu.lastIntfFc = frame;
    gDpu.confirmAbs = mach_absolute_time();
    ++gDpu.latches;
    if (!(gQueue.latched & (gQueue.latched - 1)))
        IOLog("NX769J Z60U DPU latched=%llu posts=%llu waits=%llu restored=%llu shown=%d\n",
              (unsigned long long)gQueue.latched, (unsigned long long)gQueue.submitted,
              (unsigned long long)gQueue.waited, (unsigned long long)gQueue.reverted, gQueue.current);
    reportFirstVblank();
    if (outConfirmAbs) *outConfirmAbs = gDpu.confirmAbs;
    if (released) native_adreno_scanout_released();
    recordLatch(posted);
    return true;
}

const NativeDpuBackendOps gHoujiDpu10Ops = {
    native_dpu::kBackendAbiVersionV2,
    sizeof(NativeDpuBackendOps),
    native_dpu::kCapUbwcDirect |
        native_dpu::kCapUbwcCompanion |
        native_dpu::kCapFastFlip |
        native_dpu::kCapSmmuLeafAudit,
    "sm8650-dpu10-houji-nx769j",
    &gDpu,
    dpu10Start,
    dpu10Stop,
    dpu10CanScanout,
    dpu10Present,
    nullptr,
    dpu10PollLatched,
    dpu10QuerySurfaceFences,
    dpu10ScanoutBusy,
    nullptr, // NativeLegacyDisplay already calls native_adreno_scanout_released.
    dpu10ActiveScanoutKeys,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    dpu10FrameCounter,
    dpu10ReserveScanout,
    native_dpu::kDefaultSlotMask1Layer,
    1u,
};

// All registry links, including a retained descriptor, are published together.
// An owned pending entry is invisible to lookup until its exact UBWR commits.
struct RegistryGuard {
    RegistryGuard() { IOLockLock(gUbwcLock); }
    ~RegistryGuard() { IOLockUnlock(gUbwcLock); }
};

bool registryMatches(const native_dpu::LayerDesc &L) {
    for (const auto &e : gUbwcEntries) {
        if (e.physical != L.surface.anchorPa) continue;
        return !e.pending && L.ubwc.active &&
               (e.compDesc ? e.compPa : e.physical) == L.surface.first &&
               e.totalBytes == L.ubwc.totalBytes && e.pixelOffset == L.ubwc.pixelOffset &&
               e.pixelPitch == L.ubwc.pixelPitch && e.flagPitch == L.ubwc.flagPitch;
    }
    return !L.ubwc.active;
}

bool ubwcStoreEntry(uint64_t physical, IOMemoryDescriptor *compDesc, uint32_t totalBytes,
                    uint32_t pixelOffset, uint32_t pixelPitch, uint32_t flagPitch,
                    uint64_t owner = 0, uint64_t generation = 0) {
    if (!validPa(physical) || !gUbwcLock || !__atomic_load_n(&gDpu.ubwcReady, __ATOMIC_ACQUIRE) ||
        !panelUbwc(totalBytes, pixelOffset, pixelPitch, flagPitch) ||
        (!!owner != !!generation) || (owner && !compDesc)) return false;
    uint64_t compPa = 0;
    if (compDesc) {
        IOByteCount bytes = 0;
        if (compDesc->getLength() < totalBytes) return false;
        compPa = compDesc->getPhysicalSegment(0, &bytes, kIOMemoryMapperNone);
        if (!validPa(compPa) || compPa == physical || bytes < 4096u)
            return false;
    }
    IOMemoryDescriptor *replacedComp = nullptr;
    {
        RegistryGuard lock;
        UbwcEntry *existing = nullptr, *empty = nullptr;
        for (auto &e : gUbwcEntries) {
            if (owner && owner == e.owner && generation == e.generation && e.compDesc != compDesc)
                return false;
            if (!e.physical) {
                if (!empty) empty = &e;
            } else if (e.physical == physical) {
                existing = &e;
            } else if ((compDesc && (compDesc == e.compDesc || compPa == e.compPa)) ||
                       (e.compDesc && e.compPa == physical)) {
                return false;
            }
        }
        if (!existing && !empty) return false;
        if (existing) {
            const auto &e = *existing;
            if (e.owner != owner || generation < e.generation || !!e.compDesc != !!compDesc) return false;
            if (!compDesc) {
                if (e.users == UINT32_MAX) return false;
                ++existing->users;
                return true;
            }
            if (e.generation == generation)
                return e.compDesc == compDesc && e.compPa == compPa;
            if (dpu10ScanoutBusy(nullptr, physical)) return false;
            replacedComp = e.compDesc;
        }
        if (compDesc) compDesc->retain();
        auto &e = existing ? *existing : *empty;
        e = {physical, compDesc, totalBytes, pixelOffset, pixelPitch, flagPitch, 1u,
             owner, generation, compPa, owner != 0};
    }
    if (replacedComp) replacedComp->release();
    return true;
}

bool changePair(uint64_t owner, uint64_t pa, void *desc, uint64_t gen, bool commit) {
    if (!gUbwcLock || (!pa && !desc)) return false;
    IOMemoryDescriptor *old = nullptr;
    {
        RegistryGuard lock;
        for (auto &e : gUbwcEntries) {
            if (!e.compDesc || (pa && pa != e.physical) || (desc && desc != e.compDesc) ||
                owner != e.owner || gen != e.generation) continue;
            if (commit) {
                if (!owner || !__atomic_load_n(&gDpu.ubwcReady, __ATOMIC_ACQUIRE)) return false;
                e.pending = false;
                return true;
            }
            old = e.compDesc;
            e = {};
            break;
        }
    }
    if (old) old->release();
    return old != nullptr;
}

} // namespace

extern "C" {



// The native presenter and this consumer run synchronously on the same
// primary display work loop. A failure never carries a latch timestamp.
bool houji_dpu10_fence_deferred(const NativeDpuBackendOps *ops, uint32_t iova, uint64_t first) {
    const auto key = gDpu.deferredFence;
    gDpu.deferredFence = {};
    return ops == &gHoujiDpu10Ops && gDpu.started && !gDpu.pending &&
           first && key.first == first && key.iova == iova && key.mappingSerial &&
           key.mappingSerial == withSerial(key).mappingSerial && validKey(key);
}

bool houji_dpu10_latched(uint32_t *frame, uint64_t *abs, uint32_t *iova, bool *ubwc) {
    if (!gDpu.started || gDpu.pending || !gDpu.confirmAbs) return false;
    if (frame) *frame = gDpu.lastIntfFc;
    if (abs) *abs = gDpu.confirmAbs;
    if (iova) *iova = gDpu.shown.iova;
    if (ubwc) *ubwc = gDpu.shown.ubwc.active;
    return true;
}

// A registered but disarmed callback may exist before standby. At actual
// shutdown both the registration and every in-flight callback must be gone.
static bool vblankIdle(bool detached) {
    const auto flags = vb.lock ? IOSimpleLockLockDisableInterrupt(vb.lock) : 0;
    const bool idle = vb.stopped && !vb.armed &&
                      (!detached || (!vb.callback && !vb.context)) &&
                      !__atomic_load_n(&vb.inFlight, __ATOMIC_ACQUIRE);
    if (vb.lock) IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
    return idle;
}

bool houji_dpu10_vblank_quiet(void) {
    return vblankIdle(false);
}

bool houji_dpu10_unposted(void) {
    return gDpu.started && !gDpu.presents && !gDpu.latches;
}

static bool bootIdle() {
    auto empty = [](const native_dpu::SurfaceKey &k) {
        return !k.first && !k.middle && !k.last && !k.iova && !k.pages &&
               !k.mappingSerial && !k.anchorPa;
    };
    const auto &s = gDpu.shown;
    if (!gScanoutLock || !gDpu.started || gDpu.pipeCount != kMaxPipes || gDpu.flushMask != 3u ||
        gDpu.pending || gDpu.pipeUbwcActive || gDpu.presents != gDpu.latches ||
        gQueue.current >= 0 || gQueue.pending >= 0 || gQueue.frozen ||
        gDpu.flipSource || gDpu.flipStartAbs || gDpu.flipFc != UINT32_MAX ||
        gDpu.staged.active || gDpu.staged.iova || !empty(gDpu.staged.surface) ||
        !empty(gDpu.deferredFence) || !s.active || s.iova != kBootPhys ||
        s.stride != kPanelWidth * 4u || s.format != native_dpu::kFmtBgra8 ||
        !(s.geom == kPanel) || s.ubwc.active || s.video.enabled() || !empty(s.surface)) return false;
    KeyGuard guard;
    return empty(gLive) && empty(gStaged) && empty(gReserved) && empty(gPreview);
}

// Caller owns the display work loop. A rejected attempt invalidates any
// previous sample. This path never clears a reservation or flushes a pipe.
bool houji_dpu10_sample_inherited(bool allowed) {
    gDpu.inheritedEnd = UINT32_MAX;
    if (!allowed || !houji_dpu10_unposted() || !gDpu.mmio || !gDpu.inheritedSource ||
        gDpu.inheritedStart == UINT32_MAX || gDpu.bootReturned || gDpu.confirmAbs ||
        gDpu.lastIntfFc != UINT32_MAX || !vblankIdle(false) || !bootIdle()) return false;
    uint32_t frame = UINT32_MAX;
    if (gDpu.manual.active || !timingValid() || counterSource() != gDpu.inheritedSource ||
        !observe(gDpu.shown, frame, true, gDpu.inheritedSource) || counterSource() != gDpu.inheritedSource ||
        !timingValid() || !bootIdle() || !vblankIdle(false)) return false;
    // Keep restore_boot's readback contract. Only a later frame can prove park.
    if (int32_t(frame - gDpu.inheritedStart) > 0) gDpu.inheritedEnd = frame;
    return true;
}

// A timed-out request has no client receipt. Only the explicit park path
// may start a fresh read-only observation window. Prove both retained keys,
// the unchanged route and the full staged layout before taking a baseline.
// A later, independent frame edge is still mandatory. Never recover a
// changed generation, counter jump, foreign flush or mismatched pair here.
static void recheckExpiredForPark() {
    // No second automatic edge exists in Manual. Never rebase or issue a
    // second CTL_START for a command whose completion is still unknown.
    if (gDpu.manual.active || (gDpu.manual.inherited && gDpu.flipSource == kIntfFrameCount)) return;
    if (!gQueue.frozen || gQueue.reason != NxScanout26::Fault::Timeout ||
        gQueue.pending < 0 || !gDpu.pending || !gDpu.flipSource || gDpu.flipFc == UINT32_MAX) return;
    ScanoutPort port{gDpu.staged, false};
    uint32_t frame = UINT32_MAX;
    if (!port.lease() || !nx769j_display_dpu_route() ||
        (gDpu.shown.iova != kBootPhys && !validKey(gDpu.shown.surface)) ||
        (gQueue.pending != NxScanout26::Queue::Back && !port.binding(gQueue.slots[gQueue.pending].buffer)) ||
        !observe(gDpu.staged, frame, false, gDpu.flipSource, true) ||
        int32_t(frame - gDpu.flipFc) <= 0 || counterSource() != gDpu.flipSource) return;
    gDpu.flipFc = gQueue.initialScan = gQueue.priorScan = frame;
    gQueue.observedClear = true;
    gQueue.armedAt = port.nowUs();
    gQueue.reason = NxScanout26::Fault::None;
    gQueue.frozen = false;
    gDpu.timing.parkOnly = true;
    IOLog("NX769J Z60U DPU park=recheck shown=%d pending=%d\n", gQueue.current, gQueue.pending);
}

// Called on the work loop with display power held. A failed call retains
// ownership of every scanout page and can be retried on the next latch tick.
bool houji_dpu10_restore_boot(void) {
    if (!gDpu.started || gDpu.manual.uncertain) return false;
    if (gDpu.manual.active && houji_dpu10_unposted() && !changeManual(false)) return false;
    if (houji_dpu10_unposted()) return houji_dpu10_sample_inherited(true);
    dpu10ReserveScanout(nullptr, nullptr, 0);
    if (gQueue.frozen) {
        recheckExpiredForPark();
        return false;
    }
    if (gDpu.pending && !dpu10PollLatched(nullptr, nullptr)) return false;
    if (gDpu.shown.iova == kBootPhys) {
        if (!parkCadence()) return false;
        uint32_t frame = 0;
        const bool confirmed = observe(gDpu.shown, frame, true);
        gDpu.bootReturned = confirmed && gDpu.confirmAbs && gDpu.lastIntfFc != UINT32_MAX;
        return confirmed;
    }
    const auto boot = bootLayer();
    (void)dpu10Present(nullptr, &boot, 1, false, nullptr);
    return false;
}

// Read only from the primary display work loop after removeVblank. A
// parked display may still have prepared slots and SMMU leaf mappings.
// Ownership, the post/confirm balance and the saved boot proof decide.
// Do not query hardware, change power, release a mapping or wake a writer.
bool houji_dpu10_boot_parked(void) {
    if (gDpu.manual.active || gDpu.manual.live || gDpu.manual.uncertain ||
        !bootIdle() || !vblankIdle(true)) return false;
    if (houji_dpu10_unposted()) {
        return !gDpu.bootReturned && !gDpu.confirmAbs && gDpu.lastIntfFc == UINT32_MAX &&
               gDpu.inheritedSource && gDpu.inheritedStart != UINT32_MAX &&
               gDpu.inheritedEnd != UINT32_MAX && int32_t(gDpu.inheritedEnd - gDpu.inheritedStart) > 0;
    }
    return gDpu.latches && gDpu.bootReturned && gDpu.confirmAbs && gDpu.lastIntfFc != UINT32_MAX;
}

unsigned native_adreno_scanout_keys(NativeAdrenoScanoutSurface *out, unsigned capacity) {
    if (!out || !capacity) return 0;
    native_dpu::SurfaceKey keys[4]{};
    const auto n = dpu10ActiveScanoutKeys(nullptr, keys, capacity > 4u ? 4u : capacity);
    for (unsigned i = 0; i < n; ++i) out[i] = producerKey(keys[i]);
    return n;
}

const uint64_t *native_adreno_scanout_leaves(uint32_t iova) {
    return slotOf(iova) < kScanoutMaxSlots ? nx769j_display_dpu_leaves(iova) : nullptr;
}

bool native_dpu_ubwc_ready(void) {
    return __atomic_load_n(&gDpu.ubwcReady, __ATOMIC_ACQUIRE);
}

bool native_adreno_dpu_ubwc_ready(void) {
    return native_dpu_ubwc_ready();
}

void native_dpu_set_scanout_slot(unsigned slot, uint64_t physical) {
    if (slot >= kScanoutMaxSlots) return;
    if (physical && !++gSerial) ++gSerial;
    __atomic_store_n(&gMappingSerial[slot], physical ? gSerial : 0, __ATOMIC_RELEASE);
    __atomic_store_n(&gScanoutSlotPa[slot], physical, __ATOMIC_RELEASE);
}

bool native_adreno_is_dpu_scanout_surface(uint64_t first_pa) {
    if (!first_pa) return false;
    for (unsigned i = 0; i < kScanoutMaxSlots; ++i) {
        if (__atomic_load_n(&gScanoutSlotPa[i], __ATOMIC_ACQUIRE) == first_pa) return true;
    }
    return false;
}

bool native_adreno_note_ubwc_surface(uint64_t first_pa, uint32_t bytes,
                                     uint32_t m0, uint32_t m1, uint32_t m2) {
    return ubwcStoreEntry(first_pa, nullptr, bytes, m0, m1, m2);
}

bool native_adreno_note_ubwc_companion(uint64_t anchor_pa, void *companion_desc,
                                       uint32_t bytes, uint32_t m0, uint32_t m1, uint32_t m2) {
    return companion_desc && ubwcStoreEntry(anchor_pa, static_cast<IOMemoryDescriptor *>(companion_desc),
                                            bytes, m0, m1, m2);
}

void native_adreno_clear_ubwc_surface(uint64_t first_pa) {
    if (!first_pa || !gUbwcLock) return;
    IOLockLock(gUbwcLock);
    for (auto &e : gUbwcEntries) {
        if (e.physical == first_pa && !e.compDesc && e.users) {
            if (!--e.users) e = {};
            break;
        }
    }
    IOLockUnlock(gUbwcLock);
}

uint32_t houji_dpu_ubwc_scanout_mode(void) {
    return native_dpu_ubwc_ready() ? 2u : 0u;
}

bool native_adreno_ubwc_companion_state_ready(void) {
    return true; // Adreno740 protocol capability. Hardware readiness is separate.
}

bool native_adreno_note_ubwc_companion_pending_owned(uint64_t owner, uint64_t anchor_pa,
        void *desc, uint32_t bytes, uint32_t off, uint32_t pitch, uint32_t flag, uint64_t gen) {
    return owner && gen && ubwcStoreEntry(anchor_pa, static_cast<IOMemoryDescriptor *>(desc),
                                          bytes, off, pitch, flag, owner, gen);
}

bool native_adreno_commit_ubwc_companion_owned(uint64_t owner, uint64_t pa, void *desc, uint64_t gen) {
    return owner && pa && desc && gen && changePair(owner, pa, desc, gen, true);
}

bool native_adreno_invalidate_ubwc_companion_owned(uint64_t owner, uint64_t pa, void *desc, uint64_t gen) {
    return owner && pa && desc && gen && changePair(owner, pa, desc, gen, false);
}

bool native_adreno_ubwc_companion_ready(uint64_t pa, uint64_t comp_pa, uint32_t bytes,
                                         uint32_t off, uint32_t pitch, uint32_t flag) {
    if (!pa || !comp_pa || !gUbwcLock || !native_dpu_ubwc_ready()) return false;
    RegistryGuard lock;
    for (const auto &e : gUbwcEntries) {
        if (e.physical != pa) continue;
        return e.compDesc && !e.pending && e.compPa == comp_pa && bytes == e.totalBytes &&
               off == e.pixelOffset && pitch == e.pixelPitch && flag == e.flagPitch;
    }
    return false;
}

void native_adreno_clear_ubwc_by_companion(void *companion_desc) {
    if (companion_desc) (void)changePair(0, 0, companion_desc, 0, false);
}

void native_adreno_clear_ubwc_by_anchor(uint64_t anchor_pa) {
    if (anchor_pa) (void)changePair(0, anchor_pa, nullptr, 0, false);
}

bool native_dpu_query_ubwc_surface(uint64_t anchor_pa, uint32_t *total,
                                   uint32_t *off, uint32_t *pitch, uint32_t *flag) {
    if (!anchor_pa || !gUbwcLock) return false;
    RegistryGuard lock;
    for (const auto &e : gUbwcEntries) {
        if (e.physical != anchor_pa) continue;
        // Null outputs are GOP's hard-reject check for a failed retain. A
        // pending registration cannot be reinterpreted as a linear surface.
        if (e.pending) return !total && !off && !pitch && !flag;
        if (total) *total = e.totalBytes;
        if (off) *off = e.pixelOffset;
        if (pitch) *pitch = e.pixelPitch;
        if (flag) *flag = e.flagPitch;
        return true;
    }
    return false;
}

bool native_dpu_retain_ubwc_companion(uint64_t anchor_pa, IOMemoryDescriptor **out_comp,
                                      uint32_t *out_total_bytes, uint32_t *out_pixel_offset,
                                      uint32_t *out_pixel_pitch, uint32_t *out_flag_pitch) {
    if (out_comp) *out_comp = nullptr;
    if (!anchor_pa || !gUbwcLock || !out_comp || !native_dpu_ubwc_ready()) return false;
    bool found = false;
    IOMemoryDescriptor *comp = nullptr;
    uint32_t total = 0, off = 0, pitch = 0, flag = 0;
    IOLockLock(gUbwcLock);
    for (const auto &e : gUbwcEntries) {
        if (e.physical == anchor_pa && !e.pending) {
            comp = e.compDesc;
            total = e.totalBytes;
            off = e.pixelOffset;
            pitch = e.pixelPitch;
            flag = e.flagPitch;
            if (comp) comp->retain();
            found = true;
            break;
        }
    }
    IOLockUnlock(gUbwcLock);
    if (!found) return false;
    if (comp) {
        if (comp->prepare() != kIOReturnSuccess) {
            comp->release();
            return false;
        }
    }
    if (out_comp) *out_comp = comp;
    if (out_total_bytes) *out_total_bytes = total;
    if (out_pixel_offset) *out_pixel_offset = off;
    if (out_pixel_pitch) *out_pixel_pitch = pitch;
    if (out_flag_pitch) *out_flag_pitch = flag;
    return true;
}

bool native_dpu_ubwc_companion_matches(uint64_t anchor_pa, const IOMemoryDescriptor *comp_desc, bool cur_active) {
    if (!anchor_pa || !gUbwcLock) return !cur_active;
    bool found = false;
    const IOMemoryDescriptor *cur = nullptr;
    IOLockLock(gUbwcLock);
    for (const auto &e : gUbwcEntries) {
        if (e.physical == anchor_pa) {
            found = true;
            cur = e.compDesc;
            if (e.pending) { IOLockUnlock(gUbwcLock); return false; }
            break;
        }
    }
    IOLockUnlock(gUbwcLock);
    return (found == cur_active) && (!found || cur == comp_desc);
}

int sheng_dpu_vblank_register(void (*cb)(void *), void *ctx) {
    if (!vb.lock || !vb.attached) return -1;
    const auto flags = IOSimpleLockLockDisableInterrupt(vb.lock);
    if (cb && (vb.fault || vb.callback)) {
        IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
        return -1;
    }
    if (!cb) vblankOffLocked();
    vb.callback = cb;
    vb.context = cb ? ctx : nullptr;
    __atomic_store_n(&vb.lastAbs, 0ull, __ATOMIC_RELEASE);
    IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
    // The upstream callback only signals its event source. It never takes
    // the registration lock. Let it finish before the old context goes away.
    if (!cb) while (__atomic_load_n(&vb.inFlight, __ATOMIC_ACQUIRE))
        __atomic_signal_fence(__ATOMIC_SEQ_CST);
    return 0;
}

void sheng_dpu_vblank_arm(bool enable) {
    if (!vb.lock || !vb.attached) return;
    const auto flags = IOSimpleLockLockDisableInterrupt(vb.lock);
    if (!enable) vblankOffLocked();
    else if (!vb.fault && vb.callback && !vb.armed && gDpu.started && mdssAvailable()) {
        // Clear only stale PP0 and INTF1 RD_PTR, never the whole MDSS bank.
        wr32(kIntf1TearIntrClear, kIntf1TearRdPtrBit);
        wr32(kMdpIntrClear, kMdpIntrPp0DoneBit);
        dsb();
        vb.empty = 0;
        vb.stopped = false;
        vb.armed = true;
        wr32(kMdpIntrEn, kMdpIntrPp0DoneBit);
        wr32(kIntf1TearIntrEn, kIntf1TearRdPtrBit);
        dsb();
        if (rd32(kMdpIntrEn) != kMdpIntrPp0DoneBit ||
            rd32(kIntf1TearIntrEn) != kIntf1TearRdPtrBit) {
            vblankOffLocked();
            vb.fault = true;
            (void)armcpu_spi_mask(kMdssGicIntId, true);
        }
    }
    IOSimpleLockUnlockEnableInterrupt(vb.lock, flags);
}

uint64_t sheng_dpu_vblank_last_abs(void) {
    return __atomic_load_n(&vb.lastAbs, __ATOMIC_ACQUIRE);
}

bool nx769j_logical_canvas(void) {
    return __atomic_load_n(&logicalCanvas, __ATOMIC_ACQUIRE);
}

void nx769j_dpu10_backend_probe(void) {
    if (!gUbwcLock) gUbwcLock = IOLockAlloc();
    if (!gScanoutLock) gScanoutLock = IOSimpleLockAlloc();
    if (!gUbwcLock || !gScanoutLock || !&native_dpu_register_backend) return;
    if (!gDpu.mmio) {
        if (IODeviceMemory *mem = IODeviceMemory::withRange(kMdssPhysBase, kMdssMapBytes)) {
            gDpu.mmioMap = mem->map(kIOMapAnywhere | kIOMapInhibitCache);
            mem->release();
        }
        if (gDpu.mmioMap) {
            gDpu.mmio = reinterpret_cast<volatile uint32_t *>(gDpu.mmioMap->getVirtualAddress());
        }
    }
    if (!gDpu.mmio) return;
#ifndef HOUJI_DPU10_HOST_TEST
    if (!gDpu.started) gDpu.dsi = nx769j_manual_refresh_window(&gDpu.manual.inherited);
#endif
    // The primary display has matched both VIGs before selecting this backend.
    const int rc = native_dpu_register_backend(&gHoujiDpu10Ops);
    if (!rc && !gDpu.started && gDpu.dsi && gDpu.manual.inherited) {
        unsigned request = 0;
#ifndef HOUJI_DPU10_HOST_TEST
        PE_parse_boot_argn("nx-qseed", &request, sizeof(request));
#endif
        ManualPort port;
        // The inherited autorefresh can be midway through a command.
        // Sample only while idle. Do not change any registers during probe.
        if (request == 1) for (unsigned attempt = 0; attempt < 20; ++attempt) {
            if (!nx769j_display_dpu_route() || rd32(kIntfAutoRef) != gDpu.manual.inherited) break;
            if (gDpu.manual.qualified(port, gDpu.manual.inherited)) {
                NxQseed::Plan plan{};
                if (!plan.capture(port)) break;
                if (gDpu.manual.qualified(port, gDpu.manual.inherited) && nx769j_display_dpu_route()) {
                    gDpu.qseed = plan;
                    __atomic_store_n(&logicalCanvas, true, __ATOMIC_RELEASE);
                    break;
                }
            }
            port.delayMs(1);
        }
        IOLog("NX769J Z60U QSEED requested=%u ready=%u version=%x/%x op=%x/%x\n",
              request, unsigned(nx769j_logical_canvas()), rd32(0x5a00), rd32(0x7a00), rd32(0x5038), rd32(0x7038));
    }
    unsigned hw = 1;
#ifndef HOUJI_DPU10_HOST_TEST
    PE_parse_boot_argn("gop-hw-vblank", &hw, sizeof(hw));
#endif
    if (!rc && hw) attachVblank();
    IOLog("NX769J-DPU10: registered NativeDpuBackendOps v2 rc=%d\n", rc);
}

} // extern "C"
