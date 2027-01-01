// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J D94AP: instantiate the owned GopFramebuffer subclass after its
// original family. The boot thread calls these entries on either side of
// IOKitBSDInit, as in UniXNU-sheng and houji 7f433e5.
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOUserClient.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <kern/task.h>
#include <sys/proc.h>
#include <pexpert/pexpert.h>
#include <mach/kmod.h>
#include <sys/param.h>
#include <mach/mach_time.h>
#include "Nx769jHalfCopy.h"
#include "Nx769jScanoutMode.h"
#include "Nx769jVmReport.h"
#include "../usb/Nx769jScreenshot.h"

extern "C" {
extern kmod_info_t g_kernel_kmod_info;
extern volatile int native_mobile_graphics_load_status;
void native_legacy_display_static_init(void) __asm__("__GLOBAL__sub_I_NativeLegacyDisplay.cpp");
IOService *native_legacy_display_allocate(void);
kern_return_t OSKextLoadKextWithIdentifier(const char *);
int nx769j_keystore_publish(void);
void nx769j_keys_start(void);
// The camera archive provides the callback only in the USB-capable link.
__attribute__((weak)) void (*nx769j_camera_late)(void) = nullptr;
__attribute__((weak)) void (*nx769j_wifi_late)(void) = nullptr;
void nx769j_wifi_survey(void);
bool nx769j_dpu_qualify_probe(void);
void sheng_gpu_power_probe(void);
extern volatile uint32_t native_gpu_probe_done, native_gpu_metal_stage;
extern unsigned nx769j_console_cdc_only;
bool native_adreno_fences_detail(uint32_t *, uint32_t *, uint32_t *);
uint32_t native_adreno_submit_count(void);
extern volatile uint64_t native_legacy_swap_timeouts;
extern volatile uint32_t native_adreno_scanout_waits[7];
extern volatile uint32_t native_adreno_wptr_fence[4], native_adreno_submit_rejection_count;
extern volatile uint64_t native_gop_wait_stats[7], native_gop_gpu_offers, native_gop_gpu_completions;
extern volatile uint64_t native_gop_gpu_failures, native_gop_gpu_abandoned;
unsigned nx769j_dpu_pipe_mask(void);
bool nx769j_panel_refresh_start(void);
bool nx769j_paired_refresh_start(void);
bool nx769j_manual_refresh_ready(void);
void nx769j_display_dpu_start(void);
unsigned native_legacy_refresh_hz(void);
void nx769j_dpu10_backend_probe(void);
extern volatile uint32_t nx769j_display_dpu_state;
void nx769j_preview_start(void);
bool nx769j_scanout_capture(void *, uint8_t *);
void native_gop_presenter_static_init(void) __asm__("__GLOBAL__sub_I_NativeGOPPresenter.cpp");
IOService *native_gop_presenter_create(void);
void native_gop_presenter_set_source(IOService *, IOService *);
bool native_gop_gpu_offer(IOService *, void *, IOMemoryDescriptor *, uint64_t, uint32_t, uint32_t, uint32_t);
void native_ufs_slot_stats(uint32_t *, uint32_t *, uint64_t *);
void native_ufs_stats_text(char *, size_t);
extern volatile uint32_t native_ufs_blocks_published, native_ufs_irq_mode, native_ufs_list_mode;
extern volatile uint64_t native_ufs_block_failures, native_ufs_read_ticks, native_ufs_verify_ticks;
extern volatile uint32_t native_ufs_integrity_failures;
void nx769j_preview_blank(uint32_t, uint32_t);
uint64_t native_legacy_surface_stride(OSObject *);
uint32_t native_legacy_surface_format(OSObject *), native_legacy_surface_planes(OSObject *);
void nx769j_panel_prepare(void);
void nx769j_panel_complete(int, unsigned);
bool nx769j_preview_copy(const volatile uint32_t *, uint32_t, uint32_t, uint32_t, uint32_t);
bool nx769j_half_copy_convert(volatile void *, uint64_t, uint64_t, const void *, uint64_t, uint64_t, uint32_t, uint32_t, const uint8_t *);
void nx769j_half_copy_observed(uint64_t, uint64_t);
extern unsigned int vm_page_free_count, vm_page_active_count, vm_page_inactive_count;
extern unsigned int vm_page_wire_count, vm_page_speculative_count;
uint64_t nx769j_vm_purgeable_pages(void);
extern uint32_t vm_page_pages;
extern unsigned int memorystatus_available_pages;
}

namespace {
// Match the measured GOP, not the iPhone identity's nominal resolution.
constexpr uint64_t kBase = 0xe3940000;
constexpr uint32_t kWidth = 1116, kHeight = 2480, kStride = kWidth * 4;
constexpr uint64_t kBytes = uint64_t(kStride) * kHeight;
static_assert(kBytes <= 0x2b00000, "GOP outside the reserved splash window");
IOService *pending;
IOService *owner;
unsigned swapStage;
// Borrow only during a copy callback. The component owns the live map.
const volatile uint32_t *pixels;
void *capturePanel;
uint8_t *captureRGB;
uint32_t captureState, captureFrames;
bool attempted;
bool gpuRequested;
bool presenterAttempted;
IOService *gpuPresenter;
uint32_t copies, retired, errors, accepted, rejected, clients, ticks, blanks;
uint32_t vsyncEvents[6], clientEntries, prepares;
// First timestamps are independent milestones. Opens can overlap and one
// swap can prepare scanout twice. Never pair callbacks by array index.
uint64_t firstOpen, firstClient, firstValidation, firstPrepare, firstCopy, firstRetire;
extern "C" void nx769j_shot_arm(void *panel) {
    unsigned enabled = 0;
    if (panel && PE_parse_boot_argn("nx769j-shot", &enabled, sizeof(enabled)) && enabled == 1)
        __atomic_store_n(&capturePanel, panel, __ATOMIC_RELEASE);
}

// Read from an independent mapping of the validated splash allocation.
extern "C" bool nx769j_scanout_capture(void *panel, uint8_t *out) {
    if (!out || !panel || panel != owner || nx769j_scanout_mode() || !pixels) return false;
    auto mem = IODeviceMemory::withRange(kBase, kBytes);
    if (!mem) return false;
    auto mapping = mem->map();
    mem->release();
    if (!mapping) return false;
    auto src = reinterpret_cast<const volatile uint32_t *>(mapping->getVirtualAddress());
    bool valid = src && mapping->getLength() == kBytes && mapping->getPhysicalAddress() == kBase;
    if (valid) for (unsigned y=0; y<kHeight; ++y)
        nx_shot_rgb_row(out + y*kWidth*3, src + y*kWidth, kWidth);
    mapping->release();
    return valid;
}

extern "C" int nx769j_shot_request(void) {
    void *panel = __atomic_load_n(&capturePanel, __ATOMIC_ACQUIRE);
    unsigned idle = 0;
    if (!panel || !__atomic_compare_exchange_n(&captureState, &idle, 1u, false,
                                               __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return 0;
    if (!captureRGB) captureRGB = static_cast<uint8_t *>(IOMallocData(NX_SHOT_BYTES));
    const bool copied = captureRGB && nx769j_scanout_capture(panel, captureRGB);
    if (copied) ++captureFrames;
    __atomic_store_n(&captureState, copied ? 2u : 0u, __ATOMIC_RELEASE);
    return copied ? 1 : 0;
}

extern "C" const uint8_t *nx769j_shot_result(void) {
    return __atomic_load_n(&captureState, __ATOMIC_ACQUIRE) == 2u ? captureRGB : nullptr;
}

extern "C" void nx769j_shot_release(void) {
    __atomic_store_n(&captureState, 0u, __ATOMIC_RELEASE);
    if (captureRGB) IOFreeData(captureRGB, NX_SHOT_BYTES);
    captureRGB = nullptr;
}

extern "C" unsigned nx769j_shot_state(void) {
    return __atomic_load_n(&captureState, __ATOMIC_ACQUIRE);
}

extern "C" unsigned long long nx769j_shot_frames(void) {
    return __atomic_load_n(&captureFrames, __ATOMIC_ACQUIRE);
}

void stamp(uint64_t &target, uint64_t now) {
    uint64_t zero = 0;
    __atomic_compare_exchange_n(&target, &zero, now, false, __ATOMIC_RELAXED, __ATOMIC_RELAXED);
}

// One display work loop owns these counters. Gaps include idle periods.
struct Timing {
    uint64_t total, peak;
    uint32_t n, over16, over33, over100;
    void add(uint64_t us) {
        total += us;
        if (us > peak) peak = us;
        ++n;
        over16 += us > 16667;
        over33 += us > 33333;
        over100 += us > 100000;
    }
    void report(const char *name) const {
        if (n) printf("NX769J GOP time=%s n=%u avg_us=%llu max_us=%llu over16=%u over33=%u over100=%u\n",
                      name, n, total / n, peak, over16, over33, over100);
    }
};
Timing copyTime, halfCopyTime, gapTime, probeTime;
uint64_t lastCopy;
uint32_t sourceCopies;
uint64_t halfPairs, halfDuplicatePairs, halfScalarPixels;

uint64_t elapsedUs(uint64_t delta) {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(delta, &ns);
    return ns / 1000;
}

bool sample(uint32_t &counter, unsigned interval) {
    uint32_t n = __atomic_add_fetch(&counter, 1, __ATOMIC_RELAXED);
    return n <= 3 || n % interval == 0;
}
uint32_t count(uint32_t &counter) { return __atomic_load_n(&counter, __ATOMIC_RELAXED); }

bool geometry() {
    PE_Video v = {};
    return !PE_current_console(&v) && v.v_display == 1 && v.v_baseAddr == kBase &&
        v.v_width == kWidth && v.v_height == kHeight && v.v_rowBytes == kStride &&
        v.v_depth == 32 && !v.v_rotate;
}

bool property(IORegistryEntry *entry, const char *key, const void *value, unsigned length) {
    auto data = entry ? OSDynamicCast(OSData, entry->getProperty(key)) : nullptr;
    return data && data->getLength() == length && !memcmp(data->getBytesNoCopy(), value, length);
}

bool startDisplay(IOService *display, IOService *nub) {
    // ArmDTPlatform already published this one display-subsystem. Adding a
    // second DT child would make userspace wait for a second framebuffer.
    const char type[] = "display-subsystem", compatible[] = "nx769j,display";
    if (!nub || !property(nub, "device_type", type, sizeof(type)) ||
        !property(nub, "compatible", compatible, sizeof(compatible)) ||
        nub->getProperty(gIODeviceMemoryKey) || !geometry()) {
        printf("NX769J GOP invalid disp0 service=%d geometry=%d\n", nub != nullptr, geometry());
        return false;
    }
    IODeviceMemory *memory = IODeviceMemory::withRange(kBase, kBytes);
    const OSObject *objects[] = { memory };
    OSArray *ranges = memory ? OSArray::withObjects(objects, 1) : nullptr;
    OSSafeReleaseNULL(memory);
    if (!ranges) return false;
    nub->setDeviceMemory(ranges);
    ranges->release();
    SInt32 score = 0;
    bool match = display->probe(nub, &score) == display;
    bool attached = match && display->attach(nub);
    if (attached) owner = display;
    // The single GOP copy surface has no hardware scaler or detached planes.
    // Advertise its limits before IOMobileFramebuffer publishes the service.
    unsigned bgra = 0;
    const unsigned mode = nx769j_scanout_mode();
    if (attached && (mode == 2 || (mode == 0 &&
            PE_parse_boot_argn("fb-bgra", &bgra, sizeof(bgra)) && bgra == 1))) {
        display->setProperty("IOMFBYUVSupportKey", kOSBooleanFalse);
        display->setProperty("IOMFBRGBMultiPlaneSupportKey", kOSBooleanFalse);
        if (!mode) {
            display->setProperty("IOMFBCompressionSupport", 0ULL, 32);
            display->setProperty("IOMFBAsyncRGBCompressionSupport", 0ULL, 32);
        }
    }
    bool started = attached && display->start(nub);
    printf("NX769J GOP disp0 match=%u attach=%u start=%u\n", match, attached, started);
    // registerPowerDriver's initial target does not always reach setPowerState
    // before userspace opens the framebuffer. Finish the transition while the
    // boot thread still owns the live nub and only when the actual state is low.
    unsigned long powerBefore = started ? display->getPowerState() : 0;
    if (started && powerBefore < 1) {
        IOReturn powerStatus = display->setPowerState(1, display);
        unsigned long powerAfter = display->getPowerState();
        printf("NX769J GOP power fallback before=%lu status=0x%x after=%lu\n",
               powerBefore, powerStatus, powerAfter);
    }
    if (!started) {
        if (attached) display->detach(nub);
        owner = nullptr;
        nub->removeProperty(gIODeviceMemoryKey);
    }
    return started;
}
} // namespace

extern "C" {
void native_legacy_display_probe(void) {
    if (attempted) return;
    attempted = true;
    unsigned phase = 0, gpuOffer = 0;
    const unsigned direct = nx769j_scanout_mode();
    PE_parse_boot_argn("offline-legacy-phase", &phase, sizeof(phase));
    PE_parse_boot_argn("fb-gpu", &gpuOffer, sizeof(gpuOffer));
    gpuRequested = gpuOffer == 1;
    if (phase != 4 || (direct && direct != 2) || gpuOffer > 1 || !geometry()) {
        printf("NX769J GOP refused phase=%u direct=%u gpu=%u geometry=%d\n",
               phase, direct, gpuOffer, geometry());
        return;
    }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) { printf("NX769J GOP no metaclass handle\n"); return; }
    native_legacy_display_static_init();
    native_gop_presenter_static_init();
    auto status = OSMetaClass::postModLoad(handle);
    IOService *display = status ? nullptr : native_legacy_display_allocate();
    bool family = display && display->metaCast("IOMobileFramebufferLegacy") && display->metaCast("IOMobileFramebuffer");
    if (family && display->init()) pending = display;
    else OSSafeReleaseNULL(display);
    printf("NX769J GOP meta=0x%x family=%d init=%d\n", (unsigned)status, family, pending != nullptr);
}

void native_legacy_display_late_probe(void) {
    printf("NX769J RAM events status=0x%x\n", (unsigned)nx769j_keystore_publish());
    nx769j_preview_start();
    nx769j_keys_start();
    if (nx769j_camera_late) nx769j_camera_late();
    nx769j_wifi_survey();
    if (nx769j_wifi_late) nx769j_wifi_late();
    printf("NX769J GOP graphics=0x%x pending=%d\n", (unsigned)native_mobile_graphics_load_status, pending != nullptr);
    if (!pending) return;
    IOService *display = pending;
    pending = nullptr;
    int status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOSurface");
    OSDictionary *match = status ? nullptr : IOService::nameMatching("IOCoreSurfaceRoot");
    IOService *root = match ? IOService::waitForMatchingService(match, 5000000000ULL) : nullptr;
    printf("NX769J GOP IOSurface=0x%x root=%u\n", status, root != nullptr);
    IORegistryEntry *entry = root ? IORegistryEntry::fromPath("/arm-io/disp0", gIODTPlane) : nullptr;
    IOService *nub = OSDynamicCast(IOService, entry);
    const bool started = root && nub && startDisplay(display, nub);
    if (!started) display->release();
    if (started && gpuRequested && !presenterAttempted) {
        presenterAttempted = true;
        IOService *presenter = native_gop_presenter_create();
        IOService *home = IOService::getResourceService();
        // Houji sets the source before init; the presenter retains no ownership
        // of the nub and only reads it while start maps the GOP memory.
        if (presenter && home) native_gop_presenter_set_source(presenter, nub);
        bool initialized = presenter && presenter->init();
        bool attached = false;
        bool presenterStarted = false;
        if (initialized && home) {
            attached = presenter->attach(home);
            presenterStarted = attached && presenter->start(home);
        }
        printf("NX769J GOP presenter create=%u init=%u attach=%u start=%u\n",
               presenter != nullptr, initialized, attached, presenterStarted);
        if (presenterStarted) {
            gpuPresenter = presenter;
            // Follow Fuxi's pre-userspace publication window. The SM8650
            // implementation must provide the probe and the actual stage data.
            sheng_gpu_power_probe();
            for (unsigned tick = 0; tick < 32 && !native_gpu_probe_done && native_gpu_metal_stage < 5; ++tick)
                IOSleep(250);
            printf("NX769J Metal stage=%u done=%u\n", native_gpu_metal_stage, native_gpu_probe_done);
        } else {
            if (attached) presenter->detach(home);
            OSSafeReleaseNULL(presenter);
        }
    }
    OSSafeReleaseNULL(entry);
    OSSafeReleaseNULL(root);
    OSSafeReleaseNULL(match);
}

bool native_legacy_gop_mapping_observed(IOService *display, IOMemoryMap *map, uint32_t width, uint32_t height) {
    IORegistryEntry *chosen = IORegistryEntry::fromPath("/chosen", gIODTPlane);
    const uint32_t scale = 3, rotate = 0;
    bool ok = display == owner && map && map->getVirtualAddress() && map->getPhysicalAddress() == kBase &&
        map->getLength() == kBytes && width == kWidth && height == kHeight && geometry() &&
        property(chosen, "display-scale", &scale, sizeof(scale)) && property(chosen, "display-rotation", &rotate, sizeof(rotate));
    OSSafeReleaseNULL(chosen);
    pixels = ok ? reinterpret_cast<const volatile uint32_t *>(map->getVirtualAddress()) : nullptr;
    // Houji's primary GOP path never reads MDSS. Keep DPU/AHB qualification
    // behind the explicit direct-scanout opt-in; the controlled GPU handoff
    // below this mapping still uses the firmware framebuffer and CPU fallback.
    const unsigned directMode = nx769j_scanout_mode();
    static bool checked;
    if (ok && !checked) {
        checked = true;
        if (!directMode) nx769j_shot_arm(display);
        if (directMode == 2 && nx769j_dpu_qualify_probe()) {
            // The paired Magic9 command-mode path already owns a contiguous
            // splash reservation. Keep its firmware mapping across mode changes.
            if (nx769j_dpu_pipe_mask() == 3) {
                if(!nx769j_paired_refresh_start())return false;
                if (native_legacy_refresh_hz()==120 || nx769j_manual_refresh_ready()) {
                    nx769j_display_dpu_start();
                    if (__atomic_load_n(&nx769j_display_dpu_state,__ATOMIC_ACQUIRE)>>31)
                        nx769j_dpu10_backend_probe();
                }
            }
            else printf("NX769J DPU: dual VIG required for direct scanout\n");
        }
    }
    printf("NX769J GOP mapping=%u %ux%u row=%u bytes=%llu scale=%u\n", ok, width, height, kStride, kBytes, scale);
    return ok;
}
void native_legacy_registration_observed(IOService *display) {
    auto layers = OSDynamicCast(OSDictionary, display->getProperty("IOMFBNumLayers"));
    auto max = layers ? OSDynamicCast(OSNumber, layers->getObject("MaxNumLayers")) : nullptr;
    printf("NX769J GOP registered=%u layers=%u disableFlip=%u yuv=%u multiRGB=%u\n",
           display == owner, max ? max->unsigned32BitValue() : 0u,
           display->getProperty("IOMFBDisableFlip") == kOSBooleanTrue,
           display->getProperty("IOMFBYUVSupportKey") == kOSBooleanTrue,
           display->getProperty("IOMFBRGBMultiPlaneSupportKey") == kOSBooleanTrue);
}
void native_legacy_pm_observed(unsigned stage, IOReturn status, unsigned long ordinal) {
    printf("NX769J GOP pm=%u status=0x%x state=%lu\n", stage, status, ordinal);
}
void native_legacy_client_enter(task_t, uint32_t) {
    if (__atomic_add_fetch(&clientEntries, 1, __ATOMIC_RELAXED) == 1) stamp(firstOpen, mach_absolute_time());
}
void native_legacy_client_observed(IOReturn status, IOUserClient *client) {
    if (client && !status && !__atomic_load_n(&firstClient, __ATOMIC_RELAXED)) stamp(firstClient, mach_absolute_time());
    if (sample(clients, 64)) printf("NX769J GOP client pid=%d status=0x%x open=%u\n", proc_selfpid(), status, client != nullptr);
}
void native_legacy_swap_validation_observed(bool ok, unsigned reason, const void *, const void *surface) {
    if (!sample(ok ? accepted : rejected, 600)) return;
    if (ok && count(accepted) <= 3) stamp(firstValidation, mach_absolute_time());
    printf("NX769J GOP swap valid=%u reason=%u\n", ok, reason);
    if (ok && !reason && surface) {
        // The family has just validated this live IOSurface. Never retain it.
        auto object = static_cast<OSObject *>(const_cast<void *>(surface));
        printf("NX769J GOP source format=0x%x planes=%u stride=%llu\n", native_legacy_surface_format(object),
            native_legacy_surface_planes(object), native_legacy_surface_stride(object));
    }
}
uint32_t nx769j_gop_copy_number(void) { return count(copies); }
// Sample from the touch worker without waiting on the compositor or DPU.
// Each field is an independent cumulative counter, not a surface identity.
void nx769j_motion_snapshot(uint32_t *values) {
    values[0] = count(accepted);
    values[1] = count(retired);
    values[2] = count(copies);
    values[3] = count(blanks);
}
extern "C" void nx769j_compositor_status(void);
void nx769j_preview_status(void) {
    nx769j_compositor_status();
    // The worker samples the Adreno timeline and the presenter independently.
    // A busy submit lock is an unknown sample. Never poll or wait on the display loop.
    uint32_t issued = 0, done = 0, detail[3] = {};
    bool known = native_adreno_fences_detail(&issued, &done, detail);
    printf("NX769J Adreno known=%u state=%u issued=%u retired=%u rb0=%u rb1=%u calls=%u rejects=%u wptr=%u retry=%u dropped=%u\n",
           (unsigned)known, detail[2], issued, done, detail[0], detail[1],
           native_adreno_submit_count(), native_adreno_submit_rejection_count,
           native_adreno_wptr_fence[0], native_adreno_wptr_fence[2], native_adreno_wptr_fence[3]);
    printf("NX769J presenter waits=%llu offers=%llu completions=%llu failures=%llu abandoned=%llu\n",
           native_gop_wait_stats[0], native_gop_gpu_offers, native_gop_gpu_completions,
           native_gop_gpu_failures, native_gop_gpu_abandoned);
    printf("NX769J QUEUE stage=%u accepted=%u retired=%u prepares=%u\n",
           __atomic_load_n(&swapStage,__ATOMIC_RELAXED),count(accepted),count(retired),count(prepares));
    auto waitStat = [](unsigned i) { return __atomic_load_n(&native_adreno_scanout_waits[i], __ATOMIC_RELAXED); };
    printf("NX769J pacing swap_timeout=%llu fence_wait=%u wake=%u timeout=%u max_us=%u pending=%u\n",
           (unsigned long long)__atomic_load_n(&native_legacy_swap_timeouts, __ATOMIC_RELAXED),
           waitStat(0), waitStat(1), waitStat(2), waitStat(3), waitStat(4));
    printf("NX769J GOP totals swaps=%u refused=%u copies=%u retired=%u blanks=%u errors=%u\n",
        count(accepted), count(rejected), count(copies), count(retired), count(blanks), count(errors));
    printf("NX769J GOP cadence armed=%u sent=%u idle=%u late=%u start=%u attrs=%u opens=%u prepares=%u\n",
           count(vsyncEvents[0]), count(vsyncEvents[1]), count(vsyncEvents[2]), count(vsyncEvents[3]),
           count(vsyncEvents[4]), count(vsyncEvents[5]), count(clientEntries), count(prepares));
    auto us = [](uint64_t &t) { return elapsedUs(__atomic_load_n(&t, __ATOMIC_RELAXED)); };
    printf("NX769J GOP first_us enter=%llu open=%llu valid=%llu prepare=%llu copy=%llu retire=%llu\n",
           us(firstOpen), us(firstClient), us(firstValidation), us(firstPrepare), us(firstCopy), us(firstRetire));
    Nx769jVmReport::Snapshot vm = {
        vm_page_pages, vm_page_free_count, vm_page_active_count, vm_page_inactive_count,
        vm_page_wire_count, vm_page_speculative_count, nx769j_vm_purgeable_pages(),
        memorystatus_available_pages, max_mem, uint64_t(PAGE_SIZE), elapsedUs(mach_absolute_time())
    };
    char vmLine[384];
    if (Nx769jVmReport::format(vmLine, sizeof(vmLine), vm) > 0) printf("%s\n", vmLine);
    // The preview worker samples counters outside the copy and I/O callbacks.
    if (__atomic_load_n(&native_ufs_blocks_published, __ATOMIC_ACQUIRE) < 2) return;
    uint32_t slots, peak;
    uint64_t waits;
    native_ufs_slot_stats(&slots, &peak, &waits);
    char stats[1024];
    native_ufs_stats_text(stats, sizeof(stats));
    printf("NX769J UFS sample_us=%llu copies=%u slots=%u peak=%u waits=%llu irq=%u list=%u "
           "read_us=%llu verify_us=%llu failures=%llu integrity=%u\n",
           vm.sampleUs, count(copies), slots, peak, waits, native_ufs_irq_mode, native_ufs_list_mode,
           elapsedUs(__atomic_load_n(&native_ufs_read_ticks, __ATOMIC_RELAXED)),
           elapsedUs(__atomic_load_n(&native_ufs_verify_ticks, __ATOMIC_RELAXED)),
           __atomic_load_n(&native_ufs_block_failures, __ATOMIC_RELAXED),
           __atomic_load_n(&native_ufs_integrity_failures, __ATOMIC_RELAXED));
    printf("NX769J %s\n", stats);
}
void native_legacy_surface_rejected(uint64_t w, uint64_t h, uint32_t format, uint32_t planes,
                                    uint64_t stride, uint64_t allocation, uint64_t length) {
    if (count(rejected) < 3) printf("NX769J GOP refused surface %llux%llu fmt=0x%x planes=%u stride=%llu alloc=%llu len=%llu\n",
        w, h, format, planes, stride, allocation, length);
}
// CPU copy only. No firmware progress animation owns the buffer at this phase.
bool native_legacy_prepare_scanout(void) {
    if (!owner) return false;
    if (__atomic_add_fetch(&prepares, 1, __ATOMIC_RELAXED) == 1) stamp(firstPrepare, mach_absolute_time());
    nx769j_panel_prepare();
    return true;
}
// Full BGRA uses a private row copy after releasing the GPU issuer.
// Unknown layouts still use the finished GOP image.
bool nx769j_half_copy_convert(volatile void *dst, uint64_t dstLength, uint64_t dstStride,
                              const void *src, uint64_t srcLength, uint64_t srcStride,
                              uint32_t width, uint32_t height, const uint8_t *table) {
    Nx769jHalfCopy::Stats stats = {};
    const bool ok = Nx769jHalfCopy::convert(dst, dstLength, dstStride, src, srcLength, srcStride,
                                           width, height, table, &stats);
    if (ok) {
        __atomic_add_fetch(&halfPairs, stats.pairs, __ATOMIC_RELAXED);
        __atomic_add_fetch(&halfDuplicatePairs, stats.duplicatePairs, __ATOMIC_RELAXED);
        __atomic_add_fetch(&halfScalarPixels, stats.scalarPixels, __ATOMIC_RELAXED);
    }
    return ok;
}
void nx769j_bgra_copy_observed(uint64_t delta, uint64_t bytes, const uint32_t *src, uint64_t length,
                               uint64_t stride, uint64_t w, uint64_t h, uint32_t format, uint32_t planes) {
    const uint64_t now = mach_absolute_time();
    const bool report = sample(copies, 120);
    if (report) stamp(firstCopy, now);
    const uint32_t copy = count(copies);
    bool cached = src && !(reinterpret_cast<uintptr_t>(src) & 3) && format == 0x42475241 && !planes &&
                  w == kWidth && h == kHeight && stride >= kStride && !(stride & 3) &&
                  stride <= UINT32_MAX / kHeight && stride * (kHeight - 1) + kStride <= length;
    if (cached) ++sourceCopies;
    bool logo = owner && pixels && bytes && nx769j_preview_copy(cached ? src : pixels, kWidth, kHeight,
                                                               copy, cached ? uint32_t(stride / 4) : kWidth);
    if (owner && pixels && bytes) nx769j_panel_complete(logo, copy);
    probeTime.add(elapsedUs(mach_absolute_time() - now));
    if (lastCopy) gapTime.add(elapsedUs(now - lastCopy));
    lastCopy = now;
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    if (hz && delta <= UINT64_MAX / 1000000) copyTime.add(delta * 1000000 / hz);
    if (report) {
        if(delta) printf("NX769J GOP cpu-copy=%u bytes=%llu cached=%u\n", copy, bytes, sourceCopies);
        else printf("NX769J GOP direct-frame=%u bytes=%llu\n", copy, bytes);
        copyTime.report("copy");
        gapTime.report("gap");
        probeTime.report("probe");
    }
}
void nx769j_half_staged(uint64_t delta, uint64_t bytes, const uint32_t *staged);
void nx769j_half_staged(uint64_t delta, uint64_t bytes, const uint32_t *staged) {
    const uint64_t now = mach_absolute_time();
    const bool report = sample(copies, 120);
    if (report) stamp(firstCopy, now);
    const uint32_t copy = count(copies);
    const volatile uint32_t *frame = staged ? staged : pixels;
    const bool logo = owner && frame && bytes && nx769j_preview_copy(frame, kWidth, kHeight, copy, kWidth);
    if (owner && frame && bytes) nx769j_panel_complete(logo, copy);
    probeTime.add(elapsedUs(mach_absolute_time() - now));
    if (lastCopy) gapTime.add(elapsedUs(now - lastCopy));
    lastCopy = now;
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    if (hz && delta <= UINT64_MAX / 1000000) halfCopyTime.add(delta * 1000000 / hz);
    if (report) {
        printf("NX769J GOP cpu-copy=%u bytes=%llu half=1 staged=%u\n", copy, bytes, staged != nullptr);
        printf("NX769J GOP half pairs=%llu duplicate=%llu scalar=%llu\n",
               __atomic_load_n(&halfPairs, __ATOMIC_RELAXED),
               __atomic_load_n(&halfDuplicatePairs, __ATOMIC_RELAXED),
               __atomic_load_n(&halfScalarPixels, __ATOMIC_RELAXED));
        halfCopyTime.report("half");
        gapTime.report("gap");
        probeTime.report("probe");
    }
}
void nx769j_half_copy_observed(uint64_t delta, uint64_t bytes) {
    nx769j_half_staged(delta, bytes, nullptr);
}
void native_legacy_copy_timing_observed(uint64_t delta, uint64_t bytes) {
    nx769j_bgra_copy_observed(delta, bytes, nullptr, 0, 0, 0, 0, 0, 0);
}
void native_legacy_transfer_observed(IOReturn status, const void *, uint64_t bytes) {
    // A failed transfer does not transfer console ownership. Leave painting
    // suspended until a completed copy identifies the visible surface.
    if (status && sample(errors, 100)) printf("NX769J GOP transfer failure=0x%x bytes=%llu\n", status, bytes);
}
void native_legacy_retirement_observed(IOService *display) {
    if (owner != display || !sample(retired, 300)) return;
    stamp(firstRetire, mach_absolute_time());
    printf("NX769J GOP retired=%u copies=%u blanks=%u errors=%u\n", count(retired), count(copies), count(blanks), count(errors));
}
void native_legacy_frame_observed(unsigned kind, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t) {
    if (kind == 1) {
        const uint32_t copy = count(copies);
        nx769j_preview_blank(__atomic_add_fetch(&blanks, 1, __ATOMIC_RELAXED), copy);
        // A blank is not a content frame. Wait for a completed surface.
    }
}
volatile uint32_t nx769j_black_frames;
void native_legacy_frame_colors_observed(const uint32_t *colors, const uint64_t *counts, uint64_t other) {
    if (colors && counts && !other && colors[0]==0xff000000u && counts[0]==uint64_t(kWidth)*kHeight)
        __atomic_fetch_add(&nx769j_black_frames,1u,__ATOMIC_RELAXED);
}
void native_legacy_swap_stage(unsigned stage) {
    __atomic_store_n(&swapStage,stage,__ATOMIC_RELAXED);
}
void native_legacy_vsync_observed(unsigned event, unsigned hz) {
    if (event < 6) __atomic_add_fetch(&vsyncEvents[event], 1, __ATOMIC_RELAXED);
    if (event == 4 || (event == 1 && sample(ticks, 3600))) printf("NX769J GOP vsync event=%u hz=%u\n", event, hz);
}
__attribute__((noreturn)) void native_legacy_backend_guard(unsigned slot, void *, void *caller) {
    panic("NX769J GOP unsupported slot=%u caller=%p copies=%u retired=%u", slot, caller, count(copies), count(retired));
}

// The static kernel linker requires definitions for the component's optional
// weak imports. Report unavailable, never a completed fence or a mapped page.
bool native_legacy_gpu_offer(void *display, IOMemoryDescriptor *memory, uint64_t stride,
                             uint32_t width, uint32_t height, uint32_t format) {
    // Keep boot copies on the classified path. A completed asynchronous
    // GPU offer releases its map before finishGpuSwap and provides no
    // pixels to the boot classifier. An early retirement is not a frame.
    return gpuPresenter && __atomic_load_n(&nx769j_console_cdc_only, __ATOMIC_ACQUIRE) &&
        native_gop_gpu_offer(gpuPresenter, display, memory, stride, width, height, format);
}
volatile uint32_t nx769j_gpu_fallback_count;
void native_legacy_gpu_fallback_observed(int) {
    __atomic_fetch_add(&nx769j_gpu_fallback_count,1u,__ATOMIC_RELAXED);
}


}
