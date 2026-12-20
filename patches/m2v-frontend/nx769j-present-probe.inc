// This presenter has one owner. Reset both stamps before each offered frame.
    uint64_t beforeCommitUs = 0, afterWaitUs = 0;
#if NX769J_PRESENT_VERSION == 51
    // Query only completed command buffers. A missing pair must never become
    // a host-time approximation. In particular, the runtime can return a
    // single identical timestamp for an untimed command buffer.
    uint32_t gpuUs = 0, gpuValid = 3;
    void captureGpuTime(id<MTLCommandBuffer> commands) {
        @try {
            if (!commands || commands.status != MTLCommandBufferStatusCompleted) return;
            if (![commands respondsToSelector:@selector(GPUStartTime)] ||
                ![commands respondsToSelector:@selector(GPUEndTime)]) {
                gpuValid = 2;
                return;
            }
            const double start = commands.GPUStartTime;
            const double end = commands.GPUEndTime;
            if (!std::isfinite(start) || !std::isfinite(end) || start < 0 || end < start) {
                gpuValid = 4;
                return;
            }
            if (start == 0 || end == start) return;
            const double us = (end - start) * 1000000.0;
            if (us < 0.5 || us > UINT32_MAX || afterWaitUs < beforeCommitUs ||
                us > double(afterWaitUs - beforeCommitUs) + 2.0) {
                gpuValid = 4;
                return;
            }
            gpuUs = (uint32_t)(us + 0.5);
            gpuValid = 1;
        } @catch (NSException *exception) {
            gpuValid = 4;
        }
    }
#endif

// Inside gpupresent::Presenter. Compile the real pipeline and validate an 8-row
// rectangle in the unshown staging allocation before accepting the first swap.
    uint32_t warmup() {
        if (!queue_) return 5;
        if (!ready()) return 6;
        if (!pipeline(convert_, convertFailed_, @"scanout_convert") || !table(true) || !table(false))
            return 7;
        void *memory = nullptr;
        const size_t page = getpagesize();
        if (posix_memalign(&memory, page, page) != 0) return 8;
        auto *words = static_cast<uint64_t *>(memory);
        memset(words, 0, page);
        words[0] = 0x3c00;                         // red
        words[7 * 16 + 15] = 0x3c0000000000ULL;  // blue
        __attribute__((objc_precise_lifetime)) id<MTLBuffer> src =
            [device_ newBufferWithBytesNoCopy:memory length:page options:MTLResourceStorageModeShared
                deallocator:^(void *p, NSUInteger) { free(p); }];
        if (!src) { free(memory); return 8; }
        id<MTLCommandBuffer> commands = [queue_ commandBuffer];
        id<MTLComputeCommandEncoder> encoder = [commands computeCommandEncoder];
        if (!encoder) return 9;
        const uint32_t params[4] = {16, 8, 32, (uint32_t)(scanout_.stride / 4)};
        [encoder setComputePipelineState:convert_];
        [encoder setBuffer:src offset:0 atIndex:0];
        [encoder setBuffer:target_ offset:0 atIndex:1];
        [encoder setBuffer:tables_[1] offset:0 atIndex:2];
        [encoder setBytes:params length:sizeof params atIndex:3];
        [encoder dispatchThreadgroups:MTLSizeMake(1, 1, 1) threadsPerThreadgroup:MTLSizeMake(16, 8, 1)];
        [encoder endEncoding];
        [commands commit];
        [commands waitUntilCompleted];
        if (commands.status != MTLCommandBufferStatusCompleted) return 9;
        const auto *pixels = static_cast<const volatile uint32_t *>(scanout_.base);
        return pixels[0] == 0xffff0000u && pixels[7 * params[3] + 15] == 0xff0000ffu ? 0 : 10;
    }
