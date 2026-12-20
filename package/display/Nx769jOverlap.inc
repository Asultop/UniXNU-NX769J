// SPDX-License-Identifier: BSD-2-Clause-Patent
// All changes run on the framebuffer work loop. Only the previous scanout
// page is pending. At most one successor can own the shared GPU target.
    struct NxNext {
        const OriginalLegacySwapRequest *request=nullptr;
        uint64_t validated=0,entry=0,fenced=0,done=0;
        E1Snapshot proof{};
    } nxNext;
    unsigned nxEligible=0,nxOffers=0,nxEarly=0,nxLate=0,nxAborted=0;
    unsigned nxReview=0,nxNudges=0,nxRevisited=0;

    void nxCancelNext() {
        if(!nxNext.request)return;
        nxDelivered=-1;
        ++nxAborted;
        if(fenceFor==nxNext.request) {
            disarmFenceWatch();
            fenceFor=nullptr;
            fenceCaptured=false;
            fenceSince=0;
        }
        if(fenceTimer)fenceTimer->cancelTimeout();
        nxNext={};
    }

    bool nxStillQueued() const {
        const auto *head=pendingSwapRequest();
        const auto *next=nxNext.request;
        if(!next || !head || !logicalPM || !primary || !directOn || !nxReady())return false;
        if(head!=next && (head!=latchRequest || queuedAfter(head)!=next))return false;
        return isValidated(next) && validatedMachAt(next)==nxNext.validated;
    }

    void nxRetryHead() {
        nxCancelNext();
        if(latchRequest || snapshotPin.hasDeferredRetire())return;
        transferred=false;
        kickSwapQueue();
    }

    // Only promote after the old head has been confirmed and retired. The
    // pending pointer may have been recycled by the family during completion.
    bool nxResume() {
        if(!nxNext.request)return false;
        if(latchRequest || snapshotPin.hasDeferredRetire() || gpuRequest)return true;
        if(!nxStillQueued() || pendingSwapRequest()!=nxNext.request) {
            nxCancelNext();
            return false;
        }
        if(!nxNext.done) {
            nxAdvance();
            return true;
        }
        const auto next=nxNext;
        nxNext={};
        nxEnter(next.request);
        nxEntry=next.entry;
        nxFenceDone=next.fenced;
        nxGpuDone=next.done;
        pendingE1=next.proof;
        if(nxShowResult(next.request))return true;
        ++nxAborted;
        nxHead=nullptr;
        nxGpuDone=0;
        return false;
    }

    void nxReply(const OriginalLegacySwapRequest *request,int status) {
        if(status || request!=nxNext.request) {
            if(status && !nxDraining)nx769j_gc_disable();
            nxRetryHead();
            return;
        }
        // Validation can be withdrawn or a queue record reused while
        // the producer is running. Drop that result before parking it.
        // During snapshot deferral the old head is still in the family
        // queue. nxResume() rechecks the successor after retirement.
        if(!snapshotPin.hasDeferredRetire() && !nxStillQueued()) {
            nxRetryHead();
            return;
        }
        nxNext.done=mach_absolute_time();
        if(latchRequest || snapshotPin.hasDeferredRetire()) {
            ++nxEarly;
            return;
        }
        ++nxLate;
        if(!nxResume())nxRetryHead();
    }

    void nxAdvance() {
        if(!nxNext.request || gpuRequest || nxNext.done || snapshotPin.hasDeferredRetire())return;
        if(!nxStillQueued() || !nx769j_gc_target() || nxDraining || !fenceTimer) {
            nxRetryHead();
            return;
        }
        const auto *next=nxNext.request;
        OSObject *surface=nullptr;
        memcpy(&surface,reinterpret_cast<const unsigned char *>(next)+kRequestSurfaces,sizeof(surface));
        if(!surface || !surface->metaCast("IOSurface") ||
           !nativeHalf(native_legacy_surface_format(surface),native_legacy_surface_planes(surface))) {
            nxRetryHead();
            return;
        }
        auto *memory=native_legacy_surface_descriptor(surface);
        const uint64_t stride=native_legacy_surface_stride(surface);
        if(!memory || !memory->metaCast("IOMemoryDescriptor") ||
           native_legacy_surface_width(surface)<1116 || native_legacy_surface_height(surface)<2480 ||
           stride<8928 || stride>UINT32_MAX/2480 ||
           !native_legacy_surface_bounds(1116,2480,stride,native_legacy_surface_allocation(surface),memory->getLength()) ||
           stride*2479+8928>memory->getLength()) {
            nxRetryHead();
            return;
        }
        if(!gpuWrote(next,nullptr,&nxNext.proof,memory))return;
        nxNext.fenced=mach_absolute_time();
        noteSurface(surface,memory);
        if(!nxOfferFrame(memory,stride)) {
            nxRetryHead();
            return;
        }
        gpuRequest=next;
        gpuRetired=false;
        nxOffered=mach_absolute_time();
        ++nxOffers;
        fenceTimer->setTimeoutUS(250000);
    }

    void nxTryNext() {
        if(!gopDirectPipeline || !nxSplash || !directOn || !latchRequest || !nxRate.begin ||
           nxNext.request || stagedRequest || gpuRequest || gpuBypass || nxOffered || nxDraining ||
           !fenceTimer || !nx769j_gc_target() || pendingSwapRequest()!=latchRequest)return;
        const auto *next=queuedAfter(latchRequest);
        if(!next || next==latchRequest || seqOf(next) || !isValidated(next) || presentNotDue(next))return;
        const auto validation=validatedMachAt(next);
        if(!validation)return;
        nxReview=0;
        ++nxEligible;
        nxNext.request=next;
        nxNext.validated=validation;
        nxNext.entry=mach_absolute_time();
        nxAdvance();
    }

    // validateSwap can precede insertion into the family queue. Keep no
    // pointer to that request. Resolve the live successor under the gate,
    // twice at most, and let the regular kick win when it arrives first.
    void nxReviewQueue() {
        if(!nxReview)return;
        --nxReview;
        if(nxNext.request || gpuRequest || !latchRequest) {nxReview=0;return;}
        const unsigned eligible=nxEligible;
        nxTryNext();
        if(nxEligible!=eligible)++nxRevisited;
    }
