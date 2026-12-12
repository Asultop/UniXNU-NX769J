// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Adreno 750 user-space surface (nx769j-gpu=11), after GpuCommand.cpp left the CP running on ring 0:
//
//   1. UniXNU NativeAdrenoPublish: a NativeAdrenoGpuPublished service whose connections (AGXDeviceUserClient) each get a
//      NativeAdrenoUserClient core with its own GPU address space on the one ring; it carries NativeAdrenoABI.h version 2,
//      the ABI Turnip's Darwin backend and the Metal plugin are built against (scripts/build-nx769j-metal.sh).
//   2. The accelerator iOS 16's Metal discovery looks for: IOServiceMatching("IOAcceleratorES"), then MetalPluginName ->
//      /System/Library/Extensions/<name>.bundle and MetalPluginClassName. Apple's IOGPUFamily (which owns IOAcceleratorES)
//      is not in this kernelcache, so the class is defined here, empty, as ios-fuxi and data-a-live do on iOS 16. The
//      subclass is named AGXAccelerator, the class name Apple's sandbox profiles accept, as UniXNU's and data-a-live's are.
//      Its opens (type 0x4147, Turnip's default) are NativeAdrenoPublish's connections.
//
// Device facts for Turnip (NativeAdrenoAbiDeviceInfo): chip 0x43051401, GMEM 3 MiB at 16 MiB, UCHE trap base, UBWC 4.0 with
// highest bank bit 16, swizzle levels 2 and 3, eight-channel macrotiles (a6xx_calc_ubwc_config, a740 family, Linux v6.16).
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOPlatformExpert.h>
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

extern "C" IOReturn native_adreno_publish(NativeAdrenoVm *vm, NativeAdrenoSubmit *submit, NativeAdrenoRing *ring,
    const NativeAdrenoRingClock *clock, const NativeAdrenoTimer *timer, const NativeAdrenoAbiDeviceInfo *info,
    uint32_t input_bits, uint32_t output_bits);
extern "C" IOReturn native_adreno_new_user_client(IOService *, task_t, void *, UInt32, OSDictionary *, IOUserClient **,
    unsigned);
extern "C" uint32_t native_adreno_publish_stats(uint32_t *closed);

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
};
OSDefineMetaClassAndStructors(AGXAccelerator, IOAcceleratorES);

IOReturn
AGXAccelerator::newUserClient(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties,
    IOUserClient **handler)
{
	return native_adreno_new_user_client(this, owningTask, securityID, type, properties, handler, 0);
}

namespace nx769j_gpu {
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

NativeAdrenoSubmit gSubmit;
NativeAdrenoTimer gTimer;
NativeAdrenoRingClock gClock;
NativeAdrenoAbiDeviceInfo gInfo = {0x43051401u, 3u << 20, 0x1000000ull, 0x1fffffffff000ull, GpuClientVaStart, 0, 16, 6, 1, 4,
                                   NativeAdrenoDeviceClientIova, 0};

int timerRead(void *, uint32_t reg, uint32_t *value) { return gpuRead32(nullptr, reg, value); }
const NativeAdrenoTimeIo gTimerIo{nullptr, timerRead};

// Run before IOService publication. No user connection or process page table is involved.
// Retain the client and all of its mappings on an uncertain submit or fence timeout.
NativeAdrenoUserClient gProbe;
NativeAdrenoAbiSubmit gProbeRequest;   // too large for the worker stack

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
	IOReturn status = gProbe.allocBo(&alloc, &bo);
	if (status) return failed("allocate", status);
	NativeAdrenoAbiBoMap map{bo.handle, GpuClientVaStart, 3, 0, 2, 0};
	NativeAdrenoAbiBoMapReply mapped{};
	status = gProbe.mapBo(&map, &mapped);
	if (status || mapped.iova != map.iova) return failed("GPU map", status ? status : kIOReturnBadArgument);
	NativeAdrenoAbiBoCpuMap cpu{bo.handle};
	NativeAdrenoAbiBoCpuMapReply view{};
	status = gProbe.cpuMap(&cpu, &view);
	if (status) return failed("CPU map", status);
	NativeAdrenoMemory *memory = gProbe.memoryForToken(view.token);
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

	gProbeRequest.buffer_count = 1;
	gProbeRequest.buffers[0] = {bo.handle, mapped.iova, kIbWords * sizeof(uint32_t)};
	const uint32_t previous = ring->lastSubmitted();
	status = gProbe.submit(&gProbeRequest, &submitted, &gClock);
	if (status || submitted.fence != uint64_t(previous) + 1) return failed("submit", status ? status : kIOReturnIOError);
	NativeAdrenoAbiWaitFence wait{submitted.fence, 200000000};
	status = gProbe.waitFence(&wait, &gClock);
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
	status = gProbe.cpuUnmap(&unmap);
	if (status) return failed("CPU unmap", status);
	NativeAdrenoAbiBoFree release{bo.handle};
	status = gProbe.freeBo(&release);
	if (status) return failed("free", status);
	return correct == kPixels && guard == 0;
}

bool probeClient(NativeAdrenoVm *vm, NativeAdrenoRing *ring, unsigned ias)
{
	progress(0xc3);
	IOReturn status = gProbe.open(NativeAdrenoAbiVersion, vm, &gSubmit, ring, ias, 40);
	if (!status) status = gProbe.setScope(0, GpuClientVaStart, GpuPageBytes);
	say("ib kernel client: open/scope %x ABI %u", unsigned(status), unsigned(NativeAdrenoAbiVersion));
	if (status) return false;
	for (unsigned pass = 1; pass <= 2; pass++) {
		progress(0xc3 + pass);
		if (!probeTransfer(ring, pass)) return false;
	}
	status = gProbe.close();
	say("ib kernel client: close %x live %u", unsigned(status), unsigned(gProbe.liveObjects()));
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
	const IOReturn attached = gSubmit.attach(vm, ring);
	const IOReturn timer = gTimer.attach(&gTimerIo, NativeAdrenoTimeCp);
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
	    native_adreno_publish(vm, &gSubmit, ring, &gClock, timer ? nullptr : &gTimer, &gInfo, ias, 40);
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
	// mount. NativeSandboxGrantProcess (zzw-native-adreno-sandbox-grant) lets every Metal client open it.
	accelerator->setProperty("MetalPluginName", "NativeAdrenoMetal");
	accelerator->setProperty("MetalPluginClassName", "NativeAdrenoMetalDevice");
	accelerator->setProperty("NativeSandboxGrantProcess", "*");
	if (!accelerator->attach(IOService::getPlatform())) {
		accelerator->release();
		say("accelerator: attach failed");
		return false;
	}
	accelerator->registerService();
	say("accelerator: IOAcceleratorES/AGXAccelerator registered, MetalPluginName NativeAdrenoMetal");
	return true;
}

void
publishReport()
{
	uint32_t closed = 0;
	const uint32_t opened = native_adreno_publish_stats(&closed);
	char text[96];
	snprintf(text, sizeof(text), "clients opened %u closed %u", opened, closed);
	printf("NX769J GPU %s\n", text);
}
} // namespace nx769j_gpu
