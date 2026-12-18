// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in the pinned NativeLegacyDisplay class. The DPU can fetch
// BGRA directly. RGhA requires conversion into an idle, retained BGRA page.
    IOBufferMemoryDescriptor *nxBuffers[2]={};
    bool nxSlowLatch=false;
    unsigned nxConfirmed=0;
    bool nxBootPending=false;
    // DSI0 runs on INTF1. A readable VIG address may still be the shadow
    // register. Sample the counter after posting FLUSH on every flip.
    static constexpr unsigned nxIntfFrame=0x360ac, nxIntfLine=0x360b0, nxMdpFrame=0x360a4;
    uint32_t nxSubmitFrame=0, nxSubmitSource=0;

    // Match the DPU 10 counter selected by the panel measurement. A
    // changed source needs a fresh baseline before we can retire a page.
    unsigned nxFrameSource() const {
        const uint32_t automatic=mdp[0x362b4/4], config=mdp[0x36004/4];
        if(automatic==UINT32_MAX || config==UINT32_MAX)return 0;
        return ((automatic|config)&0x80000000u)?nxMdpFrame:nxIntfFrame;
    }

    uint32_t nxReadLatchFrame() {
        const unsigned source=nxFrameSource();
        const uint32_t frame=source?mdp[source/4]:UINT32_MAX;
        if(source!=nxSubmitSource || nxSubmitFrame==UINT32_MAX) {
            nxSubmitSource=source;
            nxSubmitFrame=frame;
        }
        return frame;
    }

    void nxArmLatch() {
        nxSubmitSource=nxFrameSource();
        nxSubmitFrame=nxSubmitSource?mdp[nxSubmitSource/4]:UINT32_MAX;
        nxSlowLatch=false;
    }

    bool nxFrameAdvanced(uint32_t current) const {
        const uint32_t delta=current-nxSubmitFrame;
        return nxSubmitFrame!=UINT32_MAX && current!=UINT32_MAX && delta && delta<0x80000000u;
    }

    // Schedule one coarse check on a stationary frame. An invalid line
    // counter falls back to the existing PLL and fine polling schedule.
    unsigned nxRetryUs(unsigned hz) const {
        if(!mdp || (hz!=60 && hz!=90 && hz!=120) ||
           !nxSubmitSource || nxFrameSource()!=nxSubmitSource ||
           mdp[nxSubmitSource/4]!=nxSubmitFrame)return 0;
        constexpr unsigned lines=2552;
        const unsigned line=mdp[nxIntfLine/4]&0xffff;
        if(!line || line>=lines || mdp[nxSubmitSource/4]!=nxSubmitFrame)return 0;
        const unsigned left=(lines-line)*(1000000u/hz)/lines;
        return left>4000?3200:left>1000?left-800:0;
    }

    bool nxBootLatched() {
        if(!nxBootPending)return true;
        if(!mdp || !nxFrameAdvanced(nxReadLatchFrame()) ||
           (mdp[kCtlFlush/4]&1u) || mdp[(kVig[0]+0x14)/4]!=kBootIova)
            return false;
        nxBootPending=false;
        directBoot=true;
        shownSlot=-1;
        return true;
    }

    bool nxLatchPending(uint32_t flush,bool late) {
        const uint32_t frame=nxReadLatchFrame();
        const bool mismatch=pendingSlot<0 || pendingSlot>=int(kDirectSlots) ||
            !directSlots[pendingSlot].iova ||
            mdp[(kVig[0]+0x14)/4]!=directSlots[pendingSlot].iova;
        if((flush&1u) || mismatch || !nxFrameAdvanced(frame)) {
            if(late && !nxSlowLatch) {
                nxSlowLatch=true;
                native_legacy_direct[3]=native_legacy_direct[3]+1;
                IOLog("NX769J DPU latch slow slot=%d flush=0x%x mismatch=%u frame=%u..%u\n",
                      pendingSlot,flush,unsigned(mismatch),nxSubmitFrame,frame);
            }
            return true;
        }
        nxSlowLatch=false;
        if(++nxConfirmed==1 || nxConfirmed%3600==0)
            IOLog("NX769J DPU latch confirmed=%u slot=%d frame=%u..%u\n",nxConfirmed,pendingSlot,nxSubmitFrame,frame);
        return false;
    }

    bool nxReady() const {
        return mdp && (__atomic_load_n(&nx769j_display_dpu_state,__ATOMIC_ACQUIRE)&0x80000000u);
    }

    bool nxIdle(unsigned index) const {
        if(nxBootPending || !nxReady() || index>=kDirectSlots || int(index)==shownSlot ||
           int(index)==pendingSlot || int(index)==stagedSlot || snapshotPin.isPinnedSlot(int(index)))
            return false;
        if(mdp[kCtlFlush/4]&1u)return false;
        const uint32_t active=mdp[(kVig[0]+0x14)/4];
        return active && active!=UINT32_MAX && active!=directSlots[index].iova;
    }

    bool nxReleaseSlot(unsigned index) {
        if(!nxIdle(index))return false;
        DirectSlot &entry=directSlots[index];
        if(!entry.memory)return true;
        if(!nx769j_display_dpu_map(index,nullptr,0))return false;
        entry.memory->complete();
        OSSafeReleaseNULL(entry.memory);
        OSSafeReleaseNULL(entry.surface);
        entry={};
        return true;
    }

    void nxStopScanout() {
        // A timed-out latch or TLB invalidation must leave the DMA pages wired.
        for(unsigned i=0;i<kDirectSlots;++i)if(directSlots[i].memory)nxReleaseSlot(i);
        for(auto &page:nxBuffers)OSSafeReleaseNULL(page);
        if(directPages){IOFreeData(directPages,8192*sizeof(uint64_t));directPages=nullptr;}
        mdp=nullptr;
        OSSafeReleaseNULL(mdpMap);
    }

    IOBufferMemoryDescriptor *nxBackBuffer(unsigned bytes,int &slot) {
        if(!nxReady() || latchRequest || stagedRequest || nxBootPending)return nullptr;
        for(auto &page:nxBuffers) {
            if(!page)page=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
                static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryMapperNone),
                (bytes+4095u)&~4095u,4096);
            if(!page || page->getLength()<bytes || !page->getBytesNoCopy())continue;
            slot=directSlot(page,page);
            if(slot>=0 && nxIdle(unsigned(slot)))return page;
        }
        return nullptr;
    }

    void nxSubmit(const OriginalLegacySwapRequest *request,IOBufferMemoryDescriptor *page,int slot) {
        noteScanTaken(request,page);
        native_legacy_swap_stage(1);
        flip(directSlots[slot].iova,kBootStride);
        directBoot=false;
        native_legacy_direct[0]=native_legacy_direct[0]+1;
        stat(9);note(4,slot,request);noteFlipDelay(request);
        shadowValid=false;
        pendingSlot=slot;
        latchRequest=request;
        transferred=true;
        latchStart=mach_absolute_time();
        armLatchTimer(true);
    }

    // Clear an idle page first. Switching to GOP before filling it can
    // briefly expose a stale image and then a partially cleared one.
    bool nxPresentBlank(const OriginalLegacySwapRequest *request,unsigned width,unsigned height) {
        if(width!=1116 || height!=2480)return false;
        constexpr unsigned bytes=kBootStride*2480u;
        int slot=-1;
        auto *page=nxBackBuffer(bytes,slot);
        if(!page)return false;
        void *dst=page->getBytesNoCopy();
        if(!native_legacy_fill_pixels(dst,bytes,kBootStride,width,height,0xff000000u) ||
           !nxIdle(unsigned(slot)))return false;
        flush_dcache64(reinterpret_cast<addr64_t>(dst),bytes,false);
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        nxSubmit(request,page,slot);
        native_legacy_frame_observed(1,0,0,0,0,0);
        stat(8);note(8,slot,request);
        return true;
    }

    bool nxPresentHalf(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *memory,
                       uint64_t srcStride,uint32_t width,uint32_t height) {
        if(width!=1116 || height!=2480 || !nxReady() || latchRequest || stagedRequest ||
           srcStride<8ull*width || srcStride>UINT32_MAX/height ||
           srcStride*(height-1)+8ull*width>memory->getLength())return false;
        constexpr unsigned bytes=kBootStride*2480u;
        int slot=-1;
        if(auto *page=nxBackBuffer(bytes,slot)) {
            IOMemoryMap *source=memory->map(kIOMapAnywhere|kIOMapReadOnly|kIOMapCopybackCache);
            const unsigned span=unsigned(srcStride*(height-1)+8ull*width);
            if(!source || !source->getVirtualAddress() || source->getLength()<span) {
                OSSafeReleaseNULL(source);
                return false;
            }
            void *destination=page->getBytesNoCopy();
            const uint64_t begin=mach_absolute_time();
            flush_dcache64(addr64_t(source->getVirtualAddress()),span,false);
            const bool converted=convertHalfRows(destination,bytes,kBootStride,
                reinterpret_cast<const void *>(source->getVirtualAddress()),span,srcStride,width,height);
            source->release();
            if(!converted || !nxIdle(unsigned(slot)))return false;
            flush_dcache64(reinterpret_cast<addr64_t>(destination),bytes,false);
            __atomic_thread_fence(__ATOMIC_SEQ_CST);
            const uint64_t end=mach_absolute_time();
            nx769j_half_staged(end-begin,bytes,static_cast<const uint32_t *>(destination));
            countFormat(9);
            nxSubmit(request,page,slot);
            return true;
        }
        return false;
    }
