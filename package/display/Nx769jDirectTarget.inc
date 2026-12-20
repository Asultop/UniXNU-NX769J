// SPDX-License-Identifier: BSD-2-Clause-Patent
// The work loop owns this reservation until a matching GPU completion.
// Never reuse a page after a lost completion, even for the CPU fallback.
    bool nxLeaseAvailable(unsigned slot) const {
        if(!nxSplash || nxPipeMask!=3 || !nxReady() || nxBootPending ||
           slot>=kDirectSlots || nxLease>=0 || nxDelivered>=0 || (nxUnsafe&(1u<<slot)) ||
           int(slot)==shownSlot || int(slot)==pendingSlot || int(slot)==stagedSlot ||
           snapshotPin.isPinnedSlot(int(slot)) || snapshotPin.hasDeferredRetire())return false;
        const uint32_t active=mdp[(kVig[0]+0x14)/4];
        const uint32_t pa=kBootIova+(slot+1)*nxSpan;
        if(active==UINT32_MAX || active==pa || !nxMatches(active))return false;
        // During asynchronous conversion both the previous and the submitted
        // page remain ineligible until the two VIGs have taken the flip.
        if(latchRequest) {
            if(pendingSlot<0 || pendingSlot>=int(kDirectSlots))return false;
            const uint32_t old=shownSlot<0?kBootIova:directSlots[shownSlot].iova;
            return active==old || active==directSlots[pendingSlot].iova;
        }
        return nxIdle(slot);
    }

    bool nxOfferFrame(IOMemoryDescriptor *memory,uint64_t stride) {
        if(nxLease>=0 || nxDelivered>=0 || nxDraining)return false;
        for(unsigned i=0;i<3;++i) {
            const unsigned slot=(nxNextPage+i)%3;
            if(nxLeaseAvailable(slot) && nx769j_gc_reserve(slot)) {
                nxLease=int(slot);
                break;
            }
        }
        if(native_legacy_gpu_offer(this,memory,stride,1116,2480,halfOfferFormat()))return true;
        if(nxLease>=0)nx769j_gc_release_slot();
        nxLease=-1;
        return false;
    }

    void nxFinishLease(int status) {
        const int slot=nx769j_gc_release_slot();
        nxDelivered=-1;
        if(nxLease>=0) {
            if(status || (slot>=0 && slot!=nxLease)) {
                nxUnsafe|=1u<<nxLease;
                IOLog("NX769J DIRECT quarantine slot=%d status=%x\n",nxLease,unsigned(status));
            } else if(slot==nxLease)nxDelivered=slot;
        }
        nxLease=-1;
    }

    bool nxShowResult(const OriginalLegacySwapRequest *request) {
        const int slot=nxDelivered;
        nxDelivered=-1;
        if(slot<0) {
            ++nxStagingFrames;
            auto *target=nx769j_gc_target();
            return target && nxPresentPixels(request,target,kBootStride,1116,2480,false);
        }
        if(!directOn || !nxSplash || latchRequest || stagedRequest ||
           pendingSwapRequest()!=request || !isValidated(request) ||
           !nxMapSplash(unsigned(slot)) || !nxIdle(unsigned(slot)))return false;
        auto &page=directSlots[slot];
        if(!page.memory || page.iova!=kBootIova+nxSpan*(unsigned(slot)+1))return false;
        const uint64_t begin=mach_absolute_time();
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        const auto *pixels=static_cast<const uint32_t *>(nxDestination(unsigned(slot)));
        if(!pixels)return false;
        nx769j_check_pixels(unsigned(slot),pixels,false);
        nx769j_bgra_copy_observed(0,4464u*2480u,pixels,4464u*2480u,4464,1116,2480,0x42475241,0);
        if(!nxIdle(unsigned(slot)))return false;
        nxNextPage=(unsigned(slot)+1)%3;
        nxRate.begin=nxRate.ready=nxRate.copied=begin;
        nxRate.half=false;
        countFormat(8);
        if(++nxDirectFrames<=3 || !(nxDirectFrames%64))
            IOLog("NX769J DIRECT n=%u slot=%d staging=%u unsafe=%x\n",
                  nxDirectFrames,slot,nxStagingFrames,nxUnsafe);
        nxSubmit(request,page.memory,slot);
        return true;
    }
