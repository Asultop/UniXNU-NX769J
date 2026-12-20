// R48 diagnostic only. This measures synchronous offscreen clear/store throughput.
// It does not use IOSurface, the compositor's queue, or a display swap.
namespace nxbench {
constexpr NSUInteger width = 1116, height = 2480;
constexpr unsigned batches = 3, perBatch = 24;
constexpr uint64_t budgetUs = 2500000, waitUs = 500000;

static uint64_t nowUs() {
    return clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) / 1000;
}

static unsigned long long rate(unsigned frames, uint64_t us) {
    return us ? frames * 1000000000ULL / us : 0;
}

static bool sample(id<MTLTexture> target, const char *format, unsigned frame, bool last) {
    const bool blue = frame & 1;
    const bool half = target.pixelFormat == MTLPixelFormatRGBA16Float;
    // IEEE-754 half 1.0 is 0x3c00. BGRA memory orders blue before red.
    const uint64_t expected = !frame ? (half ? 0x3c0000003c000000ULL : 0xff00ff00ULL) : half
        ? (blue ? 0x3c003c0000000000ULL : 0x3c00000000003c00ULL)
        : (blue ? 0xff0000ffULL : 0xffff0000ULL);
    uint64_t got = 0;
    const auto region = MTLRegionMake2D(last ? width - 1 : 0, last ? height - 1 : 0, 1, 1);
    [target getBytes:&got bytesPerRow:half ? 8 : 4 fromRegion:region mipmapLevel:0];
    consoleLog("NX769J M2VBENCH event=sample pid=%d format=%s frame=%u edge=%s got=%016llx expected=%016llx ok=%d\n",
               getpid(), format, frame, last ? "last" : "first",
               (unsigned long long)got, (unsigned long long)expected, got == expected);
    return got == expected;
}

static const char *draw(id<MTLCommandQueue> queue, id<MTLTexture> target, unsigned frame, uint64_t deadline) {
    @autoreleasepool {
        id<MTLCommandBuffer> cb = [queue commandBuffer];
        if (!cb) return "command-buffer";
        MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
        MTLRenderPassColorAttachmentDescriptor *attachment = pass.colorAttachments[0];
        attachment.texture = target;
        attachment.loadAction = MTLLoadActionClear;
        attachment.storeAction = MTLStoreActionStore;
        attachment.clearColor = !frame ? MTLClearColorMake(0, 1, 0, 1) :
            (frame & 1) ? MTLClearColorMake(0, 0, 1, 1) : MTLClearColorMake(1, 0, 0, 1);
        id<MTLRenderCommandEncoder> encoder = [cb renderCommandEncoderWithDescriptor:pass];
        if (!encoder) return "encoder";
        [encoder endEncoding];
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        if (!done) return "semaphore";
        [cb addCompletedHandler:^(id<MTLCommandBuffer>) { dispatch_semaphore_signal(done); }];
        [cb commit];
        const uint64_t now = nowUs();
        const uint64_t remaining = deadline > now ? deadline - now : 0;
        const uint64_t wait = remaining < waitUs ? remaining : waitUs;
        if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, wait * 1000))) return "timeout";
        return cb.status == MTLCommandBufferStatusCompleted ? nullptr : "gpu-status";
    }
}

static bool run(id<MTLDevice> device, MTLPixelFormat pixel, const char *format) {
    @autoreleasepool {
        const uint64_t deadline = nowUs() + budgetUs;
        MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:pixel
                                      width:width height:height mipmapped:NO];
        d.storageMode = MTLStorageModeShared;
        d.usage = MTLTextureUsageRenderTarget;
        id<MTLTexture> target = [device newTextureWithDescriptor:d];
        id<MTLCommandQueue> queue = [device newCommandQueue];
        unsigned frames = 0;
        uint64_t total = 0;
        bool firstOK = false, lastOK = false;
        const char *error = !target ? "texture" : !queue ? "queue" : nullptr;
        // Warm up on frame 0. Sample its first pixel before measuring frame 1.
        if (!error) error = draw(queue, target, 0, deadline);
        if (!error) {
            firstOK = sample(target, format, 0, false);
            if (!firstOK) error = "first-pixel";
        }
        for (unsigned batch = 1; batch <= batches && !error; ++batch) {
            const uint64_t begin = nowUs();
            unsigned count = 0;
            while (count < perBatch) {
                if (nowUs() >= deadline) { error = "budget"; break; }
                error = draw(queue, target, frames + 1, deadline);
                if (error) break;
                ++frames;
                ++count;
            }
            const uint64_t elapsed = nowUs() - begin;
            total += elapsed;
            consoleLog("NX769J M2VBENCH event=batch pid=%d format=%s batch=%u frames=%u elapsed_us=%llu fps_milli=%llu ok=%d\n",
                       getpid(), format, batch, count, (unsigned long long)elapsed, rate(count, elapsed), !error);
        }
        if (frames && (!error || !strcmp(error, "budget"))) {
            lastOK = sample(target, format, frames, true);
            if (!lastOK) error = "last-pixel";
        }
        bool ok = !error && firstOK && lastOK && frames == batches * perBatch && total;
        consoleLog("NX769J M2VBENCH event=result pid=%d format=%s frames=%u elapsed_us=%llu fps_milli=%llu first_ok=%d last_ok=%d ok=%d reason=%s\n",
                   getpid(), format, frames, (unsigned long long)total, rate(frames, total),
                   firstOK, lastOK, ok, error ?: "none");
        return ok;
    }
}

static void schedule(id<MTLDevice> device, const char *path) {
    if (!device || strcmp(path, "/System/Library/CoreServices/SpringBoard.app/SpringBoard")) return;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC),
                       dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            @autoreleasepool {
                consoleLog("NX769J M2VBENCH event=start pid=%d width=1116 height=2480 offscreen=1\n", getpid());
                @try {
                    const bool a = run(device, MTLPixelFormatBGRA8Unorm, "BGRA8Unorm");
                    const bool b = run(device, MTLPixelFormatRGBA16Float, "RGBA16Float");
                    consoleLog("NX769J M2VBENCH event=done pid=%d ok=%d\n", getpid(), a && b);
                } @catch (NSException *exception) {
                    consoleLog("NX769J M2VBENCH event=error pid=%d reason=%s ok=0\n",
                               getpid(), exception.name.UTF8String ?: "exception");
                }
            }
        });
        consoleLog("NX769J M2VBENCH event=queued pid=%d delay_s=20\n", getpid());
    });
}
} // namespace nxbench
