"""Patch GopFramebuffer for the firmware-qualified NX769J SM8650 VIG layout.

The pinned upstream driver targets DPU 9.2. NX769J uses the SM8650 DPU 10
layout documented by drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Mdss.h.
Keep this transformation pure so host tests can prove the exact source edit.

It also selects encoded RGhA for iPadOS 27. Reference hardware records show
WindowServer writes encoded values; the old linear default creates a grey/white
cast. The boot-arg remains an explicit override.
"""
from __future__ import annotations
from pathlib import Path

OLD_CONSTANTS = (
    "static constexpr uint32_t kVig[2]={0x4000,0x6000},kCtlFlush=0x15018,"
    "kBootIova=0xb8000000U,kBootStride=0x2fa0;"
)
NEW_CONSTANTS = (
    "static constexpr uint32_t kVig[2]={0x5000,0x7000},kCtlFlush=0x16018,"
    "kBootIova=0xe3940000U,kBootStride=0x1170;"
)
OLD_FLIP = """    void flip(uint32_t iova,uint32_t stride) {
        shownStride=stride;
        for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova;mdp[(vig+0x24)/4]=stride&0xffff;}
        __asm__ volatile("dsb sy" ::: "memory");
        mdp[kCtlFlush/4]=0x3;
        __asm__ volatile("dsb sy" ::: "memory");
    }"""
NEW_FLIP = """    void flip(uint32_t iova,uint32_t stride) {
        shownStride=stride;
        // Paired Magic9 splash pages all use the qualified firmware pitch.
        // Keep both source writes adjacent and leave geometry unchanged.
        if(nxSplash && nxPipeMask==3 && stride==kBootStride) {
            mdp[(kVig[0]+0x14)/4]=iova;
            mdp[(kVig[1]+0x14)/4]=iova;
        } else {
            for(unsigned pipe=0;pipe<2;++pipe)if(nxPipeMask&(1u<<pipe)) {
                mdp[(kVig[pipe]+0x14)/4]=iova;
                mdp[(kVig[pipe]+0x24)/4]=stride&0xffff;
            }
        }
        __asm__ volatile("dsb sy" ::: "memory");
        mdp[kCtlFlush/4]=nxPipeMask;
        __asm__ volatile("dsb sy" ::: "memory");
        nxArmLatch();
    }"""
OLD_START = 'unsigned mode=0;PE_parse_boot_argn("dpu-scanout",&mode,sizeof(mode));'
NEW_START = 'unsigned mode=nx769j_scanout_mode();'
OLD_HALF_MODE = 'unsigned mode=1;PE_parse_boot_argn("fb-half",&mode,sizeof(mode));'
NEW_HALF_MODE = 'unsigned mode=2;PE_parse_boot_argn("fb-half",&mode,sizeof(mode));'
OLD_REFRESH = '''extern "C" __attribute__((weak)) unsigned native_legacy_refresh_hz(void) {
    unsigned hz=0;PE_parse_boot_argn("vsync",&hz,sizeof(hz));return hz;
}'''
STAGING = Path(__file__).resolve().parents[1] / "kits/nx769j/display/Nx769jScanout.inc"
try:
    _kit_available = STAGING.is_file()
except OSError as error:
    # Windows cannot traverse an LX symlink created by WSL in a shared checkout.
    if getattr(error, "winerror", None) != 1920:
        raise
    _kit_available = False
if not _kit_available:
    STAGING = Path(__file__).resolve().parents[1] / "package/display/Nx769jScanout.inc"


def _replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise ValueError(f"NX769J direct scanout {label}: expected one anchor, found {count}")
    return text.replace(old, new)


def patch(text: str) -> str:
    text = _replace_once(text, OLD_CONSTANTS, NEW_CONSTANTS, "constants")
    text = _replace_once(text, OLD_FLIP, NEW_FLIP, "flip")
    text = _replace_once(text, OLD_START, NEW_START, "default mode")
    if text.count(OLD_HALF_MODE) != 2:
        raise ValueError("NX769J display color: expected two RGhA mode anchors")
    text = text.replace(OLD_HALF_MODE, NEW_HALF_MODE)
    if "native_ufs_dpu_map" not in text or "native_ufs_dpu_state" not in text:
        raise ValueError("NX769J direct scanout display-SMMU ABI anchor is missing")
    text = text.replace("native_ufs_dpu_map", "nx769j_display_dpu_map")
    text = text.replace("native_ufs_dpu_state", "nx769j_display_dpu_state")
    text = _replace_once(text, '#include <IOKit/IOLib.h>',
                         '#include <IOKit/IOLib.h>\n#include <IOKit/IOBufferMemoryDescriptor.h>\n#include <kern/task.h>',
                         "buffer support")
    text = _replace_once(text, OLD_REFRESH, '''extern "C" unsigned native_legacy_refresh_hz(void);
extern "C" unsigned nx769j_scanout_mode(void);
extern "C" bool nx769j_measured_fixed_refresh(void);
extern "C" unsigned nx769j_dpu_pipe_mask(void);
extern "C" uint64_t nx769j_last_touch_abs(void);
extern "C" uint32_t nx769j_ui_trace_active(void);
extern "C" unsigned nx769j_hot_profile(void);
extern "C" unsigned nx769j_display_consume(void *);
extern "C" void nx769j_check_pixels(unsigned,const volatile uint32_t *,bool);
extern "C" IOBufferMemoryDescriptor *nx769j_gc_target(void);
extern "C" void nx769j_gc_disable(void);
extern "C" bool nx769j_gc_reserve(unsigned);
extern "C" int nx769j_gc_release_slot(void);
extern "C" bool nx769j_display_idle(uint32_t *);
extern "C" bool nx769j_surface_ticket(IOMemoryDescriptor *,uint64_t *,uint32_t,uint32_t *);
extern "C" void nx769j_half_staged(uint64_t,uint64_t,const uint32_t *);''', "measured refresh")
    timing = 'unsigned hz=60;PE_parse_boot_argn("vsync",&hz,sizeof(hz));if(!hz || hz>240)hz=60;'
    if text.count(timing) != 2:
        raise ValueError("NX769J timing property anchors changed")
    text = text.replace(timing, 'unsigned hz=native_legacy_refresh_hz();')
    # The inherited iOS implementation permits a 24–60 Hz range even
    # on the fixed paired panel. Publish only the measured hardware mode.
    text = _replace_once(text,
        'if(primary && hz>60 && hz<=240)native_legacy_set_refresh_properties(this);',
        '''if(primary && hz==60 && nx769j_measured_fixed_refresh()) {
            const uint64_t interval=(1ull<<32)/hz;
            uint64_t ticks=0;
            nanoseconds_to_absolutetime(1000000000ull/hz,&ticks);
            OSDictionary *props=OSDictionary::withCapacity(6);
            auto number=[&](const char *key,uint64_t value) {
                OSNumber *n=OSNumber::withNumber(value,64);
                if(!n)return false;
                const bool ok=props->setObject(key,n);
                n->release();
                return ok;
            };
            const bool published=props && ticks &&
                number("displayMinRefreshInterval",interval) &&
                number("displayMaxRefreshInterval",interval) &&
                number("displayRefreshStep",interval) &&
                number("displayMinRefreshIntervalMachTime",ticks) &&
                number("displayMaxRefreshIntervalMachTime",ticks) &&
                number("displayRefreshStepMachTime",ticks) &&
                setProperty("IOMFBDisplayRefresh",props);
            OSSafeReleaseNULL(props);
            IOLog("NX769J FIXED hz=%u interval=%llu ticks=%llu published=%u\\n",hz,
                  (unsigned long long)interval,(unsigned long long)ticks,unsigned(published));
        } else if(primary && hz>60 && hz<=240)native_legacy_set_refresh_properties(this);''',
        "publish measured display interval")
    text = _replace_once(text,
        'if(hz<=60 || hz>240)return true;',
        '''if(primary && hz==60 && nx769j_measured_fixed_refresh()) {
            uint64_t ticks=0;
            nanoseconds_to_absolutetime(1000000000ull/hz,&ticks);
            if(!ticks)return true;
            words[0]=words[2]=(1ull<<32)/hz;
            words[1]=words[3]=ticks;
            native_legacy_vsync_observed(5,hz);
            return true;
        }
        if(hz<=60 || hz>240)return true;''', "fixed panel attribute limits")
    # kVig and kCtlFlush are relative to MDSS, not the upstream MDP subwindow.
    text = _replace_once(text, "withRange(0xae01000,0x8f000)", "withRange(0xae00000,0x84000)", "MDSS")
    text = _replace_once(text, "(flush&0x3)!=0", "(flush&nxPipeMask)!=0", "qualified pipe latch")
    text = _replace_once(text, "static constexpr unsigned kDirectSlots=4;",
                         "static constexpr unsigned kDirectSlots=3;", "three scanout slots")
    text = _replace_once(text, "if(mode<2 || !&nx769j_display_dpu_map || !&nx769j_display_dpu_state || !(nx769j_display_dpu_state>>31) || !primary)return;",
                         """if(mode<2 || !primary)return;
        nxPipeMask=nx769j_dpu_pipe_mask();
        if(nxPipeMask==3u) {
            unsigned outside=1;
            if(!PE_parse_boot_argn("outside-splash-tail",&outside,sizeof(outside)) || outside)return;
            nxSplash=true;
        } else if(!&nx769j_display_dpu_map || !&nx769j_display_dpu_state || !(nx769j_display_dpu_state>>31))return;""",
                         "reserved command-mode scanout")
    text = _replace_once(text, "        directOn=true;", '''        if(!nxMatches(kBootIova))return;
        IOLog("NX769J DPU direct slots=%u mask=0x%x\\n",kDirectSlots,nxPipeMask);
        directOn=true;''', "qualified VIG activation")
    text = _replace_once(text, "if(pending && !late){armLatchTimer(false);return;}",
                         """if(nxLatchPending(flush,late)) {
            if(!late && nxReview)nxReviewQueue();
            if(late)latchTimer->setTimeoutUS(4000);
            else if(nxReview)latchTimer->setTimeoutUS(100);
            else if(nxSplash && nxPipeMask==3 && (vsyncHz==60 || vsyncHz==120) && nxSubmitSource==nxMdpFrame)
                armLatchTimer(false);
            else if(unsigned delay=nxRetryUs(vsyncHz))latchTimer->setTimeoutUS(delay);
            else armLatchTimer(false);
            return;
        }""", "confirmed latch")
    text = _replace_once(text, "        const native_latch::Config cfg=",
                         """        if(unsigned delay=nxPaceDelay(now,vsyncHz)) {
            latchCoarseWake=delay>150;
            latchTimer->setTimeoutUS(delay);
            return;
        }
        const native_latch::Config cfg=""", "bounded paired latch timer")
    text = _replace_once(text, "            addValidated(request);stat(0);",
                         """            addValidated(request);
            if(reason==0 && primary && logicalPM && gopDirectPipeline && directOn &&
               nxSplash && latchTimer && latchRequest && request!=latchRequest &&
               !nxReview && !nxNext.request && !stagedRequest && !gpuRequest &&
               !nxDraining && !nxOffered && !nxSlowLatch && nxRate.begin) {
                nxReview=2;
                ++nxNudges;
                latchTimer->setTimeoutUS(80);
            }
            stat(0);""", "revisit newly validated successor")
    text = _replace_once(text, "if(late)native_legacy_direct[3]=native_legacy_direct[3]+1;",
                         "", "account slow latches once")
    text = _replace_once(text, "flip(kBootIova,kBootStride);directBoot=true;shownSlot=-1;",
                         "flip(kBootIova,kBootStride);nxBootPending=true;", "wait for boot scanout")
    blank = "            directToBoot();\n            noteScanTaken(request,&scanBlank);"
    text = _replace_once(text, blank, """            if(directOn && nxPresentBlank(request,bw,bh))return;
""" + blank, "stage blank on an idle page")
    # The work loop's existing retry timer re-enters kickOnce() with the
    # original queue head. No producer is retired while VIG0 owns its page.
    retry = "if(!nxBootLatched()){transferred=true;fenceTimer->setTimeoutUS(500);return;}"
    text = _replace_once(text, "    void kickOnce() {", "    void kickOnce() {\n        " + retry, "boot retry")
    for indent in (12, 8):
        anchor = "\n" + " " * indent + "directToBoot();\n" + " " * indent + "noteScanTaken(request,&scanBlank);"
        text = _replace_once(text, anchor, anchor.replace("directToBoot();", "directToBoot();\n" +
                             " " * indent + retry), "boot frame")
    text = _replace_once(text, "        if(!directOn || directBoot)return;",
                         "        if(!directOn || directBoot || nxBootPending)return;", "boot already requested")
    text = _replace_once(text, "        native_legacy_swap_timeouts=native_legacy_swap_timeouts+1;",
                         """        native_legacy_swap_timeouts=native_legacy_swap_timeouts+1;
        if(latchRequest) {
            directToBoot();
            directOn=false;
        }""", "cancel stalled scanout")
    # Unlike sheng's direct path, the staged source is not a DPU slot.
    # Test the actual IOSurface pages below, never the destination splash page.
    text = _replace_once(text, "const bool useE1Query=(&native_adreno_surface_fence!=nullptr) && (slot!=nullptr);",
                         "const bool useE1Query=false;", "global fences")
    # This board uses a software IOInterruptEventSource. An unlock or a
    # successful wait is a reason to poll, never proof that the next swap
    # is complete. Keep the existing boot switch for timer-only comparisons.
    text = _replace_once(text, "gopFenceIrq=(irqMode!=0);",
                         "gopFenceIrq=(irqMode!=0 && nxSplash);", "display wake switch")
    text = _replace_once(text, "        static_cast<NativeLegacyDisplay *>(owner)->fenceTick(true);",
                         """        auto *d=static_cast<NativeLegacyDisplay *>(owner);
        const unsigned hint=nx769j_display_consume(d);
        if(!hint || !d->fenceWatchArmed || !d->fenceFor || d->gpuRequest || d->nxOffered) {
            ++d->nxWakeStale;
            return;
        }
        if(hint==1)++d->nxWakeLock;else ++d->nxWakeFence;
        d->fenceTick(true);""", "consume software wake")
    text = _replace_once(text, "if(&native_adreno_register_display_wake)native_adreno_register_display_wake(nullptr,nullptr);",
                         "if(fenceWakeSource && &native_adreno_register_display_wake)native_adreno_register_display_wake(nullptr,this);",
                         "detach wake context")
    text = _replace_once(text, "gopFenceIrq && known && fenceCaptured && fenceWakeSource",
                         "gopFenceIrq && ((known && fenceCaptured) || detail[2]==1) && fenceWakeSource",
                         "watch contention and completion")
    text = _replace_once(text, """            fenceWatchArmed=true;
            native_adreno_arm_display_watch(e1SurfTarget[0],e1SurfTarget[1],fenceTarget,useSurf);
            fenceTimer->setTimeoutUS(12000);""",
                         """            fenceWatchArmed=true;
            ++nxWakeArms;
            native_adreno_arm_display_watch(e1SurfTarget[0],e1SurfTarget[1],known?fenceTarget:0,useSurf);
            const bool interactive=directOn && nxSplash && !fenceSlow && ns<30000000ull;
            if(interactive && vsyncHz==120 && (nx769j_hot_profile()&2u))
                fenceTimer->setTimeoutUS(known?80:100);
            else fenceTimer->setTimeoutUS(interactive?(known?150:175):(known?400:200));""", "bound the software wake fallback")
    # Owner counts require nx769j-gpu-diag=1. The pinned Adreno740 provider
    # reports state 0 before publication, 1 for busy, 2 for a valid snapshot
    # and 3 for a failed query. The CPU-only board stub also reports 0.
    text = _replace_once(text, "        if(known && !fenceCaptured) {",
                         """        if(!known && !detail[2] && !fenceCaptured && !fenceSince) {
            fenceFor=nullptr;
            *outE1={};
            gpuTraceEvent(GpuTraceDisplayFence,0,traceId(request),0,0,0,0,0,0,0,0);
            return true;
        }
        if(known && !fenceCaptured) {""", "unpublished GPU")
    text = _replace_once(text, "    bool traceGpuComplete=false;", """    bool traceGpuComplete=false;
    unsigned nxFenceFrames=0,nxBusy=0,nxIdleHits=0,nxQueries=0,nxClear=0,nxPending=0;
    unsigned nxKnownTickets=0,nxNarrowed=0;
    unsigned nxSingleWait=0,nxWalkReady=0;
    unsigned nxWakeArms=0,nxWakeLock=0,nxWakeFence=0,nxWakeStale=0;""",
                         "display fence counters")
    text = _replace_once(text, "E1Snapshot *outE1=nullptr) {",
                         "E1Snapshot *outE1=nullptr,IOMemoryDescriptor *source=nullptr) {",
                         "staged fence descriptor")
    text = _replace_once(text, "        if(known && !fenceCaptured) {",
                         """        if(!known && detail[2]==1) {
            ++nxBusy;
            uint32_t idle=0;
            if(gopSurfaceFence && nxSplash && nx769j_display_idle(&idle)) {
                ++nxIdleHits;
                submitted=retired=idle;
                known=true;
            }
        }
        const bool capture=known && !fenceCaptured;
        if(capture) {""", "idle proof during lock contention")
    ready = "const bool ready=(gopSurfaceFence && e1HaveSurf)?surfDone:globalDone;"
    text = _replace_once(text, ready, """bool ready=(gopSurfaceFence && e1HaveSurf)?surfDone:globalDone;
        // One bounded lookup per swap, outside the GPU lock. If any import
        // is unresolved, preserve the original frozen target and poll it.
        // When exactly one fence is outstanding, wait for it. The last
        // R71 run did not clear or narrow a single writer query. Walking
        // 5,425 pages just to rediscover a single job stalls the work loop.
        if(!ready && capture && directOn && nxSplash && gopSurfaceFence &&
           source && directPages && submitted-retired==1u) {
            ++nxSingleWait;
        } else if(!ready && capture && gopSurfaceFence && nxSplash && source && directPages) {
            ++nxQueries;
            uint32_t writer=fenceTarget;
            if(nx769j_surface_ticket(source,directPages,fenceTarget,&writer) &&
               (!writer || int32_t(writer-fenceTarget)<=0)) {
                ++nxKnownTickets;
                if(!writer) {++nxClear;ready=true;}
                else if(writer!=fenceTarget) {
                    ++nxNarrowed;
                    fenceTarget=writer;
                    ready=int32_t(retired-writer)>=0;
                }
            }
            // The producer may have completed during prepare/lookup. Read
            // the global retired prefix again without moving our target.
            if(!ready && directOn && &native_adreno_fences_detail) {
                uint32_t newer=0,prefix=0,proof[3]={};
                if(native_adreno_fences_detail(&newer,&prefix,proof) &&
                   int32_t(newer-fenceTarget)>=0 && int32_t(prefix-fenceTarget)>=0) {
                    retired=prefix;
                    ++nxWalkReady;
                    ready=true;
                }
            }
        }
        if(known && !ready)++nxPending;
        if(ready && (++nxFenceFrames<=3 || !(nxFenceFrames%64))) {
            IOLog("NX769J TICKET n=%u queried=%u known=%u narrowed=%u clear=%u\\n",
                  nxFenceFrames,nxQueries,nxKnownTickets,nxNarrowed,nxClear);
            IOLog("NX769J FENCE n=%u busy=%u idle=%u queries=%u clear=%u pending=%u\\n",
                  nxFenceFrames,nxBusy,nxIdleHits,nxQueries,nxClear,nxPending);
        }""", "per-source writer fence")
    # A rejected DPU handoff still leaves the CPU reading compositor surfaces.
    # Keep the fence timer until stop() even when the latch timer cannot start.
    text = _replace_once(text, NEW_START, """if(!primary)return;
        IOWorkLoop *loop=getWorkLoop();
        if(!loop)return;
        fenceTimer=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::fenceFired);
        if(!fenceTimer || loop->addEventSource(fenceTimer)!=kIOReturnSuccess) {
            OSSafeReleaseNULL(fenceTimer);
            return;
        }
        """ + NEW_START, "GOP fence timer")
    text = _replace_once(text, """        IOWorkLoop *loop=getWorkLoop();
        latchTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::latchFired):nullptr;
        fenceTimer=loop?IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::fenceFired):nullptr;
        if(!mdpMap || !directPages || !latchTimer || !fenceTimer || loop->addEventSource(fenceTimer)!=kIOReturnSuccess || loop->addEventSource(latchTimer)!=kIOReturnSuccess) {
            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);OSSafeReleaseNULL(fenceTimer);""",
                         """        latchTimer=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::latchFired);
        if(!mdpMap || !directPages || !latchTimer || loop->addEventSource(latchTimer)!=kIOReturnSuccess) {
            OSSafeReleaseNULL(mdpMap);OSSafeReleaseNULL(latchTimer);""", "independent latch timer")
    # A busy provider must not be mistaken for a completed render. Bound timer
    # retries on GOP and leave the head to the family's normal timeout handling.
    text = _replace_once(text, "        const bool useIrq=gopFenceIrq &&",
                         """        if(!fenceTimer || (!directOn && fenceSlow))return false;
        const bool useIrq=gopFenceIrq &&""", "GOP retry bound")
    # Global progress does not require a mapped DPU slot. Check once before
    # even the diagnostic centre-pixel read, regardless of presentation mode.
    surface = """        noteSurface(surface,memory);
        const uint32_t format=native_legacy_surface_format(surface),planes=native_legacy_surface_planes(surface);"""
    text = _replace_once(text, surface, """        if(!gpuWrote(request,nullptr,&pendingE1)) {
            transferred=fenceTimer && (directOn || !fenceSlow);
            if(!transferred)native_legacy_transfer_observed(kIOReturnNotReady,request,0);
            return;
        }
""" + surface, "fence before surface access")
    text = _replace_once(text, "            if(!gpuWrote(request,slot>=0?&directSlots[slot]:nullptr,&pendingE1)) {transferred=true;return;}\n",
                         "", "single global fence")
    text = _replace_once(text, "    void startDirect() {", "public:\n" + STAGING.read_text(encoding="utf-8") +
                         "\n" + STAGING.with_name("Nx769jDirectTarget.inc").read_text(encoding="utf-8") +
                         "\n" + STAGING.with_name("Nx769jOverlap.inc").read_text(encoding="utf-8") +
                         "\nprivate:\n    void startDirect() {", "staging buffers")
    text = _replace_once(text, "    uint64_t validatedAtMach[8];",
                         "    uint64_t nxHid[8];\n    uint64_t validatedAtMach[8];", "touch stamp")
    for index in ("i", "0"):
        anchor = f"validatedAtMach[{index}]=mt;"
        text = _replace_once(text, anchor, anchor + f"nxHid[{index}]=nx769j_last_touch_abs();",
                             "validated touch")
    text = _replace_once(text, "        if(!gpuWrote(request,nullptr,&pendingE1)) {",
                         """        nxEnter(request);
        if(!gpuWrote(request,nullptr,&pendingE1,memory)) {""", "fence entry")
    text = _replace_once(text, "        noteSurface(surface,memory);\n        const uint32_t format=",
                         """        nxFenceDone=mach_absolute_time();
        noteSurface(surface,memory);
        const uint32_t format=""", "fence end")
    # This port never offers the fallback boot buffer. Only a completed
    # conversion into the private target can reach a three-slot flip.
    begin = text.index("        if(!gpuBypass && native_legacy_gpu_offer(")
    end = text.index("        // Surfaces may be write-combined", begin)
    text = text[:begin] + text[end:]
    text = _replace_once(text, "        nxRate.posted=latchStart;\n        armLatchTimer(true);",
                         """        nxRate.posted=latchStart;
        nxReview=0;
        nxPosted={request,validatedMachAt(request)};
        armLatchTimer(true);
        if(nxSplash)nxTryNext();""", "offer queued successor after flip")
    text = _replace_once(text, "        nxRateComplete(mach_absolute_time(),frame);",
                         """        nxRateComplete(mach_absolute_time(),frame);
        if(nxSplash && pendingSlot>=0 && pendingSlot<3 && nxMaps[pendingSlot])
            nx769j_check_pixels(unsigned(pendingSlot),static_cast<const volatile uint32_t *>(nxDestination(unsigned(pendingSlot))),true);
        if(nxConfirmed<3 || !((nxConfirmed+1)%64)) {
            IOLog("NX769J PACE n=%u single=%u fresh=%u nudges=%u staged=%u coarse=%u fine=%u unphased=%u\\n",
                  nxConfirmed+1,nxSingleWait,nxWalkReady,nxNudges,nxRevisited,
                  nxCoarseChecks,nxFineChecks,nxUnsyncedChecks);
            IOLog("NX769J WAKE n=%u source=%u arms=%u lock=%u fence=%u timer=%llu stale=%u\\n",
                  nxConfirmed+1,unsigned(fenceWakeSource!=nullptr),nxWakeArms,nxWakeLock,nxWakeFence,
                  (unsigned long long)native_legacy_e1_stats[13],nxWakeStale);
            IOLog("NX769J STAGE n=%u eligible=%u offered=%u early=%u late=%u aborted=%u\\n",
                  nxConfirmed+1,nxEligible,nxOffers,nxEarly,nxLate,nxAborted);
            IOLog("NX769J GUARD n=%u armed=%u confirmed=%u drops=%u activate=%u recovered=%u\\n",
                  nxConfirmed+1,nxGuardArms,nxGuardHits,nxGuardDrops,nxActivateFaults,nxActivateRecovered);
        }""", "staging metrics")
    text = _replace_once(text, "    void tryStageNext() {", """    void tryStageNext() {
        if(nxSplash) {nxTryNext();return;}""", "splash overlap")
    text = _replace_once(text, "        if(stagedRequest && !stagedReady) {",
                         """        if(nxNext.request) {nxAdvance();return;}
        if(stagedRequest && !stagedReady) {""", "overlap timer")
    text = _replace_once(text, "    void latchTick() {",
                         """    void latchTick() {
        if(nxHeld.head.request) {
            const auto held=nxHeld;
            if(snapshotPin.active() && nxHeldLive()) {
                if(nxHoldRetire(held.head.request,held.confirmed))latchTimer->setTimeoutUS(1000);
                return;
            }
            if(!nxHeldLive()) {
                IOLog("NX769J GUARD stage=stale attempt=%u head=%u valid=%u\\n",
                      held.attempts,unsigned(pendingSwapRequest()==held.head.request),
                      unsigned(isValidated(held.head.request)));
                return;
            }
            if(!retireSwap(held.head.request,true,held.confirmed)) {
                if(nxHoldRetire(held.head.request,held.confirmed))latchTimer->setTimeoutUS(1000);
                return;
            }
            nxHeld={};
            ++nxActivateRecovered;
            IOLog("NX769J GUARD stage=recovered attempt=%u\\n",held.attempts);
            if(nxResume())return;
            transferred=false;
            timedKickDeferred=false;
            kickSwapQueue();
            return;
        }""", "retry only a confirmed parked retirement")
    text = _replace_once(text, "        const int prevShown=shownSlot;",
                         """        nxDropGuard();
        const int prevShown=shownSlot;""", "cancel parked check after latch proof")
    text = _replace_once(text, "        if(!retireSwap(request,true,confirmedTime))return;",
                         """        if(nxSplash && (nxPosted.request!=request || !nxSameHead(nxPosted))) {
            (void)nxHoldRetire(request,confirmedTime);
            return;
        }
        if(!retireSwap(request,true,confirmedTime)) {
            if(nxHoldRetire(request,confirmedTime))latchTimer->setTimeoutUS(1000);
            return;
        }
        if(nxResume())return;""", "overlap latch")
    text = _replace_once(text, "                if(d->retireSwap(req,true,rel.retireTime)) {",
                         """                if(d->nxSplash && (d->nxPosted.request!=req || !d->nxSameHead(d->nxPosted))) {
                    (void)d->nxHoldRetire(req,rel.retireTime);
                    return kIOReturnSuccess;
                }
                if(d->retireSwap(req,true,rel.retireTime)) {
                    if(d->nxResume())return kIOReturnSuccess;""", "overlap snapshot")
    text = _replace_once(text, """                }
            } else if(rel.rekick && !d->transferred) {""",
                         """                } else if(d->latchTimer && d->nxHoldRetire(req,rel.retireTime)) {
                    d->latchTimer->setTimeoutUS(1000);
                }
            } else if(rel.rekick && !d->transferred) {""", "confirmed snapshot retry")
    text = _replace_once(text, "    void fenceTick(bool fromIrq=false) {",
                         """    void fenceTick(bool fromIrq=false) {
        if(gpuRequest && nxOffered) {
            uint64_t ns=0;
            absolutetime_to_nanoseconds(mach_absolute_time()-nxOffered,&ns);
            if(ns<250000000ull){fenceTimer->setTimeoutUS(unsigned((250000000ull-ns)/1000)+1);return;}
            nxDraining=true;
            finishGpuSwap(kIOReturnTimeout);
            return;
        }""", "bounded presenter wait")
    text = _replace_once(text, "        if(fromIrq) {",
                         """        if(!fromIrq && nxPollGuard([this] { latchTick(); }))return;
        if(fromIrq) {""", "parked successor check")
    text = _replace_once(text, "    void finishGpuSwap(int status) {",
                         """    void finishGpuSwap(int status) {
        if(nxDraining && !gpuRequest) {
            // A late reply belongs to a discarded frame. The private buffer
            // is reusable only after the worker has acknowledged completion.
            if(status)nx769j_gc_disable();
            IOLog("NX769J GC drained status=0x%x\\n",status);
            nxDraining=false;
            return;
        }""", "discard stale reply")
    text = _replace_once(text, "        gpuRequest=nullptr;\n        if(gpuRetired) {",
                         """        gpuRequest=nullptr;
        if(nxOffered) {
            fenceTimer->cancelTimeout();
            nxOffered=0;
            nxFinishLease(status);
            if(nxNext.request) {nxReply(request,status);return;}
            nxGpuDone=mach_absolute_time();
            if(request!=pendingSwapRequest() || !isValidated(request) ||
               request!=nxHead || nxValidated!=validatedMachAt(request)) {
                nxDelivered=-1;transferred=false;nxGpuDone=0;kickSwapQueue();return;
            }
            if(!status && nxShowResult(request))return;
            IOLog("NX769J GC fallback status=0x%x target=%u\\n",status,unsigned(nx769j_gc_target()!=nullptr));
            if(!nxDraining)nx769j_gc_disable();
            transferred=false;nxGpuDone=0;kickSwapQueue();return;
        }
        if(gpuRetired) {""", "completed BGRA")
    text = _replace_once(text, "        gpuRequest=nullptr;gpuRetired=false;transferred=false;pendingSwapTime=0;",
                         """        nxResetGuard();
        nxFinishLease(kIOReturnAborted);
        nxCancelNext();
        if(nxOffered){nx769j_gc_disable();nxOffered=0;}
        gpuRequest=nullptr;gpuRetired=false;transferred=false;pendingSwapTime=0;""", "cancel conversion")
    text = _replace_once(text, "        ++directClock;", """        if(nxSplash || !surface || !memory || !memory->getLength() ||
           memory->getLength()>8192ull*4096 || !nxReady())return -1;
        ++directClock;""", "slot size")
    text = _replace_once(text, "if(int(k)==shownSlot || int(k)==pendingSlot || int(k)==stagedSlot || snapshotPin.isPinnedSlot(int(k)))continue;",
                         "if(!nxIdle(k))continue;", "active scanout")
    text = _replace_once(text, "            slot.memory->complete();OSSafeReleaseNULL(slot.memory);OSSafeReleaseNULL(slot.surface);",
                         "            if(!nxReleaseSlot(unsigned(pick)))return -1;", "unmap before release")
    text = _replace_once(text, "if(!pa || (pa&0xfff) || !length){ok=false;break;}",
                         """const IOByteCount left=memory->getLength()-offset;
            if(length>left)length=left;
            if(!pa || (pa&0xfff) || !length || (length<left && (length&4095u)) ||
               pa>UINT64_MAX-length || (length+4095u)/4096u>8192u-count){ok=false;break;}""", "page bounds")
    text = _replace_once(text, "        if(directOn && !half && !gpuBypass && latchRequest)stat(5);",
                         """        if(nxSplash && directOn && !gpuBypass && !latchRequest &&
           format==0x42475241 && !planes &&
           nxPresentPixels(request,memory,sourceStride,width,height,false))return;
        if(half && directOn && !gpuBypass && !latchRequest && nxReady()) {
            if(nxPresentHalf(request,memory,sourceStride,width,height))return;
        }
        if(directOn && !half && !gpuBypass && latchRequest)stat(5);""", "half presentation")
    text = _replace_once(text, "            if(nxPresentHalf(request,memory,sourceStride,width,height))return;",
                         """            if(nxSplash && !nxDraining && fenceTimer && nx769j_gc_target() &&
               width==1116 && height==2480 && sourceStride>=8928 && sourceStride<=UINT32_MAX/height &&
               sourceStride*(height-1)+8928<=memory->getLength() &&
               nxOfferFrame(memory,sourceStride)) {
                gpuRequest=request;gpuRetired=false;transferred=true;
                nxOffered=mach_absolute_time();
                fenceTimer->setTimeoutUS(250000);
                return;
            }
            if(nxPresentHalf(request,memory,sourceStride,width,height))return;""", "GPU conversion")
    # Stop must not revoke the request outside the work-loop gate while
    # its completion or a posted wake is validating the same pointer.
    text = _replace_once(text, """        transferred=false;for(unsigned i=0;i<8;++i){validated[i]=nullptr;validatedAt[i]=0;validatedAtMach[i]=0;traceRequestIds[i]=0;}
        gpuRequest=nullptr;gpuRetired=false;
""", "", "move cancellation to the work loop")
    text = _replace_once(text, "            d->disarmFenceWatch();",
                         """            d->disarmFenceWatch();
            if(d->fenceTimer)d->fenceTimer->cancelTimeout();
            if(d->latchTimer)d->latchTimer->cancelTimeout();
            d->nxResetGuard();
            d->nxFinishLease(kIOReturnAborted);
            d->nxCancelNext();
            if(d->nxOffered){nx769j_gc_disable();d->nxOffered=0;}
            d->gpuRequest=nullptr;d->gpuRetired=false;d->transferred=false;
            d->nxHead=nullptr;d->nxDelivered=-1;
            for(unsigned i=0;i<8;++i) {
                d->validated[i]=nullptr;d->validatedAt[i]=0;d->validatedAtMach[i]=0;
                d->traceRequestIds[i]=0;d->nxHid[i]=0;
            }""", "cancel queued conversion")
    text = _replace_once(text, "        primary=false;IOMobileFramebufferLegacy::stop(provider);",
                         "        nxStopScanout();\n        primary=false;IOMobileFramebufferLegacy::stop(provider);",
                         "release scanout")
    if "for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova" in text:
        raise ValueError("NX769J direct scanout still programs two pipes")
    return text
