// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in the pinned NativeLegacyDisplay class. The DPU can fetch
// BGRA directly. RGhA requires conversion into an idle, retained BGRA page.
    IOBufferMemoryDescriptor *nxBuffers[2]={};
    bool nxSlowLatch=false;
    unsigned nxConfirmed=0;
    bool nxBootPending=false;

    bool nxBootLatched() {
        if(!nxBootPending)return true;
        if(!mdp || (mdp[kCtlFlush/4]&1u) || mdp[(kVig[0]+0x14)/4]!=kBootIova)
            return false;
        nxBootPending=false;
        directBoot=true;
        shownSlot=-1;
        return true;
    }

    bool nxLatchPending(uint32_t flush,bool late) {
        const bool mismatch=pendingSlot<0 || pendingSlot>=int(kDirectSlots) ||
            mdp[(kVig[0]+0x14)/4]!=directSlots[pendingSlot].iova;
        if((flush&1u) || mismatch) {
            if(late && !nxSlowLatch) {
                nxSlowLatch=true;
                native_legacy_direct[3]=native_legacy_direct[3]+1;
                IOLog("NX769J DPU latch slow slot=%d flush=0x%x mismatch=%u\n",pendingSlot,flush,unsigned(mismatch));
            }
            return true;
        }
        nxSlowLatch=false;
        if(++nxConfirmed==1 || nxConfirmed%3600==0)
            IOLog("NX769J DPU latch confirmed=%u slot=%d\n",nxConfirmed,pendingSlot);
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

    bool nxPresentHalf(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *memory,
                       uint64_t srcStride,uint32_t width,uint32_t height) {
        if(width!=1116 || height!=2480 || !nxReady() || latchRequest || stagedRequest ||
           srcStride<8ull*width || srcStride>UINT32_MAX/height ||
           srcStride*(height-1)+8ull*width>memory->getLength())return false;
        constexpr unsigned bytes=kBootStride*2480u;
        for(auto &page:nxBuffers) {
            if(!page)page=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
                static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryMapperNone),
                (bytes+4095u)&~4095u,4096);
            if(!page || !page->getBytesNoCopy())return false;
            const int slot=directSlot(page,page);
            if(slot<0 || !nxIdle(unsigned(slot)))continue;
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
            noteScanTaken(request,page);
            native_legacy_swap_stage(1);
            flip(directSlots[slot].iova,kBootStride);
            directBoot=false;
            native_legacy_direct[0]=native_legacy_direct[0]+1;
            countFormat(9);
            stat(9);note(4,slot,request);noteFlipDelay(request);
            shadowValid=false;
            pendingSlot=slot;
            latchRequest=request;
            transferred=true;
            latchStart=mach_absolute_time();
            armLatchTimer(true);
            return true;
        }
        return false;
    }
