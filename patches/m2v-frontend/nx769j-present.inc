// NX769J R49. The board's 0x7001 maps normal shared RAM. Neither the physical
// scanout nor a DPU slot is writable through this client.
#include <mach/mach.h>
#include <cmath>
#include <time.h>
#ifndef NX769J_PRESENT_VERSION
#define NX769J_PRESENT_VERSION 51
#endif
#include "GpuScanoutPresenter.h"

extern "C" void NBWaitInFlight(uint64_t);
extern "C" void NBTraceSwap(uint64_t, uint64_t, uint64_t, uint32_t, uint32_t);

namespace nxpresent {
constexpr uint32_t kNotReady = 0xe00002d8, kTimeout = 0xe00002d6;
constexpr uint64_t kPage = 4096, kWidth = 1116, kHeight = 2480, kStride = kWidth * 4;
constexpr uint64_t kBytes = kStride * kHeight;
constexpr uint64_t rounded(uint64_t bytes) { return (bytes + kPage - 1) & ~(kPage - 1); }
struct Staging { uint64_t address, bytes; };
static_assert(sizeof(Staging) == 16 && sizeof(NGPSwap) == 48 && sizeof(NGPComplete) == 16);

static uint64_t nowUs() { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1000; }

// NGPComplete.reserved stays zero for control reports. The upper half measures
// wall time inside commit + wait (including host scheduling), not GPU cycles.
static constexpr uint32_t us16(uint64_t us) {
#if NX769J_PRESENT_VERSION >= 51
    us = us / 10 + (us % 10 >= 5);
#endif
    return us > UINT16_MAX ? UINT16_MAX : (uint32_t)us;
}
static constexpr uint32_t phaseTimes(uint64_t begin, uint64_t commit, uint64_t wait, uint64_t end) {
    if (!commit || !wait || commit < begin || wait < commit || end < wait)
        return us16(end >= begin ? end - begin : 0);
    return us16(commit - begin) | (us16(wait - commit) << 16);
}
#if NX769J_PRESENT_VERSION >= 51
struct GpuReport { uint64_t sequence; uint32_t gpuUs, valid; };
static_assert(sizeof(GpuReport) == 16);
static_assert(phaseTimes(100, 110, 160, 170) == 0x00050001u);
static_assert(phaseTimes(100, 0, 0, 170) == 7);
static_assert(phaseTimes(100, 70100, 140100, 140101) == 0x1b581b58u);
static_assert(phaseTimes(100, 700100, 1400100, 1400101) == UINT32_MAX);
#else
static_assert(phaseTimes(100, 110, 160, 170) == 0x0032000au);
static_assert(phaseTimes(100, 0, 0, 170) == 70);
static_assert(phaseTimes(100, 70100, 140100, 140101) == UINT32_MAX);
#endif

// Keep WAIT_SWAP off the command queue and Turnip's GPU connection.
struct Channel {
    using Open = int (*)(unsigned, unsigned, uint32_t, unsigned *);
    using Close = int (*)(unsigned);
    using Call = int (*)(unsigned, uint32_t, const void *, size_t, void *, size_t *);
    void *io = nullptr;
    Close close = nullptr;
    Call call = nullptr;
    unsigned connection = 0;
    uint32_t selector = 0;
    ~Channel() {
        if (connection && close) close(connection);
        if (io) dlclose(io);
    }
    uint32_t invoke(uint32_t method, const void *input, size_t size, void *out, size_t length) {
        struct Packet { uint32_t magic, method; uint64_t body[2]; };
        Packet packet = {0x4e544e4c, method, {}};
        if (size > sizeof(packet.body)) return 0xe00002c2;
        if (size) memcpy(packet.body, input, size);
        size_t actual = length;
        uint32_t result = call(connection, selector, &packet, 8 + size, out, length ? &actual : nullptr);
        return result || actual == length ? result : 0xe00002c2;
    }
    bool connect(unsigned service) {
        io = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW | RTLD_LOCAL);
        if (!io) return false;
        auto open = (Open)dlsym(io, "IOServiceOpen");
        close = (Close)dlsym(io, "IOServiceClose");
        call = (Call)dlsym(io, "IOConnectCallStructMethod");
        if (!open || !close || !call) return false;
        uint32_t status = open(service, mach_task_self(), 0x4148, &connection);
        if (status) {
            NSLog(@"NX769J M2VPRESENT handoff open failed=%x", status);
            connection = 0;
            status = open(service, mach_task_self(), 0x4147, &connection);
        }
        if (status || !connection) return false;
        // Same ABI discovery as Turnip's dw_probe_selector. Only query the
        // driver's side-effect-free probe before selecting its message port.
        for (selector = 0; selector < 256; ++selector)
            if (!invoke(0xffffffff, nullptr, 0, nullptr, 0)) return true;
        return false;
    }
    uint32_t startCall(uint32_t method, void *out, size_t length) {
        for (unsigned attempt = 0; attempt < 100; ++attempt) {
            uint32_t status = invoke(method, nullptr, 0, out, length);
            if (status != kNotReady) return status;
            usleep(100000);
        }
        return kTimeout;
    }
    uint32_t complete(uint64_t sequence, uint32_t status, uint32_t timing = 0) {
        NGPComplete done = {sequence, status, timing};
        return invoke(0x7003, &done, sizeof(done), nullptr, 0);
    }
    void fail(uint32_t stage, uint32_t detail) {
        const uint32_t result = complete(0, stage);
        NSLog(@"NX769J M2VPRESENT init error stage=%u detail=%x report=%x", stage, detail, result);
    }
};

static bool validMode(const NGPMode &mode) {
    return mode.version == NGP_VERSION && mode.format == NGP_BGRX8888 &&
           mode.width == kWidth && mode.height == kHeight && mode.stride == kStride &&
           mode.bytes == kBytes && getpagesize() == kPage;
}

static bool validMapping(const Staging &out) {
    return out.address && !(out.address & (kPage - 1)) && out.bytes == rounded(kBytes) &&
           out.address <= UINTPTR_MAX - out.bytes;
}

static bool validFrame(const NGPSwap &s, const Staging &out) {
    if (!s.sequence || !s.address || (s.address & (kPage - 1)) ||
        s.width != kWidth || s.height != kHeight || (s.stride & 3) ||
        s.stride > 16384 || s.bytes > 64 * 1024 * 1024 ||
        s.address > UINTPTR_MAX - rounded(s.bytes)) return false;
    if (s.format != NGP_BGRX8888 && s.format != NGP_RGBA16F_LINEAR &&
        s.format != NGP_RGBA16F_ENCODED) return false;
    const uint64_t row = s.format == NGP_BGRX8888 ? kStride : 2 * kStride;
    return s.stride >= row && s.bytes >= (kHeight - 1) * s.stride + row &&
           (s.address + rounded(s.bytes) <= out.address || out.address + out.bytes <= s.address);
}

static void serve(Channel &c, id<MTLDevice> device) {
    NGPMode mode = {};
    uint32_t status = c.startCall(0x7000, &mode, sizeof(mode));
    if (status) return c.fail(status == kTimeout ? 16 : 1, status);
    if (!validMode(mode)) return c.fail(2, mode.format);
    Staging out = {};
    status = c.startCall(0x7001, &out, sizeof(out));
    if (status) return c.fail(status == kTimeout ? 16 : 3, status);
    if (!validMapping(out)) return c.fail(4, (uint32_t)out.bytes);
    gpupresent::Presenter presenter(device, {(void *)(uintptr_t)out.address, (size_t)out.bytes,
                                             kStride, kWidth, kHeight});
    status = presenter.warmup();
    if (status) return c.fail(status, 0);
    NSLog(@"NX769J M2VPRESENT ready selector=%u bytes=%llu warmup=ok", c.selector, out.bytes);
    unsigned frames = 0;
    for (;;) @autoreleasepool {
        const NGPWait wait = {500};
        NGPSwap s = {};
        status = c.invoke(0x7002, &wait, sizeof(wait), &s, sizeof(s));
        if (status == kTimeout) continue; // Idle or display asleep.
        if (status) return c.fail(11, status);
        const uint64_t began = nowUs();
        presenter.beforeCommitUs = presenter.afterWaitUs = 0;
#if NX769J_PRESENT_VERSION >= 51
        presenter.gpuUs = 0;
        presenter.gpuValid = 3;
#endif
        uint32_t result = 12;
        @try {
            if (validFrame(s, out)) {
                NBWaitInFlight(began);
                auto delivered = presenter.present({(const void *)(uintptr_t)s.address, (size_t)rounded(s.bytes),
                    (size_t)s.stride, s.width, s.height, s.reserved, s.format});
                if (delivered == gpupresent::kOk) result = 0;
                else if (delivered == gpupresent::kNoResource) result = 13;
                else if (delivered == gpupresent::kGpuFailed) result = 14;
            }
        } @catch (NSException *exception) {
            result = 15;
        }
        // Presenter waits for GPU retirement. Never signal success based on a
        // scheduled callback or reuse the staging page before kernel completion.
        const uint64_t copied = nowUs();
#if NX769J_PRESENT_VERSION == 49
        const uint32_t timing = 0;
#else
        const uint32_t timing = phaseTimes(began, presenter.beforeCommitUs, presenter.afterWaitUs, copied);
#endif
#if NX769J_PRESENT_VERSION >= 51
        // A single best-effort message per delivered sequence. No retry, and
        // never signal presentation failure on account of telemetry.
        const GpuReport report = {s.sequence, result ? 0u : presenter.gpuUs, result ? 3u : presenter.gpuValid};
        const uint32_t diagnostic = c.invoke(0x7001, &report, sizeof(report), nullptr, 0);
#endif
        status = c.complete(s.sequence, result, timing);
        NBTraceSwap(began, copied, nowUs(), (uint32_t)s.sequence, result);
        ++frames;
        if (status || result || frames == 1 || !(frames % 240))
#if NX769J_PRESENT_VERSION >= 51
            NSLog(@"NX769J M2VPRESENT frames=%u seq=%llu fmt=%u us=%llu pre_10us=%u commit_wait_10us=%u gpu_us=%u valid=%u diag=%x stage=%u status=%x",
                  frames, s.sequence, s.format, copied - began, timing & 0xffffu, timing >> 16,
                  report.gpuUs, report.valid, diagnostic, result, status);
#elif NX769J_PRESENT_VERSION == 50
            NSLog(@"NX769J M2VPRESENT frames=%u seq=%llu fmt=%u us=%llu pre_us=%u commit_wait_us=%u stage=%u status=%x",
                  frames, s.sequence, s.format, copied - began, timing & 0xffffu, timing >> 16, result, status);
#else
            NSLog(@"NX769J M2VPRESENT frames=%u seq=%llu fmt=%u us=%llu stage=%u status=%x",
                  frames, s.sequence, s.format, copied - began, result, status);
#endif
        if (status) return c.fail(17, status);
        if (result) return;
    }
}

static void start(id<MTLDevice> device, const char *path, unsigned service) {
    if (!device || !service || strcmp(path, "/usr/libexec/backboardd")) return;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSThread *worker = [[NSThread alloc] initWithBlock:^{
            @autoreleasepool {
                Channel c;
                if (!c.connect(service)) {
                    NSLog(@"NX769J M2VPRESENT connection unavailable");
                    return;
                }
                @try { serve(c, device); }
                @catch (NSException *exception) { c.fail(15, 0); }
            }
        }];
        worker.name = @"NX769J GPU presenter";
        worker.stackSize = 2u * 1024 * 1024;
#if NX769J_PRESENT_VERSION >= 52
        // This thread directly gates the DPU latch after each conversion.
        worker.qualityOfService = NSQualityOfServiceUserInteractive;
#else
        worker.qualityOfService = NSQualityOfServiceUserInitiated;
#endif
        [worker start];
    });
}
} // namespace nxpresent
