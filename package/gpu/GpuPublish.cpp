// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Adreno 750 user-space surface (nx769j-gpu=11), after GpuCommand.cpp left the CP running on ring 0:
//
//   1. UniXNU NativeAdrenoPublish: a NativeAdrenoGpuPublished service whose connections (AGXDeviceUserClient) each get a
//      NativeAdrenoUserClient core with its own GPU address space on the one ring; it carries NativeAdrenoABI.h version 2,
//      the ABI used by the NativeMetal V2 IOKit transport.
//   2. The accelerator iOS 16's Metal discovery looks for: IOServiceMatching("IOAcceleratorES"), then MetalPluginName ->
//      /System/Library/Extensions/<name>.bundle and MetalPluginClassName. Apple's IOGPUFamily (which owns IOAcceleratorES)
//      is not in this kernelcache, so the class is defined here, empty, as ios-fuxi and data-a-live do on iOS 16. The
//      subclass is named AGXAccelerator, the class name Apple's sandbox profiles accept, as UniXNU's and data-a-live's are.
//      Its opens (type 0x4147) are NativeAdrenoPublish's connections.
//
// Device facts for NativeMetal (NativeAdrenoAbiDeviceInfo): chip 0x43051401, GMEM 3 MiB at 16 MiB, UCHE trap base, UBWC 4.0 with
// highest bank bit 16, swizzle levels 2 and 3, eight-channel macrotiles (a6xx_calc_ubwc_config, a740 family, Linux v6.16).
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOPlatformExpert.h>
#include <libkern/c++/OSSymbol.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>

extern "C" {
#include "AdrenoPM4.h"
}
#include "NativeAdrenoABI.h"
#include "NativeAdrenoUserClient.h"
#include "NativeAdrenoGpuContext.h"
#include "NativeAdrenoRing.h"
#include "NativeAdrenoSubmit.h"
#include "NativeAdrenoTimer.h"
#include "NativeAdrenoVm.h"
#include "GpuBridge.h"
#if NX769J_GPU_WAIT_RESULTS
#include "Nx769jGpuCoherence.h"
extern "C" volatile uint32_t native_adreno_coherent_skips[4];
#endif
#include "GpuJobOwners.h"
#include "Sm8650Gpu.h"

extern "C" void proc_selfname(char *, int);
extern "C" IOReturn native_adreno_publish(NativeAdrenoVm *vm, NativeAdrenoSubmit *submit, NativeAdrenoRing *ring,
    const NativeAdrenoRingClock *clock, const NativeAdrenoTimer *timer, const NativeAdrenoAbiDeviceInfo *info,
    uint32_t input_bits, uint32_t output_bits);
extern "C" IOReturn native_adreno_new_user_client(IOService *, task_t, void *, UInt32, OSDictionary *, IOUserClient **,
    unsigned);
extern "C" IOService *native_adreno_published_service() __attribute__((weak));
extern "C" uint32_t native_adreno_publish_stats(uint32_t *closed);
extern "C" volatile uint32_t native_adreno_cp_aperture[4];
extern "C" volatile uint32_t native_adreno_cp_check[6];
extern "C" volatile uint32_t native_adreno_table_switches[8];
extern "C" volatile uint32_t native_adreno_wc_enabled, native_adreno_owned_coherent;
extern "C" volatile uint32_t native_adreno_io_coherent, native_adreno_diag;
extern "C" volatile uint32_t native_adreno_coherence[8], native_adreno_wc_audit[6];
extern "C" volatile uint32_t native_adreno_wc_distrusted;
extern "C" volatile uint32_t native_adreno_fence_wait[8], native_adreno_submit_ibs[4];
#if NX769J_GPU_WAIT_RESULTS
extern "C" volatile uint32_t nx769j_adreno_wait_outcome[5];
extern "C" volatile uint64_t native_adreno_wait_outer[5];
#endif
extern "C" volatile uint64_t native_adreno_maint_phase[8][2];

// Apple's base of every GPU accelerator, as iOS 16's Metal discovery matches it. Empty: Metal only reads its properties
// and opens it; the opens are served by the subclass.
class IOAcceleratorES : public IOService {
	OSDeclareDefaultStructors(IOAcceleratorES);
};
OSDefineMetaClassAndStructors(IOAcceleratorES, IOService);

class AGXAccelerator : public IOAcceleratorES {
	OSDeclareDefaultStructors(AGXAccelerator);
public:
	IOReturn newUserClient(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties,
	    IOUserClient **handler) APPLE_KEXT_OVERRIDE;
	using IORegistryEntry::copyProperty;
	OSObject *copyProperty(const char *key) const APPLE_KEXT_OVERRIDE;
	OSObject *copyProperty(const OSString *key) const APPLE_KEXT_OVERRIDE;
	OSObject *copyProperty(const OSSymbol *key) const APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(AGXAccelerator, IOAcceleratorES);

namespace {
unsigned callerIndex()
{
	char name[nx769j_gpu::GpuJobOwners::ProcessNameBytes]{};
	proc_selfname(name, sizeof(name));
	return nx769j_gpu::GpuJobOwners::classify(name);
}

void observeMetalProperty(const char *key)
{
	if (!native_adreno_diag || !key) return;
	const bool className = !strcmp(key, "MetalPluginClassName");
	if (className || !strcmp(key, "MetalPluginName")) {
		nx769j_gpu::gJobOwners.property(callerIndex(), className);
	}
}
} // namespace

OSObject *AGXAccelerator::copyProperty(const char *key) const
{
	observeMetalProperty(key);
	return IORegistryEntry::copyProperty(key);
}

OSObject *AGXAccelerator::copyProperty(const OSString *key) const
{
	observeMetalProperty(key ? key->getCStringNoCopy() : nullptr);
	return IORegistryEntry::copyProperty(key);
}

OSObject *AGXAccelerator::copyProperty(const OSSymbol *key) const
{
	observeMetalProperty(key ? key->getCStringNoCopy() : nullptr);
	return IORegistryEntry::copyProperty(key);
}

#ifdef NX769J_RESIDENT_IO
#include <kern/task.h>
extern "C" void nx769j_display_client_opened(void);
#endif
IOReturn
AGXAccelerator::newUserClient(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties,
    IOUserClient **handler)
{
	const auto result = native_adreno_new_user_client(this, owningTask, securityID, type, properties, handler, 0);
#ifdef NX769J_RESIDENT_IO
	if (result==kIOReturnSuccess && handler && *handler && owningTask==current_task())
		nx769j_display_client_opened();
#endif
	if (native_adreno_diag) {
		nx769j_gpu::gJobOwners.driverReturn(callerIndex(), type, unsigned(result),
		    result == kIOReturnSuccess && handler && *handler);
	}
	return result;
}

namespace nx769j_gpu {
GpuJobOwners gJobOwners;

extern "C" uint32_t nx769j_compositor_submits(void);
extern "C" uint32_t nx769j_compositor_submits(void)
{
	return gJobOwners.read(GpuJobOwners::Backboardd, GpuJobOwners::Submitted).count;
}

namespace {
void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void say(const char *fmt, ...)
{
	char text[168];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(text, sizeof(text), fmt, ap);
	va_end(ap);
	report(text);
}

NativeAdrenoSubmit *gSubmit;
NativeAdrenoTimer gTimer;
NativeAdrenoRingClock gClock;
NativeAdrenoAbiDeviceInfo gInfo = {Sm8650GpuChipId, Sm8650GpuGmemBytes, SM8650_GPU_GMEM_BASE,
                                   SM8650_GPU_UCHE_TRAP_BASE, GpuClientVaStart, 0, Sm8650GpuUbwcHighestBankBit,
                                   Sm8650GpuUbwcSwizzle, Sm8650GpuUbwcMacrotileMode, Sm8650GpuUbwcVersion,
                                   NativeAdrenoDeviceClientIova, 0};

int timerRead(void *, uint32_t reg, uint32_t *value) { return gpuRead32(nullptr, reg, value); }
const NativeAdrenoTimeIo gTimerIo{nullptr, timerRead};

// Run before IOService publication. No user connection or process page table is involved.
// Retain the client and all of its mappings on an uncertain submit or fence timeout.
NativeAdrenoUserClient *gProbe;
NativeAdrenoAbiSubmit *gProbeRequest;   // allocated only for the optional IB probe

constexpr unsigned kSide = 16, kPixels = kSide * kSide;
constexpr unsigned kOutput = 512, kIbWords = 3 + kPixels;
constexpr uint32_t kCanary = 0xa5a5a5a5;
static_assert(kIbWords < kOutput && (kOutput + kPixels) * sizeof(uint32_t) < GpuPageBytes, "probe bounds");

uint32_t pixel(unsigned i, unsigned pass)
{
	return 0xff000000u | ((i % kSide) * 17u << 16) | ((i / kSide) * 17u << 8) | (pass == 1 ? 0x75u : 0x8au);
}

bool probeTransfer(NativeAdrenoRing *ring, unsigned pass)
{
	NativeAdrenoAbiBoAlloc alloc{GpuPageBytes, 12, 1};
	NativeAdrenoAbiBoAllocReply bo{};
	NativeAdrenoAbiSubmitReply submitted{};
	auto failed = [&](const char *step, IOReturn error) {
		say("ib %u %s failed %x handle %llu fence %llu seen %u", pass, step, unsigned(error),
		    (unsigned long long)bo.handle, (unsigned long long)submitted.fence, ring->completedFence());
		return false;
	};
	IOReturn status = gProbe->allocBo(&alloc, &bo);
	if (status) return failed("allocate", status);
	NativeAdrenoAbiBoMap map{bo.handle, GpuClientVaStart, 3, 0, 2, 0};
	NativeAdrenoAbiBoMapReply mapped{};
	status = gProbe->mapBo(&map, &mapped);
	if (status || mapped.iova != map.iova) return failed("GPU map", status ? status : kIOReturnBadArgument);
	NativeAdrenoAbiBoCpuMap cpu{bo.handle};
	NativeAdrenoAbiBoCpuMapReply view{};
	status = gProbe->cpuMap(&cpu, &view);
	if (status) return failed("CPU map", status);
	NativeAdrenoMemory *memory = gProbe->memoryForToken(view.token);
	if (!memory || !memory->mapping() || view.bytes != GpuPageBytes || memory->bytes() != view.bytes) {
		return failed("CPU view", kIOReturnBadArgument);
	}
	volatile uint32_t *page = static_cast<volatile uint32_t *>(memory->mapping());
	uint32_t header = 0;
	if (AdrenoPM4Type7(0x3d, 2 + kPixels, &header) != AdrenoPM4Success) return failed("PM4", kIOReturnBadArgument);
	const uint64_t dst = mapped.iova + kOutput * sizeof(uint32_t);
	page[0] = header;  // CP_MEM_WRITE, XY gradient with a different blue channel on each pass
	page[1] = uint32_t(dst);
	page[2] = uint32_t(dst >> 32);
	for (unsigned i = 0; i < kPixels; i++) page[3 + i] = pixel(i, pass);
	for (unsigned i = kIbWords; i < GpuPageBytes / 4; i++) page[i] = kCanary;
	__builtin_arm_dsb(0xf);
	status = memory->publishForDevice(0, view.bytes, true);
	if (status) return failed("publish", status);

	gProbeRequest->buffer_count = 1;
	gProbeRequest->buffers[0] = {bo.handle, mapped.iova, kIbWords * sizeof(uint32_t)};
	const uint32_t previous = ring->lastSubmitted();
	status = gProbe->submit(gProbeRequest, &submitted, &gClock);
	if (status || submitted.fence != uint64_t(previous) + 1) return failed("submit", status ? status : kIOReturnIOError);
	NativeAdrenoAbiWaitFence wait{submitted.fence, 200000000};
	status = gProbe->waitFence(&wait, &gClock);
	if (status || ring->completedFence() != submitted.fence) return failed("wait", status ? status : kIOReturnIOError);
	status = memory->acquireDeviceWrites(0, view.bytes);
	if (status) return failed("acquire", status);
	__builtin_arm_dsb(0xf);
	unsigned correct = 0, untouched = 0, wrong = 0, guard = 0;
	for (unsigned i = kIbWords; i < GpuPageBytes / 4; i++) {
		const uint32_t got = page[i];
		const bool target = i >= kOutput && i < kOutput + kPixels;
		const uint32_t want = target ? pixel(i - kOutput, pass) : kCanary;
		if (got != want && !untouched && !wrong && !guard) {
			say("ib %u first mismatch byte %u want %08x got %08x", pass, i * 4, want, got);
		}
		if (!target) guard += got != want;
		else if (got == want) correct++;
		else if (got == kCanary) untouched++;
		else wrong++;
	}
	say("ib %u fence %u seen %u correct %u untouched %u wrong %u guard_changed %u", pass,
	    unsigned(submitted.fence), ring->completedFence(), correct, untouched, wrong, guard);
	NativeAdrenoAbiBoCpuUnmap unmap{bo.handle, view.token, 0};
	status = gProbe->cpuUnmap(&unmap);
	if (status) return failed("CPU unmap", status);
	NativeAdrenoAbiBoFree release{bo.handle};
	status = gProbe->freeBo(&release);
	if (status) return failed("free", status);
	return correct == kPixels && guard == 0;
}

#if NX769J_GPU_WAIT_RESULTS
// The CP accesses only freshly allocated scratch. Use distinct NC references
// instead of creating a second CPU mapping with incompatible attributes.
// Inconclusive cache evidence selects maintained mappings. A lost fence or
// unsafe unmap stops publication and leaves the scratch held for reset.
static NativeAdrenoMemory coherencePages[8];
static bool qualifyCoherence(NativeAdrenoVm *vm, NativeAdrenoRing *ring)
{
    using namespace nx769j_coherence;
    static_assert(Words * sizeof(uint32_t) == GpuPageBytes, "coherence page");
    uint64_t ctr = 0;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    if ((4u << ((ctr >> 16) & 15)) != 64 || ring->lastSubmitted() != ring->completedFence()) {
        say("coh skipped: line size or ring busy");
        return true;
    }
    uint64_t handles[8]{};
    volatile uint32_t *page[8]{};
    uint32_t words[28]{};
    Evidence e{};
    auto cleanup = [&]() {
        for (unsigned i = 8; i-- > 0;) {
            if (handles[i] && vm->unmap(handles[i])) return false;
            if (coherencePages[i].backed() && coherencePages[i].release()) return false;
        }
        return true;
    };
    auto address = [](unsigned i) { return uint64_t(GpuClientVaStart) + uint64_t(i) * GpuPageBytes; };
    for (unsigned i = 0; i < 8; ++i) {
        auto &bo = coherencePages[i];
        // Pair 0 NC read control, pair 1 WB source, pair 2 WB destination,
        // pair 3 NC write control. All CPU views are normal cached mappings.
        const bool wb = i == 2 || i == 5;
        if (bo.allocate(GpuPageBytes, 40, true, GpuPageBytes) || !bo.mapping() ||
            bo.writeCombined() || bo.imported() || bo.spanCount() != 1 ||
            vm->map(&bo, 0, address(i), (i & 1) ? 3 : 1, wb ? 1 : 0, wb ? 3 : 2, &handles[i])) {
            say("coh setup refused page=%u", i);
            return cleanup();
        }
        page[i] = static_cast<volatile uint32_t *>(bo.mapping());
        for (unsigned w = 0; w < Words; ++w) page[i][w] = marker(i, w);
        if (NativeAdrenoMaintainOwnedPages(bo.mapping(), GpuPageBytes, NativeAdrenoClean)) return cleanup();
    }
    for (unsigned i = 0; i < 4; ++i) {
        uint32_t *cmd = words + i * 7;
        if (AdrenoPM4Type7(0x75, 5, cmd) != AdrenoPM4Success ||
            AdrenoPM4Type7(0x12, 0, cmd + 6) != AdrenoPM4Success) return cleanup();
        const uint64_t src = address(i * 2), dst = address(i * 2 + 1);
        cmd[1] = Words;
        cmd[2] = uint32_t(src); cmd[3] = uint32_t(src >> 32);
        cmd[4] = uint32_t(dst); cmd[5] = uint32_t(dst >> 32);
    }
    const auto clock = commandClock();
    uint32_t fence = 0, seen = 0;
    for (unsigned w = 0; w < Words; ++w) {
        page[0][w] = marker(8, w);
        page[2][w] = marker(9, w);
        (void)page[5][w];
        (void)page[7][w];
    }
    __builtin_arm_dsb(0xf);
    // Submit::submit would clean the sources and invalidate the controls.
    if (ring->submit(words, 28, &fence) || !fence ||
        ring->wait(fence, &clock, 200000, &seen) || seen != fence || ring->completedFence() != fence) {
        say("coh fence uncertain issued=%u seen=%u", fence, seen);
        return false;
    }
    __builtin_arm_dsb(0xf);
    for (unsigned w = 0; w < Words; ++w) {
        e.writeNew += page[5][w] == marker(4, w);
        if (!(w & 15)) e.residentLines += page[7][w] == marker(7, w);
    }
    for (unsigned i = 1; i < 8; i += 2)
        if (coherencePages[i].acquireDeviceWrites(0, GpuPageBytes)) return cleanup();
    __builtin_arm_dsb(0xf);
    for (unsigned w = 0; w < Words; ++w) {
        if (!(w & 15)) e.dirtyLines += page[1][w] == marker(0, w);
        e.readNew += page[3][w] == marker(9, w);
        e.writeAfter += page[5][w] == marker(4, w);
        e.controlNew += page[7][w] == marker(6, w);
    }
    if (!cleanup()) return false;
    native_adreno_io_coherent = e.passed() ? 1u : 0u;
    say("coh NC dirty=%u resident=%u read=%u write=%u/%u control=%u owned-ro=%u",
        e.dirtyLines, e.residentLines, e.readNew, e.writeNew, e.writeAfter, e.controlNew,
        unsigned(native_adreno_io_coherent));
    return true;
}
#endif

bool probeClient(NativeAdrenoVm *vm, NativeAdrenoRing *ring, unsigned ias)
{
	progress(0xc3);
	gProbe = new NativeAdrenoUserClient;
	gProbeRequest = static_cast<NativeAdrenoAbiSubmit *>(IOMallocZero(sizeof(*gProbeRequest)));
	if (!gProbe || !gProbeRequest) return false;
	IOReturn status = gProbe->open(NativeAdrenoAbiVersion, vm, gSubmit, ring, ias, 40);
	if (!status) status = gProbe->setScope(0, GpuClientVaStart, GpuPageBytes);
	say("ib kernel client: open/scope %x ABI %u", unsigned(status), unsigned(NativeAdrenoAbiVersion));
	if (status) return false;
	for (unsigned pass = 1; pass <= 2; pass++) {
		progress(0xc3 + pass);
		if (!probeTransfer(ring, pass)) return false;
	}
	status = gProbe->close();
	say("ib kernel client: close %x live %u", unsigned(status), unsigned(gProbe->liveObjects()));
	return status == kIOReturnSuccess;
}
} // namespace

bool
publish()
{
	progress(0xc0);
	NativeAdrenoVm *vm = NativeAdrenoGpuContextVm();
	NativeAdrenoRing *ring = commandRing();
	if (!vm || !ring) {
		say("publish: no GPU VM or ring");
		return false;
	}
	/* This must precede the board's CP probe and every client allocation: BO cache
	 * attributes are captured at creation, so a later toggle does not convert them. */
	// The 20F66 A750 probe loses guard words and can stall at the draw fence
	// with WC system BOs. Keep the maintained path unless explicitly testing WC.
	unsigned wc = 0, diag = 0;
	PE_parse_boot_argn("nx769j-gpu-wc", &wc, sizeof(wc));
	PE_parse_boot_argn("nx769j-gpu-diag", &diag, sizeof(diag));
	native_adreno_wc_enabled = wc == 1;
	native_adreno_diag = diag == 1;
	say("cache policy: native BO write-combine %u", unsigned(native_adreno_wc_enabled));
	// The submitter lives until reset. Allocate after IOKit startup so its
	// buffers do not consume the fixed D94AP prelink data window.
	gSubmit = new NativeAdrenoSubmit;
	if (!gSubmit) {
		say("publish: submit allocation failed");
		return false;
	}
#if NX769J_GPU_WAIT_RESULTS
	unsigned qualify = 1;
	PE_parse_boot_argn("nx769j-coh", &qualify, sizeof(qualify));
	native_adreno_io_coherent = 0;
	native_adreno_owned_coherent = 0;
	if (qualify == 1 && !native_adreno_wc_enabled && !qualifyCoherence(vm, ring)) {
		say("coh unsafe retirement, GPU unpublished");
		return false;
	}
#endif
	const IOReturn attached = gSubmit->attach(vm, ring);
	const IOReturn timer = gTimer.attach(&gTimerIo, NativeAdrenoTimeCp);
#if NX769J_GPU_WAIT_RESULTS
	// Query capacity before emitting any CP_REG_TO_MEM packets. The
	// existing 64 timeline slots live at +512 in the ring fence page.
	unsigned timing = 1;
	PE_parse_boot_argn("nx769j-cp-time", &timing, sizeof(timing));
	uint64_t begin = 0, end = 0;
	const uint32_t stampState = ring->timeline(0, &begin, &end);
	const bool stampOn = timing == 1 && !attached && !timer && (stampState & 5u) == 5u;
	ring->setTimeline(stampOn);
	say("CP timing enabled=%u state=%x hz=19200000", unsigned(stampOn), stampState);
#endif
	const unsigned ias = NativeAdrenoGpuContextInputBits();
	gInfo.va_size = ias > 32 ? (1ull << ias) - GpuClientVaStart : 0;
	gClock = commandClock();
	unsigned probe = 0;
	if (!attached && PE_parse_boot_argn("nx769j-gpu-ib", &probe, sizeof(probe)) && probe == 1 &&
	    !probeClient(vm, ring, ias)) {
		execReport();
		return false;
	}
	progress(0xc1);
	const IOReturn published = attached ? attached :
	    native_adreno_publish(vm, gSubmit, ring, &gClock, timer ? nullptr : &gTimer, &gInfo, ias, 40);
	say("publish: submit %x timer %x ias %u va %llx -> %x", unsigned(attached), unsigned(timer), ias,
	    (unsigned long long)gInfo.va_size, unsigned(published));
	if (published) {
		return false;
	}
	progress(0xc2);
	AGXAccelerator *accelerator = new AGXAccelerator;
	if (!accelerator || !accelerator->init()) {
		say("accelerator: allocation failed");
		return false;
	}
	// The keys Metal's _MTLRegisterDevices reads; the bundle reaches /System/Library/Extensions through the GPU addon
	// mount. Publication and driver creation precede the final IOKit open result.
	accelerator->setProperty("MetalPluginName", "NativeAdrenoMetal");
	accelerator->setProperty("MetalPluginClassName", "NativeAdrenoMetalDevice");
	// Sheng's service-scoped wildcard is expanded by the ordered XNU patch. It grants only opens on this accelerator.
	accelerator->setProperty("NativeSandboxGrantProcess", "*");
	accelerator->setProperty("IOGLBundleName", "AppleMetalOpenGLRenderer");
	IOService *attach_parent = native_adreno_published_service ? native_adreno_published_service() : nullptr;
	if (!attach_parent) attach_parent = IOService::getPlatform();
	if (!accelerator->attach(attach_parent)) {
		accelerator->release();
		say("accelerator: attach failed");
		return false;
	}
	accelerator->registerService();
	say("accelerator: IOAcceleratorES/AGXAccelerator registered, MetalPluginName NativeAdrenoMetal");
	return true;
}

namespace {
// Share only a completed, immutable snapshot with the CDC heartbeat. No MMIO,
// VM walks or printing from the pinned driver's submission gate.
struct FirstStall {
	uint32_t state[2 + NativeAdrenoRingStallWords], fault[4], handles[4], ib[32];
	IOReturn result;
};
FirstStall gStall;
enum : unsigned { Empty, Writing, Ready, Reported };
unsigned gStallState;

void reportFirstStall()
{
	unsigned expected = Ready;
	if (!__atomic_compare_exchange_n(&gStallState, &expected, Reported, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
		return;
	const auto &s = gStall;
	const uint32_t *r = s.state + 2; // NativeAdrenoRing::stallState register order
	printf("NX769J GPU first stall fence %u waits %u rptr/wptr %x/%x BR ib1 %08x%08x left %x BV rptr %x ib1-lo %08x left %x\n",
	    s.state[0], s.state[1], r[8], r[9], r[11], r[10], r[12], r[16], r[17], r[18]);
	printf("NX769J GPU stall SMMU fsr %x far %08x%08x syn %x handles next/br/bv/bv2 %x/%x/%x/%x\n",
	    s.fault[0], s.fault[2], s.fault[1], s.fault[3], s.handles[0], s.handles[1], s.handles[2], s.handles[3]);
	const uint32_t *ib = s.ib;
	printf("NX769J GPU IB fence %u iova %08x%08x bytes %x head %s status %x\n",
	    ib[0], ib[2], ib[1], ib[3], s.result ? "unavailable" : "sampled", unsigned(s.result));
	if (s.result) return;
	// One printf per row avoids interleaved per-word CDC copies. Never expose padding past the IB.
	for (unsigned i = 0; i + 4 <= 28 && i + 4 <= ib[3] / 4; i += 4)
		printf("NX769J GPU IB head %u: %08x %08x %08x %08x\n", i, ib[i+4], ib[i+5], ib[i+6], ib[i+7]);
}
} // namespace

extern "C" void nx769j_gpu_first_stall(const volatile uint32_t *state, const volatile uint32_t *memory,
    const volatile uint32_t *ib, IOReturn result)
{
	unsigned expected = Empty;
	if (!__atomic_compare_exchange_n(&gStallState, &expected, Writing, false, __ATOMIC_RELAXED, __ATOMIC_RELAXED))
		return;
	for (unsigned i = 0; i < 2 + NativeAdrenoRingStallWords; ++i) gStall.state[i] = state[i];
	for (unsigned i = 0; i < 4; ++i) {
		gStall.fault[i] = memory[i];
		gStall.handles[i] = memory[55 + i];
	}
	if (ib) for (unsigned i = 0; i < (result ? 4u : 32u); ++i) gStall.ib[i] = ib[i];
	gStall.result = result;
	__atomic_store_n(&gStallState, Ready, __ATOMIC_RELEASE);
}

void
publishReport()
{
	uint32_t closed = 0;
	const uint32_t opened = native_adreno_publish_stats(&closed);
	char text[96];
	snprintf(text, sizeof(text), "clients opened %u closed %u", opened, closed);
	printf("NX769J GPU %s\n", text);
	/* The catalog's bounded CP-switch probe creates, submits on, reads back and frees one process VM.
	 * Expose its existing result even when no userspace client was discovered by launchd. */
	printf("NX769J GPU VM aperture %u/%08x cp %08x mode %u steps %08x/%08x/%08x/%08x/%08x fence %u vms %u/%u live %u peak %u switches cp/cpu %u/%u\n",
	    unsigned(native_adreno_cp_aperture[0]), unsigned(native_adreno_cp_aperture[1]),
	    unsigned(native_adreno_cp_aperture[2]), unsigned(native_adreno_cp_aperture[3]),
	    unsigned(native_adreno_cp_check[0]), unsigned(native_adreno_cp_check[1]),
	    unsigned(native_adreno_cp_check[2]), unsigned(native_adreno_cp_check[3]),
	    unsigned(native_adreno_cp_check[4]), unsigned(native_adreno_cp_check[5]),
	    unsigned(native_adreno_table_switches[2]), unsigned(native_adreno_table_switches[3]),
	    unsigned(native_adreno_table_switches[4]), unsigned(native_adreno_table_switches[5]),
	    unsigned(native_adreno_table_switches[0]), unsigned(native_adreno_table_switches[1]));
	if (!native_adreno_diag) return;
	// Each PID/fence pair is atomic; the stage totals are sampled independently.
	for (unsigned owner = 0; owner < GpuJobOwners::Count; ++owner) {
		const auto discovery = gJobOwners.discovery(owner);
		printf("NX769J GPU discovery %s name %u class %u plugin %u created %u status %08x other %u type %08x\n",
		    GpuJobOwners::name(owner), discovery.nameReads, discovery.classReads, discovery.pluginRequests,
		    discovery.pluginCreated, discovery.lastPluginStatus, discovery.otherRequests, discovery.lastOtherType);
		const auto submit = gJobOwners.read(owner, GpuJobOwners::Submitted);
		const auto retire = gJobOwners.read(owner, GpuJobOwners::Retired);
		const auto drop = gJobOwners.read(owner, GpuJobOwners::Dropped);
		printf("NX769J GPU jobs %s submit %u last %u/%u retire %u last %u/%u drop %u last %u/%u\n",
		    GpuJobOwners::name(owner), submit.count, submit.pid, submit.fence,
		    retire.count, retire.pid, retire.fence, drop.count, drop.pid, drop.fence);
	}
	const auto &phase = native_adreno_maint_phase[NativeAdrenoPhaseSubmit];
	printf("NX769J GPU diagnostics wc-enabled %u system-wc %u owned/io %u/%u submit maintenance calls %llu KiB %llu reasserted %u distrusted %u\n",
	    unsigned(native_adreno_wc_enabled), unsigned(NativeAdrenoUserClient::systemWriteCombined()),
	    unsigned(native_adreno_owned_coherent), unsigned(native_adreno_io_coherent),
	    (unsigned long long)phase[0], (unsigned long long)phase[1],
	    unsigned(native_adreno_wc_audit[5]), unsigned(native_adreno_wc_distrusted));
#if NX769J_GPU_WAIT_RESULTS
	printf("NX769J GPU coh owned-ro=%u skip map/unmap/publish/acquire=%u/%u/%u/%u\n",
	    unsigned(native_adreno_io_coherent), native_adreno_coherent_skips[0], native_adreno_coherent_skips[1],
	    native_adreno_coherent_skips[2], native_adreno_coherent_skips[3]);
#endif
	if (native_adreno_line_audit)
		printf("NX769J GPU WC audit count %u lines %u dirty %u stale %u error %x\n",
		    native_adreno_wc_audit[0], native_adreno_wc_audit[1], native_adreno_wc_audit[2],
		    native_adreno_wc_audit[3], native_adreno_wc_audit[4]);
	else printf("NX769J GPU WC audit unavailable\n");
	if (native_adreno_dram_read32 && native_adreno_cached_read32)
		printf("NX769J GPU coherence samples %u cached/before/after %08x/%08x/%08x mismatches %u\n",
		    native_adreno_coherence[0], native_adreno_coherence[1], native_adreno_coherence[2],
		    native_adreno_coherence[3], native_adreno_coherence[4]);
	else printf("NX769J GPU coherence unavailable\n");
	printf("NX769J GPU fence waits calls %u timeouts %u fence %u observed %u issued/completed %u/%u unowned %u refused %u\n",
	    unsigned(native_adreno_fence_wait[0]), unsigned(native_adreno_fence_wait[1]),
	    unsigned(native_adreno_fence_wait[2]), unsigned(native_adreno_fence_wait[3]),
	    unsigned(native_adreno_fence_wait[4]), unsigned(native_adreno_fence_wait[5]),
	    unsigned(native_adreno_fence_wait[6]), unsigned(native_adreno_fence_wait[7]));
	printf("NX769J GPU submits calls %u IBs %u max %u over16 %u\n",
	    native_adreno_submit_ibs[0], native_adreno_submit_ibs[1], native_adreno_submit_ibs[2], native_adreno_submit_ibs[3]);
#if NX769J_GPU_WAIT_RESULTS
	printf("NX769J GPU wait results calls %u completed %u pending %u expired %u failed %u\n",
	    nx769j_adreno_wait_outcome[0], nx769j_adreno_wait_outcome[1], nx769j_adreno_wait_outcome[2],
	    nx769j_adreno_wait_outcome[3], nx769j_adreno_wait_outcome[4]);
	printf("NX769J GPU wait timing calls %llu total_us %llu polls %llu max_us %llu unlocked %llu\n",
	    native_adreno_wait_outer[0], native_adreno_wait_outer[1], native_adreno_wait_outer[2],
	    native_adreno_wait_outer[3], native_adreno_wait_outer[4]);
#endif
	reportFirstStall();
}
} // namespace nx769j_gpu
