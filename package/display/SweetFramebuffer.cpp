/*
 * Built-in IOMobileFramebuffer for SWEET: the ABL's continuous-splash
 * framebuffer (1080x2400 a8r8g8b8 in RAM, the panel scans it out by
 * itself) as the main display, driven by CoreAnimation's CPU renderer.
 *
 * IOMobileFramebuffer.framework (iOS 16.7) counts /arm-io children with
 * device_type "display-subsystem", waits for that many services matching
 * IOServiceMatching("IOMobileFramebuffer"), opens each with type 0 and
 * reads canvas-width/canvas-height from the service's provider. The class
 * here (AppleCLCD, an IOMobileFramebuffer) matches the /arm-io/disp0 nub.
 *
 * User client selectors used by CoreAnimation:
 *   3  GetLayerDefaultSurface [layer, ?] -> [IOSurface port name]
 *   4  SwapBegin -> [swap id]
 *   5  SwapEnd, struct 0x46c: +0x50 swap id, +0x54 IOSurface id per layer
 *      (4 layers), +0x64 rect a / +0xc4 rect b per layer (int x,y,w,h),
 *      +0x104 enabled layer mask
 *   6  SwapWait, 7 GetID, 8 GetDisplaySize -> [w, h], 18 IsMainDisplay,
 *   28 GetDotPitch, 72 Enable/DisableNotifications [func, refcon, type, 0]
 * Everything else is accepted and logged once.
 *
 * SwapEnd copies the enabled layers' surfaces into the panel memory (no
 * scaling, CPU copy). Vsync (notification type 5) is a 60 Hz timer that
 * sends (count, mach_absolute_time, 0) as 32-bit halves to clients that
 * enabled it, through the port they registered (IOConnectSetNotificationPort).
 *
 * The panel memory itself is published as an IOSurface and returned as the
 * default framebuffer surface. The kernel text console keeps drawing over
 * the GUI by default. With sweetfb_noconsole=1, the first copied layer
 * takes the panel from the console. Serial and panic output stay active.
 */
#include "SweetSurface.h"
#include "Nx769jSelectorLog.h"
#include "../usb/Nx769jScreenshot.h"
extern "C" void houji_surface_use_report(void);
#include "HoujiSurfaceAcquire.h"
#include <IOKit/IOBufferMemoryDescriptor.h>

extern "C" void nx769j_console_handoff(void);

#if defined(SWEET)
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/system.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include "HoujiFrameQueue.h"
#ifdef NX769J_RESIDENT_IO
#include "Nx769jSurfaceUse.h"
#include "Nx769jCopyTrace.h"
extern "C" uint32_t nx769j_ui_trace_active(void);
extern "C" bool nx769j_touch_busy(void);
extern bool nx769j_sweet_surface_start(IOService *);
extern "C" unsigned native_legacy_refresh_hz(void);
extern "C" void nx769j_display_client_opened(void);
extern "C" bool nx769j_resident_present(IOMemoryDescriptor *, uint64_t, uintptr_t, uintptr_t,
    bool, nx769j_resident::CopyTrace *, uint64_t, IOInterruptEventSource *);
extern "C" uint64_t nx769j_resident_producer_retry(IOInterruptEventSource *);
extern "C" bool nx769j_resident_flip_pending(void);
extern "C" nx769j_resident::FlipAction nx769j_resident_flip_poll(void);
extern "C" bool nx769j_resident_recheck_pending(void);
extern "C" uintptr_t nx769j_resident_capture(uintptr_t);
extern "C" int nx769j_resident_copy_ready(void);
extern "C" bool nx769j_is_current_presenter(void);
extern "C" bool nx769j_producer_snapshot(uint64_t *, uint64_t *, uint64_t *);
extern "C" void nx769j_swap_edge(bool, uint32_t, uint64_t);
extern "C" void nx769j_swap_probe(uint32_t, bool);
extern "C" int nx769j_resident_claim_panel(void);
#define NX_RESIDENT_FULLSCREEN 1
#include "../usb/Nx769jBootLog.h"
#include "../usb/Nx769jEarlyConsole.h"
extern "C" unsigned char iso_font[4096];
extern "C" struct nx_early_console nx769j_cdc_mailbox;

namespace {
// AppleCLCD owns the existing mapping. The first frame requests a permanent
// stop and retries on its next tick if a paint is still draining.
enum : unsigned { BootPainting = 1, BootStopped = 2 };
static unsigned bootOwner;
static nx_boot_log bootLog;
static bool claimBootPanel()
{
    if (!nx769j_resident_claim_panel()) return false;
    return !(__atomic_fetch_or(&bootOwner, BootStopped, __ATOMIC_ACQ_REL) & BootPainting);
}

static bool bootContains(const char *line, const char *key)
{
    for (; *line; ++line) {
        unsigned n = 0;
        while (key[n] && line[n] == key[n]) ++n;
        if (!key[n]) return true;
    }
    return false;
}

static void bootConsole(void *context, wait_result_t)
{
    auto *pixels = static_cast<volatile uint32_t *>(context);
    auto &mail = nx769j_cdc_mailbox;
    unsigned cursor = 0, serial = 0, stage = 17, paints = 0;
    nx_boot_line(&bootLog, "17 XNU  /  AppleCLCD 1116 x 2480");
    while (!(__atomic_load_n(&bootOwner, __ATOMIC_ACQUIRE) & BootStopped)) {
        const unsigned end = __atomic_load_n(&mail.head, __ATOMIC_ACQUIRE);
        if (end - cursor > NX_EARLY_BYTES / 2) {
            cursor = end - NX_EARLY_BYTES / 2;
            bootLog.skip = 1;
            bootLog.length = 0;
        }
        while (cursor != end) {
            const auto ch = __atomic_load_n(&mail.text[cursor++ & (NX_EARLY_BYTES - 1)], __ATOMIC_RELAXED);
            const unsigned before = bootLog.serial;
            nx_log_byte(&bootLog, ch);
            if (before == bootLog.serial) continue;
            const char *line = bootLog.lines[(bootLog.next + NX_LOG_ROWS - 1) % NX_LOG_ROWS];
            if (stage < 18 && bootContains(line, "OwnerData checkpoint=") && bootContains(line, "valid=1")) stage = 18;
            if (stage < 19 && bootContains(line, "name=launchd ")) stage = 19;
            if (bootContains(line, "name=SpringBoard ")) stage = 20;
        }
        if (serial != bootLog.serial) {
            unsigned expected = 0;
            if (!__atomic_compare_exchange_n(&bootOwner, &expected, BootPainting, false,
                                              __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) break;
            const char *title = stage == 20 ? "20 SPRINGBOARD  /  WAITING FOR FIRST FRAME" :
                stage == 19 ? "19 LAUNCHD  /  STARTING SYSTEM SERVICES" :
                stage == 18 ? "18 OWNER DATA  /  CHECKPOINT VERIFIED" : "17 XNU  /  DISPLAY READY";
            for (unsigned y = 0; y < NX_BOOT_HEIGHT; ++y) {
                if (__atomic_load_n(&bootOwner, __ATOMIC_ACQUIRE) & BootStopped) break;
                nx_boot_row(pixels + y * NX_BOOT_WIDTH, iso_font, &bootLog, y, title, stage, 0);
            }
            __asm__ volatile("dsb sy" ::: "memory");
            __atomic_fetch_and(&bootOwner, ~BootPainting, __ATOMIC_RELEASE);
            serial = bootLog.serial;
            ++paints;
        }
        IOSleep(125);
    }
    IOLog("NX769J boot console handoff stage=%u paints=%u lines=%u\n", stage, paints, serial);
    thread_terminate(current_thread());
}
}

#endif
#include <sys/proc.h>

enum {
	kSweetFBGetLayerDefaultSurface  = 3,
	kSweetFBSwapBegin               = 4,
	kSweetFBSwapEnd                 = 5,
	kSweetFBSwapWait                = 6,
	kSweetFBGetID                   = 7,
	kSweetFBGetDisplaySize          = 8,
	kSweetFBIsMainDisplay           = 18,
	kSweetFBGetDotPitch             = 28,
	kSweetFBNotifications           = 72,
};

#define SWEET_FB_SWAP_REC_SIZE          0x46c
#define SWEET_FB_LAYERS                 4
#define SWEET_FB_NOTIFY_TYPES           8
#define SWEET_FB_NOTIFY_VSYNC           5
#define SWEET_FB_VSYNC_US               16667
#define SWEET_FB_DOT_PITCH              458     /* iPhone X logical canvas */
/* NX769J: the canvas is the GOP framebuffer's own size, read in AppleCLCD::start. */
static uint32_t nx769j_canvas_w, nx769j_canvas_h;
#define HOUJI_LOGICAL_W nx769j_canvas_w
#define HOUJI_LOGICAL_H nx769j_canvas_h
static uint64_t houji_fb_copy_bytes, houji_fb_present_ticks, houji_fb_max_present_ticks;
static uint64_t houji_fb_missed_timer_ticks;
static uint64_t houji_fb_callbacks,houji_fb_due_ticks;
static uint64_t houji_fb_copy_wakes,houji_fb_copy_worker_ticks,houji_fb_copy_worker_max_ticks;
static uint64_t houji_fb_started_at,houji_fb_last_notify_at,houji_fb_max_notify_gap;
static uint32_t houji_fb_hz_arg_found,houji_fb_config_hz,houji_fb_flush_every;
static size_t houji_fb_command_line_bytes;
struct HoujiRectObservation { uint32_t sequence,values[15]; };
static HoujiRectObservation houji_fb_rects[8];
static uint32_t houji_fb_rect_count;
struct HoujiColourObservation {uint32_t sequence,values[12];};
static HoujiColourObservation houji_fb_colours[12];
static uint32_t houji_fb_colour_count;
static HoujiColourObservation houji_fb_colour_peaks[SWEET_FB_LAYERS];
static uint64_t houji_fb_colour_frames,houji_fb_colour_purple,houji_fb_colour_zero_alpha;
static void houjiSaveColour(HoujiColourObservation &slot,uint32_t n,const uint32_t *values){
 __atomic_store_n(&slot.sequence,0u,__ATOMIC_RELEASE);
 for(unsigned i=0;i<12;i++)__atomic_store_n(&slot.values[i],values[i],__ATOMIC_RELAXED);
 __atomic_store_n(&slot.sequence,n,__ATOMIC_RELEASE);
}
/* Read 64 points from the already acquired render surface, with the existing
 * GPU fence/issuer guard held. Store only colour counts, never pixels/text. */
static void houjiObserveColours(uint32_t frame,uint32_t layer,SweetSurface*s,uintptr_t src,
 int32_t sx,int32_t sy,int32_t w,int32_t h,int32_t dx,int32_t dy){
 if(w<8 || h<8)return;
 uint32_t opaqueBlack=0,transparentBlack=0,magenta=0,zeroAlpha=0;
 for(unsigned y=0;y<8;y++)for(unsigned x=0;x<8;x++){
  uint32_t ix=(uint64_t(2*x+1)*w)/16,iy=(uint64_t(2*y+1)*h)/16;
  uintptr_t at=src+s->offset+uint64_t(sy+iy)*s->bytesPerRow+uint64_t(sx+ix)*4;
  uint32_t value=*(const volatile uint32_t*)at,alpha=value>>24;
  if(!(value&0xffffffu)){if(!alpha)++transparentBlack;else if(alpha==255)++opaqueBlack;}
  if(!alpha)++zeroAlpha;
  uint32_t blue=value&255,green=(value>>8)&255,red=(value>>16)&255;
  // Broad hue observation includes the owner's pale/dark purple shadows. It
  // can also count intentional wallpaper colours, so is not a corruption test.
  uint32_t low=red<blue?red:blue,high=red>blue?red:blue;
  if(low>=24 && low>green+green/2+8 && high<=low*3)++magenta;
 }
 __atomic_add_fetch(&houji_fb_colour_frames,1ull,__ATOMIC_RELAXED);
 __atomic_add_fetch(&houji_fb_colour_purple,(uint64_t)magenta,__ATOMIC_RELAXED);
 __atomic_add_fetch(&houji_fb_colour_zero_alpha,(uint64_t)zeroAlpha,__ATOMIC_RELAXED);
 if((frame&15) && !magenta)return;
 uint32_t n=__atomic_add_fetch(&houji_fb_colour_count,1u,__ATOMIC_RELAXED);
 auto &slot=houji_fb_colours[(n-1)%12];
 uint32_t values[12]={frame,layer,s->pixelFormat,(uint32_t)w,(uint32_t)h,(uint32_t)dx,(uint32_t)dy,64,opaqueBlack,transparentBlack,magenta,zeroAlpha};
 houjiSaveColour(slot,n,values);
 // The copy workloop is the sole writer. Keep each layer's strongest hue
 // observation for the whole boot, even after the owner changes applications.
 if(layer<SWEET_FB_LAYERS && magenta>__atomic_load_n(&houji_fb_colour_peaks[layer].values[10],__ATOMIC_RELAXED))
  houjiSaveColour(houji_fb_colour_peaks[layer],n,values);
}
static void houjiReportColours(void){
 IOLog("HOUJI COLOUR LIFETIME: surfaces=%llu sampled-points=%llu purple-candidates=%llu alpha-zero=%llu; aggregate only, intentional colours included\n",__atomic_load_n(&houji_fb_colour_frames,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_colour_frames,__ATOMIC_RELAXED)*64,__atomic_load_n(&houji_fb_colour_purple,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_colour_zero_alpha,__ATOMIC_RELAXED));
 for(auto &slot:houji_fb_colour_peaks){
  uint32_t n=__atomic_load_n(&slot.sequence,__ATOMIC_ACQUIRE),v[12];if(!n)continue;
  for(unsigned i=0;i<12;i++)v[i]=__atomic_load_n(&slot.values[i],__ATOMIC_RELAXED);
  if(n!=__atomic_load_n(&slot.sequence,__ATOMIC_ACQUIRE))continue;
  IOLog("HOUJI COLOUR PEAK: n=%u frame=%u layer=%u fmt=%x rect=%ux%u dst=%u,%u samples=%u opaque-black=%u transparent-black=%u purple-candidates=%u alpha-zero=%u; retained across scene changes\n",n,v[0],v[1],v[2],v[3],v[4],v[5],v[6],v[7],v[8],v[9],v[10],v[11]);
 }
 for(auto &slot:houji_fb_colours){
  uint32_t n=__atomic_load_n(&slot.sequence,__ATOMIC_ACQUIRE),v[12];if(!n)continue;
  for(unsigned i=0;i<12;i++)v[i]=__atomic_load_n(&slot.values[i],__ATOMIC_RELAXED);
  if(n!=__atomic_load_n(&slot.sequence,__ATOMIC_ACQUIRE))continue;
  IOLog("HOUJI COLOUR SOURCE: n=%u frame=%u layer=%u fmt=%x rect=%ux%u dst=%u,%u samples=%u opaque-black=%u transparent-black=%u purple-candidates=%u alpha-zero=%u; completed source samples, packed-word counts only\n",n,v[0],v[1],v[2],v[3],v[4],v[5],v[6],v[7],v[8],v[9],v[10],v[11]);
 }
 uint64_t now=mach_absolute_time(),elapsedNs=0,gapNs=0,workerNs=0;
 absolutetime_to_nanoseconds(now-houji_fb_started_at,&elapsedNs);
 absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_max_notify_gap,__ATOMIC_RELAXED),&gapNs);
 absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_copy_worker_max_ticks,__ATOMIC_RELAXED),&workerNs);
 IOLog("HOUJI DISPLAY FINAL: configured-hz=%u callbacks=%llu elapsed-ms=%llu max-notify-gap-us=%llu copy-wakes=%llu max-worker-us=%llu missed=%llu; notification delivery, not measured panel frames\n",houji_fb_config_hz,__atomic_load_n(&houji_fb_callbacks,__ATOMIC_RELAXED),elapsedNs/1000000,gapNs/1000,__atomic_load_n(&houji_fb_copy_wakes,__ATOMIC_RELAXED),workerNs/1000,__atomic_load_n(&houji_fb_missed_timer_ticks,__ATOMIC_RELAXED));
}
static void houjiObserveRect(uint32_t frame,uint32_t layer,uint32_t id,uint32_t width,uint32_t height,uint32_t format,const uint8_t *a,const uint8_t *b) {
 uint32_t v[15]={frame,layer,id,width,height,format};memcpy(&v[6],a,16);memcpy(&v[10],b,16);
 bool scale=v[8]&&v[9]&&v[12]&&v[13]&&(v[8]!=v[12]||v[9]!=v[13]);
 bool crop=int32_t(v[6])<0||int32_t(v[7])<0||int32_t(v[10])<0||int32_t(v[11])<0;
 if(!scale&&!crop)return;v[14]=(scale?1u:0u)|(crop?2u:0u);
 uint32_t n=__atomic_add_fetch(&houji_fb_rect_count,1u,__ATOMIC_RELAXED);auto &slot=houji_fb_rects[(n-1)%8];
 __atomic_store_n(&slot.sequence,0u,__ATOMIC_RELEASE);
 for(unsigned i=0;i<15;i++)__atomic_store_n(&slot.values[i],v[i],__ATOMIC_RELAXED);
 __atomic_store_n(&slot.sequence,n,__ATOMIC_RELEASE);
}
static void houjiReportRects(void) {
 for(unsigned slot=0;slot<8;slot++){
  auto &s=houji_fb_rects[slot];uint32_t n=__atomic_load_n(&s.sequence,__ATOMIC_ACQUIRE),v[15];if(!n)continue;
  for(unsigned i=0;i<15;i++)v[i]=__atomic_load_n(&s.values[i],__ATOMIC_RELAXED);
  if(n!=__atomic_load_n(&s.sequence,__ATOMIC_ACQUIRE))continue;
  IOLog("HOUJI DISPLAY RECT: n=%u frame=%u layer=%u surface=%u %ux%u fmt=%x src=%d,%d,%u,%u dst=%d,%d,%u,%u flags=%u; observed record only\n",n,v[0],v[1],v[2],v[3],v[4],v[5],int32_t(v[6]),int32_t(v[7]),v[8],v[9],int32_t(v[10]),int32_t(v[11]),v[12],v[13],v[14]);
 }
}

static uint64_t houji_fb_sync_deferred,houji_fb_cache_bytes,houji_fb_cache_ticks,houji_fb_cache_denied;
extern "C" int native_adreno_present_begin_frame(uint32_t);
extern "C" uint32_t native_adreno_present_capture_fence(void);
static uint64_t houji_fb_retired,houji_fb_waits,houji_fb_wait_blocked,houji_fb_wait_timeout,houji_fb_queue_full,houji_fb_queue_peak;
static uint64_t houji_fb_last_wait_id,houji_fb_last_wait_mode,houji_fb_last_wait_ns;
struct HoujiDisplayFrame {
 uint8_t rec[SWEET_FB_SWAP_REC_SIZE]{};
 SweetSurface *surfaces[SWEET_FB_LAYERS]{};
 uint32_t id=0,fence=0;
 bool compositor=false;
#ifdef NX769J_RESIDENT_IO
 nx769j_use::Frame<SWEET_FB_LAYERS> use;
 uint64_t queued = 0;
 uint64_t begin = 0, end = 0, observed = 0, jobs = 0, cpTicks = 0;
 uint32_t gesture = 0, sourceId = 0;
#endif
 void discard() {
#ifdef NX769J_RESIDENT_IO
  use.drop();
#endif
  for(auto *surface:surfaces)if(surface)surface->release();
 }
};
extern "C" void native_adreno_present_end(void);
static bool houjiFramebufferAcquire(SweetSurface*s,uintptr_t src,int32_t sx,int32_t sy,int32_t w,int32_t h,unsigned line){
 if(OSDynamicCast(IOBufferMemoryDescriptor,s->memory)==nullptr)return true; /* other kernel views are already WC */
 uint64_t began=mach_absolute_time();
 for(int32_t y=0;y<h;y++){
  uintptr_t row=src+s->offset+(uint64_t)(sy+y)*s->bytesPerRow+(uint64_t)sx*4;HoujiSurfaceCacheRange range;
  if(!houji_surface_cache_range(src,(size_t)s->memory->getLength(),row,(size_t)w*4,line,&range)){
   __atomic_fetch_add(&houji_fb_cache_denied,1ull,__ATOMIC_RELAXED);return false;
  }
  for(uintptr_t address=range.begin;address<range.end;address+=line)__asm__ volatile("dc civac, %0"::"r"(address):"memory");
 }
 __asm__ volatile("dsb sy":::"memory");
 __atomic_fetch_add(&houji_fb_cache_bytes,(uint64_t)w*h*4,__ATOMIC_RELAXED);
 __atomic_fetch_add(&houji_fb_cache_ticks,mach_absolute_time()-began,__ATOMIC_RELAXED);return true;
}

#define SWEET_FB_FORMAT_BGRA            0x42475241

#ifdef NX769J_RESIDENT_IO
// Match the NX789J IOMFB mode record. These are logical compositor timings.
// Only Nx769jPanelRefresh programs the physical display.
static bool residentMode(IOService *fb, OSDictionary *timing, OSDictionary *horizontal,
                         OSDictionary *vertical, uint32_t hz)
{
	const uint32_t w = HOUJI_LOGICAL_W, h = HOUJI_LOGICAL_H;
	const uint32_t ht = w + 82, vt = h + 82, clock = ht * vt * hz;
	const uint32_t line = uint32_t((uint64_t(vt) * hz << 16) / 1000);
	const uint32_t words[] = {0, ht, w, 32, 42, 8, line, 1, 0,
	    vt, h, 8, 42, 32, hz << 16, 1, 0, clock, 13, 0};
	uint8_t rgb[32] = {8};
	rgb[12] = 16;
	OSData *td = OSData::withBytes(words, sizeof(words));
	OSData *cd = OSData::withBytes(rgb, sizeof(rgb));
	OSDictionary *color = OSDictionary::withCapacity(12);
	OSDictionary *layers = OSDictionary::withCapacity(1);
	OSArray *colors = OSArray::withCapacity(1);
	bool ok = td && cd && color && layers && colors;
	auto number = [&](OSDictionary *dict, const char *key, uint32_t value) {
		if (!ok) return;
		OSNumber *n = OSNumber::withNumber(value, 32);
		ok = n && dict->setObject(key, n);
		OSSafeReleaseNULL(n);
	};
	number(horizontal, "Total", ht);
	number(horizontal, "SyncRate", line);
	number(horizontal, "PreciseSyncRate", line);
	number(vertical, "Total", vt);
	number(timing, "ID", 1);
	number(timing, "TimingType", 3);
	number(timing, "ElementType", 0);
	number(timing, "ValidPixelEncodings", 1);
	number(timing, "PreciseAspectRatio", (w << 16) / h);
	number(color, "ID", 1);
	number(color, "ElementType", 1);
	number(color, "Depth", 8);
	number(color, "PixelEncoding", 0);
	number(color, "Colorimetry", 16);
	number(color, "EOTF", 0);
	number(color, "DynamicRange", 0);
	number(color, "SupportsDSC", 0);
	number(color, "Score", 240999);
	number(layers, "MaxNumLayers", 1);
	ok = ok && color->setObject("ElementData", cd) && color->setObject("IsVirtual", kOSBooleanFalse) &&
	    colors->setObject(color) && timing->setObject("ColorModes", colors) &&
	    timing->setObject("IsPreferred", kOSBooleanTrue) && timing->setObject("ElementData", td) &&
	    fb->setProperty("ColorElements", colors) && fb->setProperty("DPTimingModeId", 1ULL, 32) &&
	    fb->setProperty("DisplayWidth", w, 32) && fb->setProperty("DisplayHeight", h, 32) &&
	    fb->setProperty("PixelClock", clock, 64) && fb->setProperty("IOMFBNumLayers", layers) &&
	    fb->setProperty("IOMFBRGBMultiPlaneSupportKey", kOSBooleanFalse) &&
	    fb->setProperty("IOMFBYUVSupportKey", kOSBooleanFalse);
	OSSafeReleaseNULL(colors);
	OSSafeReleaseNULL(layers);
	OSSafeReleaseNULL(color);
	OSSafeReleaseNULL(cd);
	OSSafeReleaseNULL(td);
	return ok;
}
#endif

class IOMobileFramebuffer : public IOService {
	OSDeclareDefaultStructors(IOMobileFramebuffer);
};

OSDefineMetaClassAndStructors(IOMobileFramebuffer, IOService);

class IOMobileFramebufferUserClient;

#ifdef NX769J_RESIDENT_IO
// One boot-lifetime display. Keep the timer on the copy work loop so
// that it shares the same gate as the hardware observation and offer.
static IOTimerEventSource *nxFlipTimer;
static uint64_t nx_rechecks, nx_recheck_signals, nx_early_resumes;
#endif

class AppleCLCD : public IOMobileFramebuffer {
	OSDeclareDefaultStructors(AppleCLCD);

	IOWorkLoop         *fWorkLoop;
	IOTimerEventSource *fVsync;
	IOWorkLoop         *fCopyWorkLoop;
	IOInterruptEventSource *fCopyEvent;
	uint64_t            fVsyncCount;
	uint64_t            fVsyncPeriod, fNextVsync;

	static void vsyncFired(OSObject *owner, IOTimerEventSource *sender);
#ifdef NX769J_RESIDENT_IO
	static void flipFired(OSObject *owner, IOTimerEventSource *sender);
#endif
	static void copyFired(OSObject *owner, IOInterruptEventSource *sender, int count);

public:
	uint64_t      fPhys;
	uint32_t      fWidth, fHeight, fRowBytes;
	int32_t       fOffX, fOffY;
	uintptr_t     fPixels;          /* kernel mapping of the panel memory */
	IOMemoryMap  *fMap;
	SweetSurface *fSurface;         /* the panel memory as an IOSurface */
	IOLock       *fLock;            /* swaps and client list */
	OSArray      *fClients;
	uint32_t      fSwapID;
	bool          fConsoleHandoff = false;
	HoujiFrameQueue<HoujiDisplayFrame,8> fFrames;
#ifdef NX769J_RESIDENT_IO
	nx769j_resident::CopyTrace fCopyTrace;
	nx769j_resident::MotionWindow fMotion;
	nx769j_resident::CopyCadence fCadence;
	nx769j_resident::SwapStarts fStarts;
#endif
	int           fGpuSync=0,fGpuCache=0;
	uint32_t      fCacheLine=64;
	uint32_t      fFlushTicks;    /* vsync ticks between panel copies */
	SweetSurface *fScanout;

	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	void addClient(IOMobileFramebufferUserClient *client);
	void removeClient(IOMobileFramebufferUserClient *client);
	IOReturn swap(const uint8_t *rec, uint64_t entered);
	IOReturn waitSwap(uint32_t id,uint64_t timeoutRaw);
	bool present(const HoujiDisplayFrame &frame);
    uint8_t *fCaptureRGB = nullptr;
};

OSDefineMetaClassAndStructors(AppleCLCD, IOMobileFramebuffer);

/* This board installs one boot-lifetime panel. Retain it only in a capture boot. */
static AppleCLCD *capturePanel;

/* The display owns the only buffer; it is never recycled while USB reads it.
 * If a USB session ends mid-copy, the producer releases it when the copy ends. */
enum CaptureState { Idle, Requested, Copying, Ready, Abandoned };
static unsigned captureState;
static unsigned captureFailures, captureCount;

extern "C" int nx769j_shot_request(void)
{
    unsigned expected = Idle;
    return __atomic_load_n(&capturePanel, __ATOMIC_ACQUIRE) &&
        __atomic_compare_exchange_n(&captureState, &expected, Requested, false,
                                    __ATOMIC_ACQ_REL, __ATOMIC_RELAXED);
}

extern "C" const uint8_t *nx769j_shot_result(void)
{
    if (__atomic_load_n(&captureState, __ATOMIC_ACQUIRE) != Ready) return nullptr;
    return __atomic_load_n(&capturePanel, __ATOMIC_ACQUIRE)->fCaptureRGB;
}

extern "C" unsigned nx769j_shot_state(void)
{
    return __atomic_load_n(&captureState, __ATOMIC_ACQUIRE);
}

extern "C" unsigned long long nx769j_shot_frames(void)
{
    return __atomic_load_n(&houji_fb_retired, __ATOMIC_RELAXED);
}

extern "C" void nx769j_shot_release(void)
{
    unsigned state = __atomic_load_n(&captureState, __ATOMIC_ACQUIRE);
    while (state != Idle && state != Abandoned) {
        if (__atomic_compare_exchange_n(&captureState, &state, state == Copying ? Abandoned : Idle,
                                        false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) break;
    }
}

/* Called only on the display copy workloop, separate from the USB owner. */
static void captureIfRequested(AppleCLCD *fb)
{
    uintptr_t pixels = fb->fPixels;
#ifdef NX769J_RESIDENT_IO
    // Retry on the next tick if a post or a restore is still ambiguous.
    // This work loop cannot issue a new lease during the readback.
    pixels = nx769j_resident_capture(pixels);
    if (!pixels) return;
#endif
    unsigned expected = Requested;
    if (!__atomic_compare_exchange_n(&captureState, &expected, Copying, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) return;
    /* The scanout also holds the firmware console before the first present, so a
     * panel that has not presented yet is still a valid capture target. */
    /* An 8 MiB allocation at display start returned NULL on the handset, so the
     * first request allocates here: workloop context, never the USB owner. */
    if (!fb->fCaptureRGB) {
        fb->fCaptureRGB = static_cast<uint8_t *>(IOMallocData(NX_SHOT_BYTES));
        if (!fb->fCaptureRGB) {
            __atomic_store_n(&captureState, Idle, __ATOMIC_RELEASE);
            if (__atomic_fetch_add(&captureFailures, 1u, __ATOMIC_RELAXED) == 0)
                IOLog("HOUJI FB: capture buffer allocation failed\n");
            return;
        }
        IOLog("HOUJI FB: capture buffer allocated on first request\n");
    }
    uint8_t *out = fb->fCaptureRGB;
    for (unsigned y = 0; y < NX_SHOT_HEIGHT; ++y) {
        const volatile uint32_t *row = reinterpret_cast<const volatile uint32_t *>(
            pixels + (size_t)y * fb->fRowBytes);
        nx_shot_rgb_row(out, row, NX_SHOT_WIDTH);
        out += NX_SHOT_WIDTH * 3u;
    }
    if (__atomic_fetch_add(&captureCount, 1u, __ATOMIC_RELAXED) == 0)
        IOLog("HOUJI FB: first capture from the scanout with %llu retired frames\n",
              __atomic_load_n(&houji_fb_retired, __ATOMIC_RELAXED));
    expected = Copying;
    if (!__atomic_compare_exchange_n(&captureState, &expected, Ready, false,
                                     __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
        __atomic_store_n(&captureState, Idle, __ATOMIC_RELEASE);
    }
}

class IOMobileFramebufferUserClient : public IOUserClient {
	OSDeclareDefaultStructors(IOMobileFramebufferUserClient);

public:
	AppleCLCD          *fFB;
	task_t              fTask;
	mach_port_t         fPorts[SWEET_FB_NOTIFY_TYPES]{};
	bool                fNotificationsClosed = false;
	io_user_reference_t fFunc[SWEET_FB_NOTIFY_TYPES];
	io_user_reference_t fRefcon[SWEET_FB_NOTIFY_TYPES];

	bool initWithTask(task_t owningTask, void *securityID, UInt32 type) APPLE_KEXT_OVERRIDE;
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn registerNotificationPort(mach_port_t port, UInt32 type,
	    io_user_reference_t refCon) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target,
	    void *reference) APPLE_KEXT_OVERRIDE;
	void notify(uint32_t type, const uint64_t *values, uint32_t count);
};

OSDefineMetaClassAndStructors(IOMobileFramebufferUserClient, IOUserClient);

bool
AppleCLCD::start(IOService *provider)
{
	PE_Video video;

	if (!IOService::start(provider)) {
		return false;
	}
	PE_current_console(&video);
	fPhys = video.v_baseAddr;
	fWidth = (uint32_t)video.v_width;
	fHeight = (uint32_t)video.v_height;
	fRowBytes = (uint32_t)video.v_rowBytes;
	/* NX769J: any 32-bit GOP framebuffer the loader handed over (1116x2480, stride 4464 on this panel). */
	if (video.v_depth != 32 || video.v_rotate || fWidth > 4096 || fHeight > 4096) {
		IOLog("NX769J FB: unusable GOP framebuffer %ux%u depth %lu rotate %lu\n", fWidth, fHeight,
		    (unsigned long)video.v_depth, (unsigned long)video.v_rotate);
		return false;
	}
	/*
	 * iOS derives the screen scale from the panel size of the identity it runs
	 * as: 1116x2480 is no iPhone, and FrontBoard then asserts on a 0x scale
	 * ("infxinf@0x (1116x2480/0)"). Render the iPhone X canvas, 1125x2436,
	 * centred on the panel: 4 columns are cropped on the left and right, 22
	 * rows stay black above and below. nx769j_canvas=native keeps the panel size.
	 */
	char canvasMode[16] = "";
	if (PE_parse_boot_argn("nx769j_canvas", canvasMode, sizeof(canvasMode)) && !strcmp(canvasMode, "native")) {
		nx769j_canvas_w = fWidth;
		nx769j_canvas_h = fHeight;
	} else {
		nx769j_canvas_w = 1125;
		nx769j_canvas_h = 2436;
	}
	/* IOMobileFramebuffer.framework reads the canvas size from the nub; the ADT generator does not carry it, so publish it here. */
	{
		uint32_t canvas[2] = { nx769j_canvas_w, nx769j_canvas_h };
		OSData *cw = OSData::withBytes(&canvas[0], sizeof(canvas[0]));
		OSData *ch = OSData::withBytes(&canvas[1], sizeof(canvas[1]));
		if (cw && ch) {
			provider->setProperty("canvas-width", cw);
			provider->setProperty("canvas-height", ch);
		}
		OSSafeReleaseNULL(cw);
		OSSafeReleaseNULL(ch);
	}
	if (fPhys == 0 || fWidth == 0 || fHeight == 0 || fRowBytes < fWidth * 4) {
		IOLog("SWEET FB: no boot framebuffer\n");
		return false;
	}
	/* Native pixel canvas; owned render target is separate from scanout. */
	/* Panel x = canvas x - fOffX, so a positive offset crops and a negative one adds a border. */
	fOffX = ((int32_t)nx769j_canvas_w - (int32_t)fWidth) / 2;
	fOffY = ((int32_t)nx769j_canvas_h - (int32_t)fHeight) / 2;
	fLock = IOLockAlloc();
	fClients = OSArray::withCapacity(4);
	fScanout = sweet_surface_create_physical(fPhys, fWidth, fHeight, fRowBytes, SWEET_FB_FORMAT_BGRA);
	fSurface = sweet_surface_create_buffer(HOUJI_LOGICAL_W,HOUJI_LOGICAL_H,(HOUJI_LOGICAL_W*4+63)&~63u,SWEET_FB_FORMAT_BGRA);
	fPixels = fScanout != NULL ? fScanout->kernelAddress() : 0;
	fWorkLoop = IOWorkLoop::workLoop();
	if (fLock == NULL || fClients == NULL || fPixels == 0 || fWorkLoop == NULL || !fSurface) {
		IOLog("SWEET FB: setup failed\n");
		OSSafeReleaseNULL(fSurface);    /* stays published: also held by the table */
		OSSafeReleaseNULL(fWorkLoop);
		return false;
	}
	fVsync = IOTimerEventSource::timerEventSource(this, &AppleCLCD::vsyncFired);
	if (fVsync == NULL || fWorkLoop->addEventSource(fVsync) != kIOReturnSuccess) {
		IOLog("SWEET FB: no vsync timer\n");
		return false;
	}
	/* The notification timer must never wait for the GPU issuer mutex or the
	 * framebuffer copy. One event-driven consumer owns queue retirement; idle
	 * display periods do not wake a second polling thread. */
	fCopyWorkLoop = IOWorkLoop::workLoop();
	fCopyEvent = IOInterruptEventSource::interruptEventSource(this, &AppleCLCD::copyFired);
	if (!fCopyWorkLoop || !fCopyEvent || fCopyWorkLoop->addEventSource(fCopyEvent) != kIOReturnSuccess) {
		IOLog("HOUJI FB: asynchronous copy event setup failed\n");
		return false;
	}
	fCopyEvent->enable();
	PE_parse_boot_argn("houji_fb_gpu_sync",&fGpuSync,sizeof(fGpuSync));
	PE_parse_boot_argn("houji_fb_gpu_cache",&fGpuCache,sizeof(fGpuCache));
	uint64_t ctr=0;__asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
	fCacheLine=4u<<((ctr>>16)&15);
	if(fCacheLine<16 || fCacheLine>2048)fGpuCache=0;
	uint32_t hz = 60;
	houji_fb_hz_arg_found=PE_parse_boot_argn("sweetfb_hz", &hz, sizeof(hz));
#ifdef NX769J_RESIDENT_IO
	hz = native_legacy_refresh_hz();
#endif
	houji_fb_config_hz=hz;
	houji_fb_command_line_bytes=PE_boot_args()?strnlen(PE_boot_args(),608):0;
	fFlushTicks = (hz == 0 || hz >= 60) ? 1 : 60 / hz;
	houji_fb_flush_every=fFlushTicks;
	const uint32_t notifyHz = hz == 120 ? 120 : 60;
	// Converting a truncated nanosecond period loses one tick at 19.2 MHz.
	uint64_t ticksPerSecond = 0;
	nanoseconds_to_absolutetime(NSEC_PER_SEC, &ticksPerSecond);
	fVsyncPeriod = (ticksPerSecond + notifyHz / 2u) / notifyHz;
#ifdef NX769J_RESIDENT_IO
	if (notifyHz == 120) {
		nxFlipTimer = IOTimerEventSource::timerEventSource(this, &AppleCLCD::flipFired);
		if (nxFlipTimer && fCopyWorkLoop->addEventSource(nxFlipTimer) != kIOReturnSuccess)
			OSSafeReleaseNULL(nxFlipTimer);
	}
#endif
	fNextVsync = mach_absolute_time() + fVsyncPeriod;
	houji_fb_started_at=mach_absolute_time();
	fVsyncCount = 0;
	fVsync->wakeAtTime(fNextVsync);

	setProperty(kIOUserClientClassKey, "IOMobileFramebufferUserClient");
	/* IOMobileFramebuffer.framework matches the service class and also reads
	 * these legacy identity properties before opening type 0. */
	setName("IOMobileFramebuffer");
	setProperty("IOClass", "IOMobileFramebuffer");
	setProperty("IOMobileFramebuffer", kOSBooleanTrue);
	provider->setProperty("IOMobileFramebuffer", kOSBooleanTrue);
	setProperty("external", false);
	setProperty("DisplayPipePlaneBaseAlignment", 64ULL, 32);
	/* Fixed software notification mode. Units match the IOMFB contracts used
	 * by the reference port: TimingElements rates are 16.16 Hz and refresh
	 * intervals are 32.32 seconds, not mach ticks. The panel remains in its
	 * inherited firmware mode; this property does not measure or switch it. */
	OSDictionary *horizontal=OSDictionary::withCapacity(1),*vertical=OSDictionary::withCapacity(3);
	OSDictionary *timing=OSDictionary::withCapacity(5),*refresh=OSDictionary::withCapacity(6);
	OSArray *timings=OSArray::withCapacity(1);
	if(!horizontal || !vertical || !timing || !refresh || !timings){
		OSSafeReleaseNULL(horizontal);OSSafeReleaseNULL(vertical);OSSafeReleaseNULL(timing);OSSafeReleaseNULL(refresh);OSSafeReleaseNULL(timings);
		return false;
	}
	struct NumberProperty {OSDictionary *dictionary;const char *key;uint64_t value;};
	const uint64_t intervalMach = fVsyncPeriod;
	const NumberProperty modeNumbers[]={
		{horizontal,"Active",HOUJI_LOGICAL_W},{vertical,"Active",HOUJI_LOGICAL_H},
		{vertical,"SyncRate",(uint64_t)notifyHz<<16},{vertical,"PreciseSyncRate",(uint64_t)notifyHz<<16},
		{timing,"ID",0},{timing,"Score",100},
		{refresh,"displayMinRefreshInterval",(1ull<<32)/notifyHz},
		{refresh,"displayMaxRefreshInterval",(1ull<<32)/notifyHz},
		{refresh,"displayMinRefreshIntervalMachTime",intervalMach},
		{refresh,"displayMaxRefreshIntervalMachTime",intervalMach},
		{refresh,"displayRefreshStep",0},{refresh,"displayRefreshStepMachTime",0},
	};
	bool modeOK=true;
	for(const auto &v:modeNumbers){OSNumber*n=OSNumber::withNumber(v.value,v.dictionary==refresh?64:32);if(!n){modeOK=false;break;}modeOK=v.dictionary->setObject(v.key,n)&&modeOK;n->release();}
	modeOK=timing->setObject("IsVirtual",kOSBooleanFalse)&&modeOK;
	modeOK=timing->setObject("HorizontalAttributes",horizontal)&&modeOK;
	modeOK=timing->setObject("VerticalAttributes",vertical)&&modeOK;
#ifdef NX769J_RESIDENT_IO
	modeOK=modeOK && residentMode(this,timing,horizontal,vertical,notifyHz);
#endif
	modeOK=timings->setObject(timing)&&modeOK;
	if(modeOK){modeOK=setProperty("TimingElements",timings)&&setProperty("IOMFBDisplayRefresh",refresh);}
	OSSafeReleaseNULL(horizontal);OSSafeReleaseNULL(vertical);OSSafeReleaseNULL(timing);OSSafeReleaseNULL(refresh);OSSafeReleaseNULL(timings);
	if(!modeOK)return false;
    unsigned shot = 0;
    if (PE_parse_boot_argn("nx769j-shot", &shot, sizeof(shot)) && shot == 1 &&
        fWidth == NX_SHOT_WIDTH && fHeight == NX_SHOT_HEIGHT && !(fPixels & 3u) &&
        !(fRowBytes & 3u) && fRowBytes >= NX_SHOT_WIDTH * 4u &&
        (uint64_t)fRowBytes * (NX_SHOT_HEIGHT - 1u) + NX_SHOT_WIDTH * 4u <= fScanout->allocSize) {
        AppleCLCD *expected = nullptr;
        retain();
        if (!__atomic_compare_exchange_n(&capturePanel, &expected, this, false,
                                         __ATOMIC_RELEASE, __ATOMIC_RELAXED)) release();
        else IOLog("HOUJI FB: capture armed for %ux%u, buffer allocated on the first request\n", fWidth, fHeight);
    } else if (shot == 1) {
        IOLog("HOUJI FB: capture disabled, %ux%u stride %u is not the %ux%u capture geometry\n",
              fWidth, fHeight, fRowBytes, NX_SHOT_WIDTH, NX_SHOT_HEIGHT);
    }
#ifdef NX769J_RESIDENT_IO
    if (fPhys == 0xe3940000ULL && fWidth == NX_BOOT_WIDTH && fHeight == NX_BOOT_HEIGHT &&
        fRowBytes == NX_BOOT_WIDTH * 4 && !(fPixels & 3u) &&
        fScanout->allocSize >= uint64_t(fRowBytes) * fHeight &&
        nx769j_cdc_mailbox.magic == NX_EARLY_MAGIC && nx769j_resident_claim_panel()) {
        thread_t worker = THREAD_NULL;
        kern_return_t rc = kernel_thread_start(bootConsole, reinterpret_cast<void *>(fPixels), &worker);
        if (rc == KERN_SUCCESS) thread_deallocate(worker);
        IOLog("NX769J boot console start=%d rows=%u stages=20\n", rc, NX_LOG_ROWS);
    }
#endif
	registerService();
	IOLog("SWEET FB: AppleCLCD %ux%u stride %u at 0x%llx, default surface %u\n",
	    fWidth, fHeight, fRowBytes, fPhys, fSurface->id);
	IOLog("NX769J FB: %ux%u canvas on the %ux%u panel, offset %d,%d\n", nx769j_canvas_w, nx769j_canvas_h, fWidth, fHeight, fOffX, fOffY);
	IOLog("HOUJI FB: notification timer=%u Hz, asynchronous queued copy; inherited panel timing is not measured\n",notifyHz);
	return true;
}

void
AppleCLCD::vsyncFired(OSObject *owner, IOTimerEventSource *sender)
{
	AppleCLCD *fb = (AppleCLCD *)owner;
	uint64_t now = mach_absolute_time();
	uint64_t last=__atomic_exchange_n(&houji_fb_last_notify_at,now,__ATOMIC_RELAXED);
	if(last){uint64_t gap=now-last,maximum=__atomic_load_n(&houji_fb_max_notify_gap,__ATOMIC_RELAXED);
	 while(gap>maximum && !__atomic_compare_exchange_n(&houji_fb_max_notify_gap,&maximum,gap,false,__ATOMIC_RELAXED,__ATOMIC_RELAXED)){}
	}
	uint64_t count = ++fb->fVsyncCount;
	__atomic_add_fetch(&houji_fb_callbacks,1ull,__ATOMIC_RELAXED);
	if(count%fb->fFlushTicks==0)__atomic_add_fetch(&houji_fb_due_ticks,1ull,__ATOMIC_RELAXED);
	uint64_t values[6] = {
		(uint32_t)count, (uint32_t)(count >> 32),
		(uint32_t)now, (uint32_t)(now >> 32),
#ifdef NX769J_RESIDENT_IO
		(uint32_t)fb->fVsyncPeriod, (uint32_t)(fb->fVsyncPeriod >> 32),
#else
		0, 0,
#endif
	};

	IOLockLock(fb->fLock);
	for (unsigned int i = 0; i < fb->fClients->getCount(); i++) {
		IOMobileFramebufferUserClient *client =
		    (IOMobileFramebufferUserClient *)fb->fClients->getObject(i);
		client->notify(SWEET_FB_NOTIFY_VSYNC, values, 6);
	}
 const bool due=(count%fb->fFlushTicks)==0;
 bool flush=fb->fFrames.count() && due;
#ifdef NX769J_RESIDENT_IO
 if(due) fb->fCadence.tick(now, !fb->fFrames.count());
 // An idle compositor can leave the last post awaiting a hardware edge.
 flush = flush || (due && nx769j_resident_flip_pending());
#endif
 IOLockUnlock(fb->fLock);
 if (flush || (__atomic_load_n(&captureState, __ATOMIC_RELAXED) == Requested &&
               __atomic_load_n(&capturePanel, __ATOMIC_ACQUIRE) == fb)) fb->fCopyEvent->interruptOccurred(nullptr,nullptr,0);

	// Absolute deadlines avoid adding the copy duration to every timer period.
	// Skip expired deadlines rather than emitting a burst of stale frames.
	now = mach_absolute_time();
	uint64_t next = fb->fNextVsync + fb->fVsyncPeriod;
	if (next <= now) {
		uint64_t skipped = (now - next) / fb->fVsyncPeriod + 1;
		next += skipped * fb->fVsyncPeriod;
		fb->fVsyncCount += skipped;
		__atomic_add_fetch(&houji_fb_missed_timer_ticks, skipped, __ATOMIC_RELAXED);
	}
	fb->fNextVsync = next;
	sender->wakeAtTime(next);
}

#ifdef NX769J_RESIDENT_IO
void
AppleCLCD::flipFired(OSObject *owner, __unused IOTimerEventSource *sender)
{
 if (!nx769j_resident_recheck_pending()) return;
 __atomic_fetch_add(&nx_recheck_signals, 1ull, __ATOMIC_RELAXED);
 ((AppleCLCD *)owner)->fCopyEvent->interruptOccurred(nullptr,nullptr,0);
}
#endif

void
AppleCLCD::copyFired(OSObject *owner, __unused IOInterruptEventSource *sender, __unused int count)
{
 AppleCLCD *fb=(AppleCLCD *)owner;
#ifdef NX769J_RESIDENT_IO
 using Action = nx769j_resident::FlipAction;
 const auto action = nx769j_resident_flip_poll();
 const uint64_t retry = nx769j_resident_producer_retry(fb->fCopyEvent);
 // One delayed observation, with no new notification or cadence token.
 // A failed arm leaves the ordinary VSync and submit checks in place.
 if (action == Action::CheckAgain && nxFlipTimer &&
     nxFlipTimer->wakeAtTime(mach_absolute_time() + fb->fVsyncPeriod / 2) == kIOReturnSuccess)
  __atomic_fetch_add(&nx_rechecks, 1ull, __ATOMIC_RELAXED);
#endif
 if (__atomic_load_n(&captureState, __ATOMIC_RELAXED) == Requested &&
     __atomic_load_n(&capturePanel, __ATOMIC_ACQUIRE) == fb) captureIfRequested(fb);
 __atomic_add_fetch(&houji_fb_copy_wakes,1ull,__ATOMIC_RELAXED);
 IOLockLock(fb->fLock);
 const HoujiDisplayFrame *head=fb->fFrames.front();
 if(!head){IOLockUnlock(fb->fLock);return;}
#ifdef NX769J_RESIDENT_IO
 if(!fb->fCadence.take()) {
  // A producer wake can continue the first attempt on this retained
  // head only. It cannot give a cadence token to a new swap.
  if (action == Action::Resume) {
   __atomic_fetch_add(&nx_early_resumes, 1ull, __ATOMIC_RELAXED);
  } else if (!retry || retry != head->queued || !head->compositor || fb->fCopyTrace.attempts != 1) {
   IOLockUnlock(fb->fLock);
   return;
  }
 }
#endif
 HoujiDisplayFrame frame=*head; /* queue retains every surface until real copy completion */
 IOLockUnlock(fb->fLock);
 const uint64_t began=mach_absolute_time();
#ifdef NX769J_RESIDENT_IO
 if(frame.queued) fb->fCopyTrace.begin(began);
#endif
 if(fb->present(frame)){
  IOLockLock(fb->fLock);
  const bool retired=fb->fFrames.finish(frame.id);
#ifdef NX769J_RESIDENT_IO
  // The CPU or conversion GPU has finished reading the source. The
  // display retains its distinct output page until a confirmed flip.
  if(retired) {
   frame.use.drop();
   if(!fb->fFrames.count())fb->fCadence.drained();
  }
#endif
  if(retired){__atomic_fetch_add(&houji_fb_retired,1ull,__ATOMIC_RELAXED);IOLockWakeup(fb->fLock,&fb->fFrames,false);}
  IOLockUnlock(fb->fLock);
  if(retired)for(auto *surface:frame.surfaces)if(surface)surface->release();
#ifdef NX769J_RESIDENT_IO
  if(retired && (frame.queued || fb->fMotion.frames)) {
   auto &trace = fb->fCopyTrace;
   auto us=[](uint64_t ticks) {
    uint64_t ns;
    absolutetime_to_nanoseconds(ticks,&ns);
    return (unsigned long long)(ns/1000);
   };
   auto &motion = fb->fMotion;
   const bool tracked = !frame.gesture && frame.queued &&
       motion.append(trace, frame.queued, mach_absolute_time());
   if(motion.frames && (!tracked || motion.frames >= 30)) {
    printf("NX769J MOTION n=%u start_us=%llu last_us=%llu gap_us=%llu queue_us=%llu producer_us=%llu gc_us=%llu copy_us=%llu retire_us=%llu retries=%u\n",
       motion.frames,us(motion.first),us(motion.last),us(motion.maxGap),
       us(motion.queued),us(motion.producer),us(motion.conversion),
       us(motion.copying),us(motion.retirement),motion.retries);
    motion={};
   }
   if(frame.gesture && trace.posted && frame.compositor && frame.end) {
    // q joins this client swap to TL l swap. A posted page may still
    // fail to latch, so do not report a staging store or a display FPS.
    printf("NX769J TL b id=%u swap=%u begin=%llu end=%llu q=%llu observed=%llu jobs=%llu cp=%llu src=%u\n",
       frame.gesture,frame.id,us(frame.begin),us(frame.end),us(frame.queued),us(frame.observed),
       (unsigned long long)frame.jobs,(unsigned long long)frame.cpTicks,frame.sourceId);
   }
   if(frame.gesture && trace.valid(frame.queued)) {
    // n counts all retirements. A gap excludes that interval from rate
    // calculations. This is store completion, never DPU latch evidence.
    const auto n=(unsigned long long)__atomic_load_n(&houji_fb_retired,__ATOMIC_RELAXED);
    if(frame.end && frame.compositor) {
      printf("NX769J TL s id=%u swap=%u n=%llu begin=%llu end=%llu q=%llu store=%llu observed=%llu jobs=%llu cp=%llu\n",
         frame.gesture,frame.id,n,us(frame.begin),us(frame.end),us(frame.queued),us(trace.stored),
         us(frame.observed),(unsigned long long)frame.jobs,(unsigned long long)frame.cpTicks);
    }
    printf("NX769J TL c id=%u n=%llu q=%llu start=%llu ready=%llu copy=%llu us=%llu tries=%u\n",
       frame.gesture,n,
       us(frame.queued),us(trace.first),us(trace.prepared),us(trace.copying),us(trace.stored),trace.attempts);
   }
   trace={};
  }
#endif
 }
 const uint64_t elapsed=mach_absolute_time()-began;
 __atomic_fetch_add(&houji_fb_copy_worker_ticks,elapsed,__ATOMIC_RELAXED);
 uint64_t maximum=__atomic_load_n(&houji_fb_copy_worker_max_ticks,__ATOMIC_RELAXED);
 while(elapsed>maximum && !__atomic_compare_exchange_n(&houji_fb_copy_worker_max_ticks,&maximum,elapsed,false,__ATOMIC_RELAXED,__ATOMIC_RELAXED)){}
}

void
AppleCLCD::addClient(IOMobileFramebufferUserClient *client)
{
	IOLockLock(fLock);
	fClients->setObject(client);
	IOLockUnlock(fLock);
}

void
AppleCLCD::removeClient(IOMobileFramebufferUserClient *client)
{
	IOLockLock(fLock);
	unsigned int i = fClients->getNextIndexOfObject(client, 0);
	if (i != (unsigned int)-1) {
		fClients->removeObject(i);
	}
	IOLockUnlock(fLock);
}

static uint32_t
get32(const uint8_t *p, uint32_t off)
{
	uint32_t v;
	memcpy(&v, p + off, 4);
	return v;
}

static uint32_t sweet_fb_swaps_logged;
static uint64_t sweet_fb_swap_count;
#ifdef NX769J_RESIDENT_IO
static uint64_t nx_idle_dispatches;
// Sample from the preview thread even when the screen stops changing.
extern "C" void nx769j_queue_status(void)
{
    auto read = [](uint64_t &v) { return __atomic_load_n(&v, __ATOMIC_RELAXED); };
    IOLog("NX769J QUEUE swaps=%llu retired=%llu full=%llu timeouts=%llu wakes=%llu missed=%llu\n",
          read(sweet_fb_swap_count), read(houji_fb_retired), read(houji_fb_queue_full),
          read(houji_fb_wait_timeout), read(houji_fb_copy_wakes), read(houji_fb_missed_timer_ticks));
    IOLog("NX769J CADENCE idle_dispatches=%llu\n",read(nx_idle_dispatches));
    IOLog("NX769J RECHECK armed=%llu signals=%llu resumes=%llu\n",
          read(nx_rechecks),read(nx_recheck_signals),read(nx_early_resumes));
}
#endif
static uint64_t houji_fb_present_count;
struct HoujiDisplayHistory {uint32_t sequence;uint64_t values[7];};
static HoujiDisplayHistory houji_fb_history[40];
static uint32_t houji_fb_history_count;
extern "C" void houji_framebuffer_history_report(void) {
 houjiReportColours();
 const uint32_t end=__atomic_load_n(&houji_fb_history_count,__ATOMIC_ACQUIRE);
 const uint32_t first=end>40?end-39:1;
 for(uint32_t n=first;n<=end;n++){
  auto &s=houji_fb_history[(n-1)%40];uint64_t v[7];
  if(__atomic_load_n(&s.sequence,__ATOMIC_ACQUIRE)!=n)continue;
  for(unsigned i=0;i<7;i++)v[i]=__atomic_load_n(&s.values[i],__ATOMIC_RELAXED);
  if(__atomic_load_n(&s.sequence,__ATOMIC_ACQUIRE)!=n)continue;
  IOLog("HOUJI DISPLAY HISTORY: sample=%u up-ms=%llu window-ms=%llu swaps=%llu presents=%llu copy-us=%llu max-us=%llu missed=%llu; CPU copy windows, not panel FPS\n",n,v[0],v[1],v[2],v[3],v[4],v[5],v[6]);
 }
}
extern "C" void houji_framebuffer_counts(uint64_t *swaps, uint64_t *presents)
{
	if (swaps) *swaps = __atomic_load_n(&sweet_fb_swap_count, __ATOMIC_RELAXED);
	if (presents) *presents = __atomic_load_n(&houji_fb_present_count, __ATOMIC_RELAXED);
}

extern "C" void houji_framebuffer_report(void)
{
	static uint64_t previousTime, previousPresents, previousSwaps, previousTicks, previousBytes;
	uint64_t now = mach_absolute_time();
	uint64_t presents = __atomic_load_n(&houji_fb_present_count, __ATOMIC_RELAXED);
	uint64_t swaps = __atomic_load_n(&sweet_fb_swap_count, __ATOMIC_RELAXED);
	uint64_t ticks = __atomic_load_n(&houji_fb_present_ticks, __ATOMIC_RELAXED);
	uint64_t bytes = __atomic_load_n(&houji_fb_copy_bytes, __ATOMIC_RELAXED);
	uint64_t windowNs = 0, presentNs = 0, maximumNs = 0;
	absolutetime_to_nanoseconds(previousTime ? now - previousTime : 0, &windowNs);
	absolutetime_to_nanoseconds(ticks - previousTicks, &presentNs);
	absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_max_present_ticks, __ATOMIC_RELAXED), &maximumNs);
	uint64_t delta = presents - previousPresents;
	if(previousTime && windowNs){
	 uint64_t upNs=0;absolutetime_to_nanoseconds(now,&upNs);
	 const uint64_t v[7]={upNs/NSEC_PER_MSEC,windowNs/NSEC_PER_MSEC,swaps-previousSwaps,delta,delta?presentNs/NSEC_PER_USEC/delta:0,maximumNs/NSEC_PER_USEC,__atomic_load_n(&houji_fb_missed_timer_ticks,__ATOMIC_RELAXED)};
	 const uint32_t n=__atomic_add_fetch(&houji_fb_history_count,1u,__ATOMIC_RELAXED);auto &slot=houji_fb_history[(n-1)%40];
	 __atomic_store_n(&slot.sequence,0u,__ATOMIC_RELEASE);
	 for(unsigned i=0;i<7;i++)__atomic_store_n(&slot.values[i],v[i],__ATOMIC_RELAXED);
	 __atomic_store_n(&slot.sequence,n,__ATOMIC_RELEASE);
	}
	IOLog("HOUJI DISPLAY CONFIG: arg-found=%u hz=%u copy-every=%u cmdline-bytes=%llu callbacks=%llu due=%llu; configured timer, not panel vblank\n",houji_fb_hz_arg_found,houji_fb_config_hz,houji_fb_flush_every,(uint64_t)houji_fb_command_line_bytes,__atomic_load_n(&houji_fb_callbacks,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_due_ticks,__ATOMIC_RELAXED));
	uint64_t workerNs=0,workerMaxNs=0;
	absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_copy_worker_ticks,__ATOMIC_RELAXED),&workerNs);
	absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_copy_worker_max_ticks,__ATOMIC_RELAXED),&workerMaxNs);
	IOLog("HOUJI DISPLAY ASYNC: copy-wakes=%llu worker-us=%llu max-worker-us=%llu; GPU gate and copy waits excluded from notification timer\n",__atomic_load_n(&houji_fb_copy_wakes,__ATOMIC_RELAXED),workerNs/1000,workerMaxNs/1000);
	IOLog("HOUJI DISPLAY PERF: window-ms=%llu swaps=%llu presents=%llu present-fps-milli=%llu bytes=%llu avg-present-us=%llu max-present-us=%llu missed-timer-ticks=%llu; CPU-copy, not GPU or measured panel refresh\n",
	    windowNs / NSEC_PER_MSEC, swaps - previousSwaps, delta,
	    windowNs ? delta * 1000000000000ULL / windowNs : 0,
	    bytes - previousBytes, delta ? presentNs / NSEC_PER_USEC / delta : 0,
	    maximumNs / NSEC_PER_USEC,
	    __atomic_load_n(&houji_fb_missed_timer_ticks, __ATOMIC_RELAXED));
	uint64_t cacheNs=0;absolutetime_to_nanoseconds(__atomic_load_n(&houji_fb_cache_ticks,__ATOMIC_RELAXED),&cacheNs);
	IOLog("HOUJI DISPLAY SYNC: deferred=%llu cache-bytes=%llu cache-us=%llu cache-denied=%llu; completed-GPU surface reads\n",__atomic_load_n(&houji_fb_sync_deferred,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_cache_bytes,__ATOMIC_RELAXED),cacheNs/1000,__atomic_load_n(&houji_fb_cache_denied,__ATOMIC_RELAXED));
	houji_surface_use_report();
	houjiReportRects();
	IOLog("HOUJI FRAME LIFE: retired=%llu waits=%llu blocked=%llu wait-timeout=%llu queue-full=%llu peak=%llu wait-id=%llu wait-mode=%llu wait-ns=%llu; real CPU copy/store completion, not panel vblank\n",__atomic_load_n(&houji_fb_retired,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_waits,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_wait_blocked,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_wait_timeout,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_queue_full,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_queue_peak,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_last_wait_id,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_last_wait_mode,__ATOMIC_RELAXED),__atomic_load_n(&houji_fb_last_wait_ns,__ATOMIC_RELAXED));
	previousTime = now; previousPresents = presents; previousSwaps = swaps;
	previousTicks = ticks; previousBytes = bytes;
}


/* Keep each accepted source alive through CPU stores or GPU conversion
 * and submission of its independent BGRA page. A later SwapEnd cannot
 * overwrite an earlier request that SwapWait is waiting for. */
IOReturn
AppleCLCD::swap(const uint8_t *rec, uint64_t entered)
{
 HoujiDisplayFrame frame{};memcpy(frame.rec,rec,sizeof(frame.rec));
#ifdef NX769J_RESIDENT_IO
 frame.compositor=nx769j_is_current_presenter();
 frame.end=entered;
 if(frame.compositor && nx769j_ui_trace_active()) {
  // The single bounded snapshot cannot block on the GPU or the display lock.
  nx769j_producer_snapshot(&frame.observed,&frame.jobs,&frame.cpTicks);
 }
#else
 (void)entered;
#endif
 frame.id=get32(rec,0x50);uint32_t mask=get32(rec,0x104);
 for(unsigned layer=0;layer<SWEET_FB_LAYERS;++layer){
  uint32_t id=get32(rec,0x54+4*layer);
  if((mask&(1u<<layer)) && id){
   frame.surfaces[layer]=sweet_surface_copy(id);
   if(!frame.surfaces[layer]){
    frame.discard();
    return kIOReturnBadArgument;
   }
#ifdef NX769J_RESIDENT_IO
   if(!frame.use.take(layer,frame.surfaces[layer]->sharedUse())){
    frame.discard();
    return kIOReturnNoResources;
   }
   // DIRECT accepts one layer. Keep its numeric ID for the post trace
   // so retirement never dereferences a released surface.
   if(mask==(1u<<layer))frame.sourceId=id;
#endif
  }
 }
 frame.fence=native_adreno_present_capture_fence(); /* never while holding fLock */
 uint64_t ticks=0;nanoseconds_to_absolutetime(500000000ull,&ticks);uint64_t deadline=mach_absolute_time()+ticks;
 IOLockLock(fLock);
 while(fFrames.full() && mach_absolute_time()<deadline){
  __atomic_fetch_add(&houji_fb_queue_full,1ull,__ATOMIC_RELAXED);
  if(IOLockSleepDeadline(fLock,&fFrames,deadline,THREAD_ABORTSAFE)!=THREAD_AWAKENED)break;
 }
#ifdef NX769J_RESIDENT_IO
 frame.gesture=nx769j_ui_trace_active();
 if(frame.gesture) frame.begin=fStarts.find(frame.id,entered);
 if(frame.gesture || nx769j_touch_busy()) frame.queued=mach_absolute_time();
#endif
 bool queued=fFrames.push(frame);unsigned depth=fFrames.count();
#ifdef NX769J_RESIDENT_IO
 if(queued) fStarts.accepted(frame.id);
 // Consume the idle opportunity on any accepted head. Only interactive
 // compositor frames can use it. The worker still checks the producer
 // fence and retains every IOSurface until the store barrier completes.
 const bool dispatch=queued && depth==1 && fCadence.enqueue(frame.queued, fVsyncPeriod) &&
     frame.compositor && mask && !(mask & (mask-1)) && fFlushTicks==1;
#endif
 if(depth>__atomic_load_n(&houji_fb_queue_peak,__ATOMIC_RELAXED))__atomic_store_n(&houji_fb_queue_peak,(uint64_t)depth,__ATOMIC_RELAXED);
 IOLockUnlock(fLock);
 if(!queued){frame.discard();return kIOReturnTimeout;}
#ifdef NX769J_RESIDENT_IO
 if(dispatch) {
  __atomic_fetch_add(&nx_idle_dispatches,1ull,__ATOMIC_RELAXED);
  fCopyEvent->interruptOccurred(nullptr,nullptr,0);
 }
#endif
 __atomic_fetch_add(&sweet_fb_swap_count,1ull,__ATOMIC_RELAXED);return kIOReturnSuccess;
}

IOReturn
AppleCLCD::waitSwap(uint32_t id,uint64_t timeoutRaw)
{
#ifdef NX769J_RESIDENT_IO
 const uint32_t gesture=nx769j_ui_trace_active();
 const uint64_t entered=gesture ? mach_absolute_time() : 0;
#endif
 __atomic_fetch_add(&houji_fb_waits,1ull,__ATOMIC_RELAXED);
 /* 20H392 selector6 has three scalars; the timed frontend multiplies its
  * public floating timeout by 1000. Default 0 waits for retirement, bounded
  * here to 500 ms for diagnosis. Nonzero values are treated as milliseconds
  * provisionally and logged raw; no timeout ever reports false completion. */
 uint64_t ms=timeoutRaw && timeoutRaw<500?timeoutRaw:500;uint64_t ns=ms*1000000ull;
 uint64_t ticks=0;nanoseconds_to_absolutetime(ns,&ticks);uint64_t deadline=mach_absolute_time()+ticks;
 IOLockLock(fLock);
 const bool idle=!id && !fFrames.count();
 if(!id && !idle) id=fFrames.latest();
 bool blocked=false;
 while(!idle && !fFrames.complete(id) && mach_absolute_time()<deadline){
  if(!blocked){blocked=true;__atomic_fetch_add(&houji_fb_wait_blocked,1ull,__ATOMIC_RELAXED);}
  if(IOLockSleepDeadline(fLock,&fFrames,deadline,THREAD_ABORTSAFE)!=THREAD_AWAKENED)break;
 }
 const bool done=idle || fFrames.complete(id);
 IOLockUnlock(fLock);
#ifdef NX769J_RESIDENT_IO
 if(gesture) {
  const uint64_t left=mach_absolute_time();
  uint64_t firstNs=0,lastNs=0;
  absolutetime_to_nanoseconds(entered,&firstNs);
  absolutetime_to_nanoseconds(left,&lastNs);
  printf("NX769J TL w id=%u swap=%u enter=%llu leave=%llu blocked=%u ok=%u\n",
         gesture,id,(unsigned long long)(firstNs/1000),(unsigned long long)(lastNs/1000),
         unsigned(blocked),unsigned(done));
 }
#endif
 if(!done)__atomic_fetch_add(&houji_fb_wait_timeout,1ull,__ATOMIC_RELAXED);
 return done?kIOReturnSuccess:kIOReturnTimeout;
}

bool
AppleCLCD::present(const HoujiDisplayFrame &frame)
{
 const uint8_t *rec=frame.rec;
 int token=fGpuSync?native_adreno_present_begin_frame(frame.fence):0;
 if(token<0){__atomic_fetch_add(&houji_fb_sync_deferred,1ull,__ATOMIC_RELAXED);return false;}
 struct UnlockGpu {int token;~UnlockGpu(){if(token>0)native_adreno_present_end();}} unlock{token};
	uint32_t mask = get32(rec, 0x104);
#ifdef NX769J_RESIDENT_IO
	// The conversion worker accepts a single full-size RGhA plane only.
	if (mask && !(mask & (mask - 1)) && mask < (1u << SWEET_FB_LAYERS)) {
		unsigned layer = __builtin_ctz(mask);
		SweetSurface *s = frame.surfaces[layer];
		if (s && s->pixelFormat == 0x52476841 && s->bytesPerElement == 8 && !s->planeCount &&
		    !s->offset && s->memory && s->width == fWidth && s->height == fHeight &&
		    s->elementWidth == 1 && s->elementHeight == 1 && fRowBytes == 4464 &&
		    fWidth == 1116 && fHeight == 2480 && s->bytesPerRow >= fWidth * 8 &&
		    s->bytesPerRow <= 16384 && !(s->bytesPerRow & 7) &&
		    s->memory->getLength() >= uint64_t(fHeight - 1) * s->bytesPerRow + fWidth * 8) {
			const uint8_t *a = rec + 0x64 + 16 * layer;
			const uint8_t *b = rec + 0xc4 + 16 * layer;
			auto full = [&](const uint8_t *r) {
				return !get32(r, 0) && !get32(r, 4) &&
				    ((!get32(r, 8) && !get32(r, 12)) ||
				    (get32(r, 8) == fWidth && get32(r, 12) == fHeight));
			};
			if (full(a) && full(b)) {
				if (!claimBootPanel()) return false;
				return nx769j_resident_present(s->memory, s->bytesPerRow, s->kernelAddress(),
				    fPixels, frame.compositor, frame.queued ? &fCopyTrace : nullptr, frame.queued,
				    fFlushTicks == 1 ? fCopyEvent : nullptr);
			}
		}
	}
	// A multi-layer swap needs one producer snapshot before any CPU read.
	// A retry of an accepted RGhA job has already returned above.
	const int ready = mask ? nx769j_resident_copy_ready() : 0;
	if (ready < 0) return false;
	const bool acquire = ready > 0;
#else
	const bool acquire = fGpuCache && token > 0;
#endif
	__atomic_add_fetch(&houji_fb_present_count, 1, __ATOMIC_RELAXED);
	uint64_t started = mach_absolute_time(), copied = 0;

	for (uint32_t layer = 0; layer < SWEET_FB_LAYERS; layer++) {
		uint32_t id = get32(rec, 0x54 + 4 * layer);
		const uint8_t *a = rec + 0x64 + 16 * layer;
		const uint8_t *b = rec + 0xc4 + 16 * layer;
		int32_t sx = (int32_t)get32(a, 0), sy = (int32_t)get32(a, 4);
		int32_t dx = (int32_t)get32(b, 0), dy = (int32_t)get32(b, 4);
		int32_t w = (int32_t)get32(b, 8), h = (int32_t)get32(b, 12);

		if (!(mask & (1u << layer)) || id == 0) {
			continue;
		}
		SweetSurface *s = frame.surfaces[layer];
		if(s)houjiObserveRect(frame.id,layer,id,s->width,s->height,s->pixelFormat,a,b);
		if(s)s->retain();
		if (sweet_fb_swaps_logged < 16) {
			sweet_fb_swaps_logged++;
			IOLog("SWEET FB: swap %u layer %u surface %u %ux%u fmt 0x%x bpr %u a %d,%d %ux%u b %d,%d %dx%d\n",
			    get32(rec, 0x50), layer, id, s ? s->width : 0, s ? s->height : 0,
			    s ? s->pixelFormat : 0, s ? s->bytesPerRow : 0, sx, sy, get32(a, 8),
			    get32(a, 12), dx, dy, w, h);
		}
		if (s == NULL || s == fScanout) {
			OSSafeReleaseNULL(s);
			continue;
		}
		uintptr_t src = s->kernelAddress();
		uint32_t bpe = s->bytesPerElement ? s->bytesPerElement : 4;
		if (w <= 0 || h <= 0) {
			w = (int32_t)s->width;
			h = (int32_t)s->height;
		}
		if (sx < 0 || sy < 0) {
			sx = sy = 0;
		}
		if (dx < 0 || dy < 0) {
			dx = dy = 0;
		}
		/* Bound logical coordinates before adding the physical panel origin. */
		if (sx >= (int32_t)s->width || sy >= (int32_t)s->height ||
		    dx >= HOUJI_LOGICAL_W || dy >= HOUJI_LOGICAL_H) {
			s->release();
			continue;
		}
		if (w > HOUJI_LOGICAL_W - dx) {
			w = HOUJI_LOGICAL_W - dx;
		}
		if (h > HOUJI_LOGICAL_H - dy) {
			h = HOUJI_LOGICAL_H - dy;
		}
		dx -= fOffX;
		dy -= fOffY;
		if (dx < 0) { sx -= dx; w += dx; dx = 0; }
		if (dy < 0) { sy -= dy; h += dy; dy = 0; }
		if (w > (int32_t)s->width - sx) {
			w = (int32_t)s->width - sx;
		}
		if (h > (int32_t)s->height - sy) {
			h = (int32_t)s->height - sy;
		}
		if (w > (int32_t)fWidth - dx) {
			w = (int32_t)fWidth - dx;
		}
		if (h > (int32_t)fHeight - dy) {
			h = (int32_t)fHeight - dy;
		}
		uint64_t last = (uint64_t)s->offset + (uint64_t)(sy + h - 1) * s->bytesPerRow +
		    (uint64_t)(sx + w) * 4;
		if (w <= 0 || h <= 0 || s->elementWidth != 1 || s->elementHeight != 1 ||
		    s->memory == NULL || last > s->memory->getLength()) {
			src = 0;
		}
		if (src != 0 && bpe == 4) {
#ifdef NX769J_RESIDENT_IO
			if (!claimBootPanel()) { s->release(); return false; }
#endif
			if(acquire && !houjiFramebufferAcquire(s,src,sx,sy,w,h,fCacheLine)){s->release();return false;}
			if (!fConsoleHandoff) {
				int quiet = 0;
				fConsoleHandoff = true;
				if (PE_parse_boot_argn("sweetfb_noconsole", &quiet, sizeof(quiet)) && quiet != 0) {
					nx769j_console_handoff();
					bzero((void *)fPixels, (size_t)fRowBytes * fHeight);
					IOLog("HOUJI FB: first present; panel text drained and cleared\n");
				}
			}
			if(token>0)houjiObserveColours(frame.id,layer,s,src,sx,sy,w,h,dx,dy);
			copied += (uint64_t)w * h * 4;
			for(int32_t y=0;y<h;y++)
			 memcpy((void *)(fPixels+(uint64_t)(dy+y)*fRowBytes+(uint64_t)dx*4),
			  (const void *)(src+s->offset+(uint64_t)(sy+y)*s->bytesPerRow+(uint64_t)sx*4),(size_t)w*4);
		}
		s->release();
	}
	uint64_t elapsed = mach_absolute_time() - started;
	__atomic_add_fetch(&houji_fb_copy_bytes, copied, __ATOMIC_RELAXED);
	__atomic_add_fetch(&houji_fb_present_ticks, elapsed, __ATOMIC_RELAXED);
	uint64_t maximum = __atomic_load_n(&houji_fb_max_present_ticks, __ATOMIC_RELAXED);
	while (elapsed > maximum && !__atomic_compare_exchange_n(&houji_fb_max_present_ticks,
	    &maximum, elapsed, false, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}

 __asm__ volatile("dsb sy":::"memory"); /* all scanout stores before retirement */
 return true;
}

bool
IOMobileFramebufferUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type)) {
		return false;
	}
	fTask = owningTask;
	return true;
}

bool
IOMobileFramebufferUserClient::start(IOService *provider)
{
	fFB = OSDynamicCast(AppleCLCD, provider);
	if (fFB == NULL || !IOUserClient::start(provider)) {
		return false;
	}
	fFB->addClient(this);
#ifdef NX769J_RESIDENT_IO
	if (fTask == current_task()) nx769j_display_client_opened();
#endif
	return true;
}

IOReturn
IOMobileFramebufferUserClient::clientClose(void)
{
	if (fFB != NULL) {
		mach_port_t old[SWEET_FB_NOTIFY_TYPES];
		IOLockLock(fFB->fLock);
		if (fNotificationsClosed) {
			IOLockUnlock(fFB->fLock);
			return kIOReturnSuccess;
		}
		fNotificationsClosed = true;
		for (unsigned i = 0; i < SWEET_FB_NOTIFY_TYPES; ++i) {
			old[i] = fPorts[i];
			fPorts[i] = MACH_PORT_NULL;
			fFunc[i] = fRefcon[i] = 0;
		}
		IOLockUnlock(fFB->fLock);
		fFB->removeClient(this);
		for (auto port : old) {
			if (port != MACH_PORT_NULL) releaseNotificationPort(port);
		}
	}
	terminate();
	return kIOReturnSuccess;
}

IOReturn
IOMobileFramebufferUserClient::registerNotificationPort(mach_port_t port, UInt32 type,
    __unused io_user_reference_t refCon)
{
	// Each successful registration transfers one send right. MIG cleans
	// up rejected requests. A repeated port name can carry a new right.
	if (type >= SWEET_FB_NOTIFY_TYPES) return kIOReturnBadArgument;
	if (!fFB) return kIOReturnNotOpen;
	IOLockLock(fFB->fLock);
	if (fNotificationsClosed) {
		IOLockUnlock(fFB->fLock);
		return kIOReturnNotOpen;
	}
	mach_port_t old = fPorts[type];
	fPorts[type] = port;
	IOLockUnlock(fFB->fLock);
	if (old != MACH_PORT_NULL) {
		releaseNotificationPort(old);
	}
	return kIOReturnSuccess;
}

/* Called with the framebuffer lock held. */
void
IOMobileFramebufferUserClient::notify(uint32_t type, const uint64_t *values, uint32_t count)
{
	OSAsyncReference64 ref;

	if (type >= SWEET_FB_NOTIFY_TYPES || fNotificationsClosed ||
	    fFunc[type] == 0 || fPorts[type] == MACH_PORT_NULL) {
		return;
	}
	bzero(ref, sizeof(ref));
	setAsyncReference64(ref, fPorts[type], (mach_vm_address_t)fFunc[type], fRefcon[type], fTask);
	sendAsyncResult64WithOptions(ref, kIOReturnSuccess, (io_user_reference_t *)values, count,
	    kIOUserNotifyOptionCanDrop);
}

static Nx769jSelectorLog sweet_fb_logged;

IOReturn
IOMobileFramebufferUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target,
    __unused void *reference)
{
	IOReturn ret = kIOReturnSuccess;
	uint64_t out[2] = { 0, 0 };
	uint32_t outCount = 0;

	switch (selector) {
	case kSweetFBGetLayerDefaultSurface:
		out[0] = sweet_surface_port_in_task(fFB->fSurface, fTask);
		outCount = 1;
		break;
	case kSweetFBSwapBegin: {
#ifdef NX769J_RESIDENT_IO
		const uint64_t entered = mach_absolute_time();
#endif
		IOLockLock(fFB->fLock);
		out[0] = ++fFB->fSwapID;
#ifdef NX769J_RESIDENT_IO
		fFB->fStarts.begin(fFB->fSwapID, entered);
#endif
		IOLockUnlock(fFB->fLock);
#ifdef NX769J_RESIDENT_IO
		nx769j_swap_edge(true, uint32_t(out[0]), entered);
#endif
		outCount = 1;
		break;
	}
	case kSweetFBSwapEnd: {
#ifdef NX769J_RESIDENT_IO
		const uint64_t entered = mach_absolute_time();
#else
		const uint64_t entered = 0;
#endif
		uint8_t rec[SWEET_FB_SWAP_REC_SIZE];
		if (!args->structureInput || args->structureInputDescriptor != NULL ||
		    args->structureInputSize < SWEET_FB_SWAP_REC_SIZE) {
			ret = kIOReturnBadArgument;
			break;
		}
		const uint8_t *input = static_cast<const uint8_t *>(args->structureInput);
#ifdef NX769J_RESIDENT_IO
		// NX789J's extended SwapEnd has a 0x48-byte prefix.
		if (args->structureInputSize >= 0x588) input += 0x48;
#endif
		memcpy(rec, input, sizeof(rec));
		ret=fFB->swap(rec,entered);
#ifdef NX769J_RESIDENT_IO
		if (ret == kIOReturnSuccess) nx769j_swap_edge(false, get32(rec,0x50), 0);
#endif
		break;
	}
	case kSweetFBGetID:
#ifdef NX769J_RESIDENT_IO
		out[0] = 1;
#else
		out[0] = 0;
#endif
		outCount = 1;
		break;
#ifdef NX769J_RESIDENT_IO
	case 77: // GetCurrentAbsoluteTime
		out[0] = mach_absolute_time();
		outCount = 1;
		break;
#endif
	case kSweetFBGetDisplaySize:
		out[0] = HOUJI_LOGICAL_W;
		out[1] = HOUJI_LOGICAL_H;
		outCount = 2;
		break;
	case kSweetFBIsMainDisplay:
		out[0] = 1;
		outCount = 1;
		break;
	case kSweetFBGetDotPitch:
		out[0] = SWEET_FB_DOT_PITCH;
		outCount = 1;
		break;
	case kSweetFBNotifications:
		if (args->scalarInput && args->scalarInputCount >= 3 && args->scalarInput[2] < SWEET_FB_NOTIFY_TYPES) {
			uint32_t type = (uint32_t)args->scalarInput[2];
			IOLockLock(fFB->fLock);
			if (fNotificationsClosed) {
				IOLockUnlock(fFB->fLock);
				ret = kIOReturnNotOpen;
				break;
			}
			fFunc[type] = args->scalarInput[0];
			fRefcon[type] = args->scalarInput[1];
			IOLockUnlock(fFB->fLock);
			char name[32];
			proc_selfname(name, sizeof(name));
			IOLog("SWEET FB: %s notifications type %u %s\n", name, type,
			    args->scalarInput[0] ? "on" : "off");
		} else {
			ret = kIOReturnBadArgument;
#ifdef NX769J_RESIDENT_IO
			// On 24A446 selector 72 carries several event kinds. Log a
			// rejected small enum once, never the callback or its context.
			if (args->scalarInput && args->scalarInputCount == 4 && args->scalarInput[2] < 32) {
				char name[32] = {};
				proc_selfname(name, sizeof(name));
				if (!strcmp(name, "backboardd")) {
					static uint32_t reported;
					const uint32_t kind = (uint32_t)args->scalarInput[2];
					const uint32_t bit = 1u << kind;
					if (!(__atomic_fetch_or(&reported, bit, __ATOMIC_RELAXED) & bit))
						IOLog("NX769J NOTIFY72 backboardd rejected=%u\n", kind);
				}
			}
#endif
		}
		break;
	case kSweetFBSwapWait:
		if(args->scalarInputCount!=3){ret=kIOReturnBadArgument;break;}
		__atomic_store_n(&houji_fb_last_wait_id,args->scalarInput[0],__ATOMIC_RELAXED);
		__atomic_store_n(&houji_fb_last_wait_mode,args->scalarInput[1],__ATOMIC_RELAXED);
		__atomic_store_n(&houji_fb_last_wait_ns,args->scalarInput[2],__ATOMIC_RELAXED);
#ifdef NX769J_RESIDENT_IO
		if (args->scalarInput[1] & 0x80000000u) {
			uint32_t id = (uint32_t)args->scalarInput[0];
			IOLockLock(fFB->fLock);
			if (id ? !fFB->fFrames.complete(id) : fFB->fFrames.count() != 0) ret = kIOReturnBusy;
			IOLockUnlock(fFB->fLock);
			nx769j_swap_probe(id, ret == kIOReturnBusy);
			break;
		}
#endif
		ret=fFB->waitSwap((uint32_t)args->scalarInput[0],args->scalarInput[2]);
		break;
	default:
		break;
	}

	for (uint32_t i = 0; i < args->scalarOutputCount; i++) {
		args->scalarOutput[i] = i < outCount ? out[i] : 0;
	}
	if (args->structureOutputDescriptor == NULL && args->structureOutput != NULL) {
		bzero(args->structureOutput, args->structureOutputSize);
#ifdef NX769J_RESIDENT_IO
		if (selector == 79 && args->scalarInputCount && args->scalarInput[0] == 0x40 &&
		    args->structureOutputSize >= 12) {
			const uint32_t ids[] = {1, 1};
			memcpy(static_cast<uint8_t *>(args->structureOutput) + 4, ids, sizeof(ids));
		}
#endif
	}
	if (sweet_fb_logged.first(selector, ret != kIOReturnSuccess)) {
		char name[32];
		proc_selfname(name, sizeof(name));
		IOLog("SWEET FB: %s sel %u in %u/%u out %u/%u -> 0x%x\n", name, selector,
		    args->scalarInputCount, args->structureInputSize,
		    args->scalarOutputCount, args->structureOutputSize, ret);
	}
	return ret;
}

extern "C" bool nx769j_sweet_display_start(void)
{
	IORegistryEntry *entry = IOService::fromPath("/arm-io/disp0", gIODTPlane);
	IOService *provider = OSDynamicCast(IOService, entry);
	if (!provider) provider = IOService::getResourceService();
#ifdef NX769J_RESIDENT_IO
	if (!provider || !nx769j_sweet_surface_start(provider)) {
		if (entry) entry->release();
		return false;
	}
#endif
	AppleCLCD *fb = OSTypeAlloc(AppleCLCD);
	bool attached = provider && fb && fb->init() && fb->attach(provider);
	if (!attached || !fb->start(provider)) {
		if (attached) fb->detach(provider);
		if (fb) fb->release();
		if (entry) entry->release();
		return false;
	}
	fb->release();
	if (entry) entry->release();
	return true;
}
#endif /* SWEET */
