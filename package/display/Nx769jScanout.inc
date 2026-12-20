// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in the pinned NativeLegacyDisplay class. The DPU can fetch
// BGRA directly. RGhA requires conversion into an idle, retained BGRA page.
    bool nxCaptureRGB(uint8_t *out) {
        if(!out || !nxSplash || shownSlot<0 || shownSlot>=3 || !nxMaps[shownSlot] ||
           !directSlots[shownSlot].iova || !nxMatches(directSlots[shownSlot].iova))return false;
        const unsigned span=unsigned(kBootStride*NX_SHOT_HEIGHT);
        if(nxMaps[shownSlot]->getLength()<span)return false;
        auto *pixels=reinterpret_cast<const volatile uint32_t *>(nxMaps[shownSlot]->getVirtualAddress());
        if(!pixels)return false;
        flush_dcache64(addr64_t(const_cast<uint32_t *>(pixels)),span,false);
        for(unsigned y=0;y<NX_SHOT_HEIGHT;++y)
            nx_shot_rgb_row(out+y*NX_SHOT_WIDTH*3u,
                            reinterpret_cast<const volatile uint32_t *>(
                                reinterpret_cast<const volatile uint8_t *>(pixels)+uint64_t(y)*kBootStride),
                            NX_SHOT_WIDTH);
        return true;
    }
    bool nxShotArmed=false;
    IOBufferMemoryDescriptor *nxBuffers[3]={};
    IOMemoryMap *nxMaps[3]={};
    bool nxSplash=false;
    static constexpr unsigned nxSpan=(kBootStride*2480u+65535u)&~65535u;
    static_assert(4ull*nxSpan<=0x02b00000ull,"keep all three pages inside cont_splash_region");
    unsigned nxNextPage=0;
    int nxLease=-1,nxDelivered=-1;
    unsigned nxUnsafe=0,nxDirectFrames=0,nxStagingFrames=0;
    bool nxDraining=false;
    unsigned nxPipeMask=0;
    bool nxMatches(uint32_t iova) const {
        if(!mdp || !iova || (nxPipeMask!=1u && nxPipeMask!=3u))return false;
        for(unsigned pipe=0;pipe<2;++pipe)
            if((nxPipeMask&(1u<<pipe)) && mdp[(kVig[pipe]+0x14)/4]!=iova)return false;
        return true;
    }
    bool nxSlowLatch=false;
    unsigned nxConfirmed=0;
    bool nxBootPending=false;
    // DSI0 runs on INTF1. A readable VIG address may still be the shadow
    // register. Sample the counter after posting FLUSH on every flip.
    static constexpr unsigned nxIntfFrame=0x360ac, nxIntfLine=0x360b0, nxMdpFrame=0x360a4;
    uint32_t nxSubmitFrame=0, nxSubmitSource=0;
    uint64_t nxOffered=0,nxGpuDone=0,nxFenceDone=0,nxEntry=0,nxValidated=0,nxTouch=0;
    const OriginalLegacySwapRequest *nxHead=nullptr;
    struct NxWait {
        uint64_t producer=0,queue=0,fence=0,gpu=0,map=0,age=0,touchLatch=0,maxAge=0,overlap=0;
        unsigned n=0,touches=0,gpuFrames=0;
    } nxWait;
    uint64_t nxLastTouch=0;
    void nxEnter(const OriginalLegacySwapRequest *request) {
        const uint64_t validation=validatedMachAt(request);
        if(nxHead==request && validation==nxValidated)return;
        nxHead=request;
        nxValidated=validation;
        nxEntry=mach_absolute_time();
        nxTouch=nxGpuDone=nxFenceDone=0;
        for(unsigned i=0;i<8;++i)if(validated[i]==request){nxTouch=nxHid[i];break;}
    }

    // The display work loop serializes submission and latch. Count only
    // completed, nonblank frames. Keep idle gaps out of active windows.
    struct NxRate {
        uint64_t begin=0, ready=0, copied=0, posted=0, last=0;
        uint64_t elapsed=0, cache=0, convert=0, post=0, latch=0, peak=0;
        uint32_t source=0, frame=0, advances=0, count=0, late=0;
        bool half=false, lastHalf=false;
    } nxRate;

    void nxRateComplete(uint64_t now,uint32_t frame) {
        auto &r=nxRate;
        if(!r.begin || r.begin>r.ready || r.ready>r.copied || r.copied>r.posted || r.posted>now) {
            r={};
            return;
        }
        auto micros=[](uint64_t ticks) {
            uint64_t ns=0;
            absolutetime_to_nanoseconds(ticks,&ns);
            return ns/1000;
        };
        // Report only hardware-confirmed flips. Keep the kernel sequence
        // across gestures so the decoder can detect a lost CDC record.
        const uint32_t delta=frame-r.frame;
        if(nx769j_ui_trace_active() && nxValidated && nxValidated<=nxEntry &&
           nxEntry<=nxFenceDone && nxFenceDone<=r.begin &&
           (!nxGpuDone || (nxGpuDone>=nxFenceDone && nxGpuDone<=r.begin))) {
            IOLog("NX769J TL l n=%u frame=%u us=%llu fence=%u gpu=%u copy=%u swap=%llu\n",
                  nxConfirmed+1,frame,(unsigned long long)micros(now),
                  unsigned(micros(nxFenceDone-nxEntry)),
                  nxGpuDone?unsigned(micros(nxGpuDone-nxFenceDone)):0u,
                  unsigned(micros(r.copied-r.begin)),(unsigned long long)micros(nxValidated));
            if(r.last && r.source==nxSubmitSource && delta>1 && delta<=8 && nxGpuDone)
                IOLog("NX769J TL d n=%u enter=%llu fenced=%llu ready=%llu posted=%llu\n",
                      nxConfirmed+1,(unsigned long long)micros(nxEntry),
                      (unsigned long long)micros(nxFenceDone),(unsigned long long)micros(nxGpuDone),
                      (unsigned long long)micros(r.posted));
        }
        const uint64_t gap=r.last && now>r.last?micros(now-r.last):0;
        const bool active=gap && gap<=500000 && r.source==nxSubmitSource &&
            r.lastHalf==r.half && r.last<=r.begin && delta<0x80000000u;
        if(active) {
            // Conversion may begin while the previous flip is pending. Preserve
            // the full fence and worker durations, and report overlap separately.
            const uint64_t overlap=nxEntry && nxEntry<r.last?micros(r.last-nxEntry):0;
            const uint64_t start=nxEntry<r.last?nxEntry:(nxValidated>r.last?nxValidated:r.last);
            if(nxValidated && start<=nxEntry && nxEntry<=nxFenceDone && nxFenceDone<=r.begin &&
               nxValidated<=nxEntry && overlap<=250000 &&
               (!nxGpuDone || (nxGpuDone>=nxFenceDone && nxGpuDone<=r.begin))) {
                auto &w=nxWait;
                ++w.n;
                w.overlap+=overlap;
                if(start>r.last)w.producer+=micros(start-r.last);
                w.queue+=micros(nxEntry-start);
                w.fence+=micros(nxFenceDone-nxEntry);
                if(nxGpuDone){++w.gpuFrames;w.gpu+=micros(nxGpuDone-nxFenceDone);}
                w.map+=micros(r.begin-(nxGpuDone?nxGpuDone:nxFenceDone));
                if(nxTouch && nxTouch>nxLastTouch && nxTouch<=nxValidated &&
                   micros(nxValidated-nxTouch)<=250000) {
                    ++w.touches;
                    nxLastTouch=nxTouch;
                    w.age+=micros(nxValidated-nxTouch);
                    const uint64_t age=micros(now-nxTouch);
                    w.touchLatch+=age;
                    if(age>w.maxAge)w.maxAge=age;
                }
            }
            r.elapsed+=gap;
            r.cache+=micros(r.ready-r.begin);
            r.convert+=micros(r.copied-r.ready);
            r.post+=micros(r.posted-r.copied);
            r.latch+=micros(now-r.posted);
            r.advances+=delta;
            if(gap>r.peak)r.peak=gap;
            r.late+=gap>16667;
            ++r.count;
        }
        if((!active || r.elapsed>=1000000) && r.count) {
            const auto &w=nxWait;
            IOLog("NX769J PIPE end=%llu n=%u overlap=%llu\n",
                  (unsigned long long)micros(!active?r.last:now),w.n,(unsigned long long)w.overlap);
            IOLog("NX769J FLOW end=%llu n=%u producer=%llu queue=%llu fence=%llu gpu_n=%u gpu=%llu map=%llu touches=%u age=%llu to_latch=%llu peak=%llu\n",
                  (unsigned long long)micros(!active?r.last:now),w.n,
                  (unsigned long long)w.producer,(unsigned long long)w.queue,(unsigned long long)w.fence,
                  w.gpuFrames,(unsigned long long)w.gpu,(unsigned long long)w.map,w.touches,
                  (unsigned long long)w.age,(unsigned long long)w.touchLatch,(unsigned long long)w.maxAge);
            nxWait={};
            IOLog("NX769J RATE end=%llu format=%s n=%u us=%llu mdp=%u counter=%x cache=%llu convert=%llu post=%llu latch=%llu max=%llu late=%u\n",
                  (unsigned long long)micros(r.last && !active?r.last:now),r.lastHalf?"RGhA":"BGRA",
                  r.count,(unsigned long long)r.elapsed,r.advances,r.source,
                  (unsigned long long)r.cache,(unsigned long long)r.convert,
                  (unsigned long long)r.post,(unsigned long long)r.latch,
                  (unsigned long long)r.peak,r.late);
            r.elapsed=r.cache=r.convert=r.post=r.latch=r.peak=0;
            r.count=r.advances=r.late=0;
        }
        r.last=now;
        r.lastHalf=r.half;
        r.frame=frame;
        r.source=nxSubmitSource;
        r.begin=0;
        nxHead=nullptr;
        nxGpuDone=0;
    }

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

    // R71's auto-refresh handoff advances the MDP counter at about 60.33 Hz.
    // A single modulo-PLL sleep can cross the next edge when the previous
    // observation was late. Bound each timer arm by the actual post-FLUSH
    // frame number. This estimates a *poll time*, never a latch or a VSync.
    unsigned nxCoarseChecks=0,nxFineChecks=0,nxUnsyncedChecks=0;
    unsigned nxPaceDelay(uint64_t now,unsigned hz) {
        if(!nxSplash || nxPipeMask!=3 || (hz!=60 && hz!=120) || nxSubmitSource!=nxMdpFrame)return 0;
        const auto &r=nxRate;
        const uint32_t delta=nxSubmitFrame-r.frame;
        if(r.source!=nxSubmitSource || !r.last || r.last>now || delta>3 ||
           r.frame==UINT32_MAX || nxSubmitFrame==UINT32_MAX) {
            ++nxUnsyncedChecks;
            return 200;
        }
        uint64_t ns=0;
        absolutetime_to_nanoseconds(now-r.last,&ns);
        const uint64_t elapsed=ns/1000;
        const bool fast=hz==120 && (nx769j_hot_profile()&2u);
        // The paired panel advances at 120.7 Hz. Only move the next poll.
        // A hardware frame transition and the page check still retire the flip.
        const unsigned period=fast?8285u:1000000u/hz;
        // Account for both scheduling jitter and drift across skipped beats.
        const unsigned fineStart=(delta+1)*period-(1800+delta*200);
        if(elapsed>=fineStart || fineStart-elapsed<=120) {
            ++nxFineChecks;
            return fast?60u:100u;
        }
        ++nxCoarseChecks;
        const uint64_t remaining=fineStart-elapsed;
        return remaining>1600?1600:unsigned(remaining);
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

    unsigned nxPairRejected=0,nxPairCrossed=0;
    // VIG address reads can report shadow registers while DSI0 is still
    // fetching an earlier page. Require both halves of the paired splash
    // within one frame epoch, with the flush bits clear on both sides.
    // These reads check retirement only. They never authorize a new lease.
    bool nxLatchPage(uint32_t expected,uint32_t frame) {
        if(!nxSplash || nxPipeMask!=3)return nxMatches(expected);
        const uint32_t source=nxSubmitSource;
        if(!source || !expected || frame==UINT32_MAX)return false;
        const uint32_t left=mdp[(kVig[0]+0x14)/4],right=mdp[(kVig[1]+0x14)/4];
        const uint32_t pitch0=mdp[(kVig[0]+0x24)/4],pitch1=mdp[(kVig[1]+0x24)/4];
        const bool paired=left==expected && right==expected &&
                          pitch0==kBootStride && pitch1==kBootStride && nxMatches(expected);
        const uint32_t flush=mdp[kCtlFlush/4];
        if(nxFrameSource()!=source || mdp[source/4]!=frame) {
            ++nxPairCrossed;
            return false;
        }
        if(paired && !(flush&nxPipeMask))return true;
        if(++nxPairRejected<=3 || !(nxPairRejected%128))
            IOLog("NX769J PAIR reject=%u frame=%u flush=%x left=%u right=%u pitch=%x/%x\n",
                  nxPairRejected,frame,flush,unsigned(left==expected),unsigned(right==expected),pitch0,pitch1);
        return false;
    }

    bool nxBootLatched() {
        if(!nxBootPending)return true;
        if(!mdp || (mdp[kCtlFlush/4]&nxPipeMask))return false;
        const uint32_t frame=nxReadLatchFrame();
        if(!nxFrameAdvanced(frame) || !nxLatchPage(kBootIova,frame))return false;
        nxBootPending=false;
        directBoot=true;
        shownSlot=-1;
        return true;
    }

    bool nxLatchPending(uint32_t flush,bool late) {
        const uint32_t frame=nxReadLatchFrame();
        const bool progressed=!(flush&nxPipeMask) && nxFrameAdvanced(frame);
        const bool mismatch=pendingSlot<0 || pendingSlot>=int(kDirectSlots) ||
            !directSlots[pendingSlot].iova ||
            (progressed && !nxLatchPage(directSlots[pendingSlot].iova,frame));
        if(!progressed || mismatch) {
            if(late && !nxSlowLatch) {
                nxSlowLatch=true;
                native_legacy_direct[3]=native_legacy_direct[3]+1;
                IOLog("NX769J DPU latch slow slot=%d flush=0x%x mismatch=%u frame=%u..%u\n",
                      pendingSlot,flush,unsigned(mismatch),nxSubmitFrame,frame);
            }
            return true;
        }
        nxSlowLatch=false;
        nxRateComplete(mach_absolute_time(),frame);
        if(nxSplash && nxPipeMask==3 && (nxConfirmed<3 || (nxConfirmed+1)%120==0))
            IOLog("NX769J PAIR n=%u reject=%u crossed=%u\n",nxConfirmed+1,nxPairRejected,nxPairCrossed);
        if(++nxConfirmed<=3 || nxConfirmed%120==0)
            IOLog("NX769J DPU latch confirmed=%u slot=%d frame=%u..%u\n",nxConfirmed,pendingSlot,nxSubmitFrame,frame);
        return false;
    }

    bool nxReady() const {
        return mdp && (nxPipeMask==1u || nxPipeMask==3u) &&
            (nxSplash || (__atomic_load_n(&nx769j_display_dpu_state,__ATOMIC_ACQUIRE)&0x80000000u));
    }

    bool nxIdle(unsigned index) const {
        if(nxBootPending || !nxReady() || index>=kDirectSlots || (nxUnsafe&(1u<<index)) ||
           int(index)==nxLease || int(index)==nxDelivered || int(index)==shownSlot ||
           int(index)==pendingSlot || int(index)==stagedSlot || snapshotPin.isPinnedSlot(int(index)))
            return false;
        if(mdp[kCtlFlush/4]&nxPipeMask)return false;
        const uint32_t active=mdp[(kVig[0]+0x14)/4];
        return active!=UINT32_MAX && active!=directSlots[index].iova && nxMatches(active);
    }

    bool nxReleaseSlot(unsigned index) {
        if(!nxIdle(index))return false;
        DirectSlot &entry=directSlots[index];
        if(!entry.memory)return true;
        if(nxSplash) {
            OSSafeReleaseNULL(nxMaps[index]);
            OSSafeReleaseNULL(entry.memory);
            entry={};
            return true;
        }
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

    // Keep page zero available to firmware and the GOP fallback at all times.
    // The two VIGs share a base and use different source X coordinates.
    bool nxMapSplash(unsigned index) {
        if(index>=kDirectSlots || !nxSplash || !nxIdle(index))return false;
        auto &entry=directSlots[index];
        const uint32_t pa=kBootIova+nxSpan*(index+1);
        if(nxMaps[index])return entry.memory && entry.iova==pa;
        auto *memory=IODeviceMemory::withRange(pa,nxSpan);
        if(!memory)return false;
        auto *view=memory->map(kIOMapAnywhere|kIOMapWriteCombineCache);
        if(!view || !view->getVirtualAddress() || view->getLength()!=nxSpan ||
           view->getPhysicalAddress()!=pa) {
            OSSafeReleaseNULL(view);
            memory->release();
            return false;
        }
        nxMaps[index]=view;
        entry.memory=memory;
        entry.iova=pa;
        IOLog("NX769J DPU splash slot=%u address=0x%x bytes=%u\n",index,pa,nxSpan);
        return true;
    }

    void *nxDestination(unsigned slot) {
        if(nxSplash)return reinterpret_cast<void *>(nxMaps[slot]->getVirtualAddress());
        return static_cast<IOBufferMemoryDescriptor *>(directSlots[slot].memory)->getBytesNoCopy();
    }

    IOMemoryDescriptor *nxBackBuffer(unsigned bytes,int &slot) {
        if(!nxReady() || latchRequest || stagedRequest || nxBootPending)return nullptr;
        for(unsigned attempt=0;attempt<3;++attempt) {
            unsigned index=(nxNextPage+attempt)%3;
            if(nxSplash) {
                if(bytes>nxSpan || !nxMapSplash(index))continue;
                nxNextPage=(index+1)%3;
                slot=int(index);
                return directSlots[index].memory;
            }
            auto &page=nxBuffers[index];
            if(!page)page=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
                static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryMapperNone),
                (bytes+4095u)&~4095u,4096);
            if(!page || page->getLength()<bytes || !page->getBytesNoCopy())continue;
            slot=directSlot(page,page);
            if(slot>=0 && nxIdle(unsigned(slot))) {
                nxNextPage=(index+1)%3;
                return page;
            }
        }
        return nullptr;
    }

    void nxSubmit(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *page,int slot) {
        if(!nxShotArmed) { nxShotArmed=true; nx769j_shot_arm(this); }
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
        nxRate.posted=latchStart;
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
        void *dst=nxDestination(unsigned(slot));
        if(!native_legacy_fill_pixels(dst,bytes,kBootStride,width,height,0xff000000u) ||
           !nxIdle(unsigned(slot)))return false;
        if(!nxSplash)flush_dcache64(reinterpret_cast<addr64_t>(dst),bytes,false);
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        nxRate={};nxWait={};nxHead=nullptr;nxGpuDone=0;
        nxSubmit(request,page,slot);
        native_legacy_frame_observed(1,0,0,0,0,0);
        stat(8);note(8,slot,request);
        return true;
    }

    bool nxPresentPixels(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *memory,
                         uint64_t srcStride,uint32_t width,uint32_t height,bool half) {
        const uint64_t row=uint64_t(width)*(half?8u:4u);
        if(width!=1116 || height!=2480 || !nxReady() || latchRequest || stagedRequest ||
           srcStride<row || srcStride>UINT32_MAX/height ||
           srcStride*(height-1)+row>memory->getLength())return false;
        constexpr unsigned bytes=kBootStride*2480u;
        int slot=-1;
        auto *page=nxBackBuffer(bytes,slot);
        if(!page)return false;
        // Use the original GOP read-only mapping policy for the paired Magic9
        // path after the global GPU fence. Invalidate before every read.
        const auto cache=nxSplash?kIOMapCopybackCache:kIOMapDefaultCache;
        IOMemoryMap *source=memory->map(kIOMapAnywhere|kIOMapReadOnly|cache);
        const unsigned span=unsigned(srcStride*(height-1)+row);
        if(!source || !source->getVirtualAddress() || source->getLength()<span) {
            OSSafeReleaseNULL(source);
            return false;
        }
        void *destination=nxDestination(unsigned(slot));
        const uint64_t begin=mach_absolute_time();
        flush_dcache64(addr64_t(source->getVirtualAddress()),span,false);
        const auto *pixels=reinterpret_cast<const uint32_t *>(source->getVirtualAddress());
        const uint64_t ready=mach_absolute_time();
        const bool converted=half?
            convertHalfRows(destination,bytes,kBootStride,pixels,span,srcStride,width,height):
            native_legacy_copy_pixels(destination,bytes,kBootStride,pixels,span,srcStride,width,height);
        const uint64_t copied=mach_absolute_time();
        if(!converted || !nxIdle(unsigned(slot))) {
            source->release();
            return false;
        }
        if(!nxSplash)flush_dcache64(reinterpret_cast<addr64_t>(destination),bytes,false);
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        if(nxConfirmed<3 || nxConfirmed%120==0)
            IOLog("NX769J DPU output=BGRA stride=%u source=%s pitch=%u slot=%d invalidate_ticks=%llu convert_ticks=%llu\n",
                  kBootStride,half?"RGhA":"BGRA",unsigned(srcStride),slot,
                  (unsigned long long)(ready-begin),(unsigned long long)(copied-ready));
        if(half)nx769j_half_staged(mach_absolute_time()-begin,bytes,static_cast<const uint32_t *>(destination));
        else nx769j_bgra_copy_observed(copied-ready,bytes,pixels,span,srcStride,width,height,0x42475241,0);
        source->release();
        countFormat(half?9:8);
        nxRate.begin=begin;
        nxRate.ready=ready;
        nxRate.copied=copied;
        nxRate.half=half;
        nxSubmit(request,page,slot);
        return true;
    }

    bool nxPresentHalf(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *memory,
                       uint64_t srcStride,uint32_t width,uint32_t height) {
        return nxPresentPixels(request,memory,srcStride,width,height,true);
    }
