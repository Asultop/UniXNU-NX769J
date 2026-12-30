/*
 * Built-in IOSurface for SWEET.
 *
 * Apple's IOSurface kext is closed. IOSurface.framework (iOS 16.7) finds
 * IOServiceNameMatching("IOCoreSurfaceRoot"), opens it with type 0 and
 * talks to the user client below:
 *
 *   sel 13  limits: struct out 0x18, u16 at +0x16 must be 1 (ABI version),
 *           +0 offset alignment mask, +4 bytes-per-row alignment mask
 *   sel 0   create: scalar [parent id], struct in = serialized property
 *           dictionary (binary or XML), struct out = lock result (0xa68)
 *   sel 4   lookup by id: scalar [id], struct out = lock result
 *   sel 34  lookup by mach port: scalar [port name], struct out = lock result
 *   sel 35  create mach port: scalars [id, options], scalar out [port name]
 *   traps   0/1 use count +/- (id, category), 2 lock / 3 unlock
 *           (id, options, &seed), 4/5 release (id)
 *
 * The lock result tells the library where the surface lives in the
 * caller's address space: +0 pixels, +8 shared state page (registry id,
 * seed at +0xc), +0x10 timestamps, then id, sizes and geometry (layout in
 * sweet_surface_fill_result). Every surface is wired kernel memory mapped
 * into each task that creates or looks it up; mappings are counted per
 * client and dropped on release or close.
 *
 * Resident supports 24A446 surface values, bulk attachments and shared
 * events. Event ports and their read-only pages are distinct from surfaces.
 */
#include "SweetSurface.h"
#include "SurfaceUseCount.h"
#ifdef NX769J_RESIDENT_IO
#include "Nx769jSurfaceUse.h"
#endif

#if defined(SWEET)
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/system.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSUnserialize.h>
#include <sys/proc.h>
#ifdef NX769J_RESIDENT_IO
#include <libkern/OSSerializeBinary.h>
#include <libkern/c++/OSSerialize.h>
#include <libkern/c++/OSString.h>
#include "Nx769jSurfaceValues.h"
#endif

enum {
#ifdef NX769J_RESIDENT_IO
	kSweetSurfaceSetYCbCrMatrix     = 5,
	kSweetSurfaceSetValues          = 9,
	kSweetSurfaceCopyValues         = 10,
	kSweetSurfaceRemoveValue        = 11,
	kSweetSurfaceSetBridgedKeys     = 54,
	kSweetSurfaceSetBulk            = 27,
	kSweetSurfaceSetDetachModeCode  = 43,
#endif
	kSweetSurfaceCreate             = 0,
	kSweetSurfaceLookup             = 4,
	kSweetSurfaceLimits             = 13,
	kSweetSurfaceLookupFromPort     = 34,
	kSweetSurfaceCreatePort         = 35,
};

enum {
	kSweetSurfaceTrapIncrementUse   = 0,
	kSweetSurfaceTrapDecrementUse   = 1,
	kSweetSurfaceTrapLock           = 2,
	kSweetSurfaceTrapUnlock         = 3,
	kSweetSurfaceTrapRelease        = 4,
	kSweetSurfaceTrapReleaseFailed  = 5,
#ifdef NX769J_RESIDENT_IO
	kSweetSurfaceTrapClearBridged   = 8,
	kSweetSurfaceTrapClearBulk      = 9,
#endif
};

#define SWEET_SURFACE_RESULT_SIZE       0xa68
#define SWEET_SURFACE_MAX_ID            4096
#define SWEET_SURFACE_MAX_DIM           16384
#define SWEET_SURFACE_MAX_ALLOC         (256u << 20)
#define SWEET_SURFACE_MAX_PROPS         (64u << 10)
#define SWEET_SURFACE_ROW_ALIGN         64
#define SWEET_SURFACE_TIMESTAMPS        0x800   /* offset in the state page */
static void houji_surface_clean_new_zeros(void *,uint64_t);
#define SWEET_SURFACE_STATE_SEED        0xc     /* u32 in the state page */
#define kIOSurfaceLockReadOnly          0x1

static IOLock       *sweet_surface_lock;
static SweetSurface *sweet_surface_table[SWEET_SURFACE_MAX_ID];
static uint32_t      sweet_surface_users[SWEET_SURFACE_MAX_ID];
static uint32_t      sweet_surface_next_id = 1;
static uint32_t      sweet_surface_creates_logged;
static uint64_t      sweet_surface_wired;       /* bytes of buffer surfaces */
#define SWEET_SURFACE_WIRED_MAX         (1536ull << 20)

OSDefineMetaClassAndStructors(SweetSurface, OSObject);

void
SweetSurface::free()
{
#ifdef NX769J_RESIDENT_IO
	if (values) values->release();
	if (valueLock) IOLockFree(valueLock);
#endif
	if (OSDynamicCast(IOBufferMemoryDescriptor, memory) != NULL) {
		OSAddAtomic64(-(SInt64)allocSize, (volatile SInt64 *)&sweet_surface_wired);
	}
	OSSafeReleaseNULL(kernelMap);
	OSSafeReleaseNULL(memory);
	OSSafeReleaseNULL(state);
	OSObject::free();
}

uintptr_t
SweetSurface::kernelAddress()
{
	IOBufferMemoryDescriptor *buffer = OSDynamicCast(IOBufferMemoryDescriptor, memory);
	if (buffer != NULL) {
		return (uintptr_t)buffer->getBytesNoCopy();
	}
	IOLockLock(sweet_surface_lock);
	if (kernelMap == NULL && memory != NULL) {
		kernelMap = memory->map(kIOMapWriteCombineCache);
	}
	IOLockUnlock(sweet_surface_lock);
	return kernelMap != NULL ? (uintptr_t)kernelMap->getVirtualAddress() : 0;
}

static uint32_t *
sweet_surface_seed(SweetSurface *s)
{
	return (uint32_t *)((uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_SEED);
}

/*
 * Give the surface an id and a table slot; the table holds one retain and a
 * user count (creators, client mappings, kernel holders). Lock held.
 */
static bool
sweet_surface_insert_locked(SweetSurface *s)
{
	for (uint32_t n = 0; n < SWEET_SURFACE_MAX_ID - 1; n++) {
		uint32_t id = sweet_surface_next_id;
		sweet_surface_next_id = id + 1 < SWEET_SURFACE_MAX_ID ? id + 1 : 1;
		if (sweet_surface_table[id] == NULL) {
			s->id = id;
			s->retain();
			sweet_surface_table[id] = s;
			sweet_surface_users[id] = 1;
			*(uint64_t *)s->state->getBytesNoCopy() = id;   /* registry id */
			return true;
		}
	}
	return false;
}

/* Add a user to a surface that may have left the table (port lookups). */
static bool
sweet_surface_get(SweetSurface *s)
{
	bool ok = true;
	IOLockLock(sweet_surface_lock);
	if (sweet_surface_table[s->id] == s) {
		sweet_surface_users[s->id]++;
	} else if (sweet_surface_table[s->id] == NULL) {
		s->retain();
		sweet_surface_table[s->id] = s;
		sweet_surface_users[s->id] = 1;
	} else {
		ok = false;
	}
	IOLockUnlock(sweet_surface_lock);
	return ok;
}

/* Drop a user; the last one removes the surface from the table. */
static void
sweet_surface_put(SweetSurface *s)
{
	bool drop = false;
	IOLockLock(sweet_surface_lock);
	if (sweet_surface_table[s->id] == s && --sweet_surface_users[s->id] == 0) {
		sweet_surface_table[s->id] = NULL;
		drop = true;
	}
	IOLockUnlock(sweet_surface_lock);
	if (drop) {
		s->release();
	}
}

SweetSurface *
sweet_surface_copy(uint32_t id)
{
	SweetSurface *s = NULL;
	if (id == 0 || id >= SWEET_SURFACE_MAX_ID || sweet_surface_lock == NULL) {
		return NULL;
	}
	IOLockLock(sweet_surface_lock);
	s = sweet_surface_table[id];
	if (s != NULL) {
		s->retain();
	}
	IOLockUnlock(sweet_surface_lock);
	return s;
}

/* The table lock; the framebuffer may publish a surface before the root starts. */
static void
sweet_surface_init_lock(void)
{
	if (sweet_surface_lock == NULL) {
		IOLock *lock = IOLockAlloc();
		if (!OSCompareAndSwapPtr(NULL, lock, &sweet_surface_lock)) {
			IOLockFree(lock);
		}
	}
}

static SweetSurface *
sweet_surface_alloc(void)
{
	sweet_surface_init_lock();
	SweetSurface *s = OSTypeAlloc(SweetSurface);
	if (s == NULL || !s->init()) {
		OSSafeReleaseNULL(s);
		return NULL;
	}
#ifdef NX769J_RESIDENT_IO
	s->valueLock = IOLockAlloc();
	if (!s->valueLock) { s->release(); return NULL; }
#endif
	s->state = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
            uint32_t(kIODirectionInOut) | uint32_t(kIOMemoryKernelUserShared), page_size, page_size);
	if (s->state == NULL) {
		s->release();
		return NULL;
	}
	bzero(s->state->getBytesNoCopy(), page_size);
	return s;
}

static bool
sweet_surface_publish(SweetSurface *s)
{
	bool ok;
	IOLockLock(sweet_surface_lock);
	ok = sweet_surface_insert_locked(s);
	IOLockUnlock(sweet_surface_lock);
	return ok;
}

SweetSurface *
sweet_surface_create_physical(uint64_t phys, uint32_t width, uint32_t height,
    uint32_t bytesPerRow, uint32_t pixelFormat)
{
	SweetSurface *s = sweet_surface_alloc();
	if (s == NULL) {
		return NULL;
	}
	s->width = width;
	s->height = height;
	s->bytesPerRow = bytesPerRow;
	s->bytesPerElement = 4;
	s->elementWidth = s->elementHeight = 1;
	s->pixelFormat = pixelFormat;
	s->allocSize = (uint32_t)round_page(bytesPerRow * height);
	s->memory = IOMemoryDescriptor::withPhysicalAddress(phys, s->allocSize, kIODirectionInOut);
	s->mapCache = kIOMapWriteCombineCache;
	if (s->memory == NULL || !sweet_surface_publish(s)) {
		s->release();
		return NULL;
	}
	return s;
}

SweetSurface *
sweet_surface_create_buffer(uint32_t width,uint32_t height,uint32_t row,uint32_t format)
{
 if(!width || !height || width>SWEET_SURFACE_MAX_DIM || height>SWEET_SURFACE_MAX_DIM ||
    row<(uint64_t)width*4 || (uint64_t)row*height>SWEET_SURFACE_MAX_ALLOC)return nullptr;
 SweetSurface *s=sweet_surface_alloc();if(!s)return nullptr;
 s->width=width;s->height=height;s->bytesPerRow=row;s->bytesPerElement=4;
 s->elementWidth=s->elementHeight=1;s->pixelFormat=format;
 s->allocSize=(uint32_t)round_page((uint64_t)row*height);
 const uint64_t old=(uint64_t)OSAddAtomic64(s->allocSize,(volatile SInt64 *)&sweet_surface_wired);
 if(old+s->allocSize>SWEET_SURFACE_WIRED_MAX){OSAddAtomic64(-(SInt64)s->allocSize,(volatile SInt64 *)&sweet_surface_wired);s->release();return nullptr;}
  auto *mem=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,uint32_t(kIODirectionInOut)|uint32_t(kIOMemoryKernelUserShared),s->allocSize,page_size);
 if(!mem){OSAddAtomic64(-(SInt64)s->allocSize,(volatile SInt64 *)&sweet_surface_wired);s->release();return nullptr;}
 s->memory=mem;s->mapCache=kIOMapDefaultCache;
 bzero(mem->getBytesNoCopy(),s->allocSize);houji_surface_clean_new_zeros(mem->getBytesNoCopy(),s->allocSize);
 if(!sweet_surface_publish(s)){s->release();return nullptr;}
 return s;
}

mach_port_name_t
sweet_surface_port_in_task(SweetSurface *s, task_t task)
{
	mach_port_name_t name = 0;
	IOUserClient::copyPortNameForObjectInTask(task, s, &name);
	return name;
}

static uint32_t
sweet_dict_u32(OSDictionary *dict, const char *key, uint32_t def)
{
	OSNumber *n = OSDynamicCast(OSNumber, dict->getObject(key));
	return n != NULL ? n->unsigned32BitValue() : def;
}

static uint32_t
sweet_div_up(uint32_t a, uint32_t b)
{
	return b > 1 ? (a + b - 1) / b : a;
}

static uint32_t
sweet_row_bytes(uint32_t width, uint32_t ew, uint32_t bpe)
{
	uint64_t row = (uint64_t)sweet_div_up(width, ew) * bpe;
	return (uint32_t)((row + SWEET_SURFACE_ROW_ALIGN - 1) & ~(uint64_t)(SWEET_SURFACE_ROW_ALIGN - 1));
}

/* Geometry from the creation properties (IOSurface.h keys). */
static IOReturn
sweet_surface_layout(SweetSurface *s, OSDictionary *props)
{
	uint64_t end;

	s->width = sweet_dict_u32(props, "IOSurfaceWidth", 0);
	s->height = sweet_dict_u32(props, "IOSurfaceHeight", 0);
	s->bytesPerElement = (uint16_t)sweet_dict_u32(props, "IOSurfaceBytesPerElement", 4);
	s->elementWidth = (uint8_t)sweet_dict_u32(props, "IOSurfaceElementWidth", 1);
	s->elementHeight = (uint8_t)sweet_dict_u32(props, "IOSurfaceElementHeight", 1);
	s->pixelFormat = sweet_dict_u32(props, "IOSurfacePixelFormat", 0);
	s->cacheMode = sweet_dict_u32(props, "IOSurfaceCacheMode", 0);
	s->offset = sweet_dict_u32(props, "IOSurfaceOffset", 0);
	if (s->width > SWEET_SURFACE_MAX_DIM || s->height > SWEET_SURFACE_MAX_DIM ||
	    s->bytesPerElement > 64 || s->elementWidth == 0 || s->elementHeight == 0) {
		return kIOReturnBadArgument;
	}
	s->bytesPerRow = sweet_dict_u32(props, "IOSurfaceBytesPerRow",
	    sweet_row_bytes(s->width, s->elementWidth, s->bytesPerElement));
	if (s->bytesPerRow < (uint64_t)sweet_div_up(s->width, s->elementWidth) * s->bytesPerElement) {
		return kIOReturnBadArgument;
	}
	end = (uint64_t)s->offset + (uint64_t)s->bytesPerRow * sweet_div_up(s->height, s->elementHeight);

	OSArray *planes = OSDynamicCast(OSArray, props->getObject("IOSurfacePlaneInfo"));
	s->planeCount = 0;
	if (planes != NULL) {
		uint64_t next = s->offset;
		if (planes->getCount() > SWEET_SURFACE_MAX_PLANES) {
			return kIOReturnBadArgument;
		}
		for (unsigned int i = 0; i < planes->getCount(); i++) {
			OSDictionary *pd = OSDynamicCast(OSDictionary, planes->getObject(i));
			struct sweet_surface_plane *p = &s->planes[i];
			if (pd == NULL) {
				return kIOReturnBadArgument;
			}
			p->width = sweet_dict_u32(pd, "IOSurfacePlaneWidth", s->width);
			p->height = sweet_dict_u32(pd, "IOSurfacePlaneHeight", s->height);
			p->bytesPerElement = (uint16_t)sweet_dict_u32(pd, "IOSurfacePlaneBytesPerElement", 1);
			p->elementWidth = (uint8_t)sweet_dict_u32(pd, "IOSurfacePlaneElementWidth", 1);
			p->elementHeight = (uint8_t)sweet_dict_u32(pd, "IOSurfacePlaneElementHeight", 1);
			if (p->width > SWEET_SURFACE_MAX_DIM || p->height > SWEET_SURFACE_MAX_DIM ||
			    p->bytesPerElement > 64 || p->elementWidth == 0 || p->elementHeight == 0) {
				return kIOReturnBadArgument;
			}
			p->bytesPerRow = sweet_dict_u32(pd, "IOSurfacePlaneBytesPerRow",
			    sweet_row_bytes(p->width, p->elementWidth, p->bytesPerElement));
			p->offset = sweet_dict_u32(pd, "IOSurfacePlaneOffset", (uint32_t)next);
			p->size = sweet_dict_u32(pd, "IOSurfacePlaneSize",
			    p->bytesPerRow * sweet_div_up(p->height, p->elementHeight));
			next = round_page((uint64_t)p->offset + p->size);
			if ((uint64_t)p->offset + p->size > end) {
				end = (uint64_t)p->offset + p->size;
			}
		}
		s->planeCount = planes->getCount();
	}

	uint64_t alloc = sweet_dict_u32(props, "IOSurfaceAllocSize", 0);
	if (alloc < end) {
		alloc = end;
	}
	alloc = round_page(alloc);
	if (alloc == 0 || alloc > SWEET_SURFACE_MAX_ALLOC) {
		return kIOReturnNoMemory;
	}
	s->allocSize = (uint32_t)alloc;
	return kIOReturnSuccess;
}

/* Per-client mapping of one surface. */
class SweetSurfaceRef : public OSObject {
	OSDeclareDefaultStructors(SweetSurfaceRef);

public:
	SweetSurface *surface;
	IOMemoryMap  *data;
	IOMemoryMap  *state;
	uint32_t      count;
#ifdef NX769J_RESIDENT_IO
	nx769j_use::Client use;
#endif

	bool init() APPLE_KEXT_OVERRIDE { return OSObject::init(); }
	void free() APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(SweetSurfaceRef, OSObject);

void
SweetSurfaceRef::free()
{
	OSSafeReleaseNULL(data);
	OSSafeReleaseNULL(state);
	if (surface != NULL) {
#ifdef NX769J_RESIDENT_IO
		use.drop(surface->sharedUse());
#endif
		sweet_surface_put(surface);
		surface->release();
		surface = NULL;
	}
	OSObject::free();
}

class IOCoreSurfaceRoot : public IOService {
	OSDeclareDefaultStructors(IOCoreSurfaceRoot);

public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(IOCoreSurfaceRoot, IOService);

bool
IOCoreSurfaceRoot::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	sweet_surface_init_lock();
	setName("IOCoreSurfaceRoot");
	setProperty(kIOUserClientClassKey, "IOSurfaceRootUserClient");
	registerService();
	IOLog("SWEET SURF: IOCoreSurfaceRoot registered\n");
	return true;
}

#ifdef NX769J_RESIDENT_IO
// Called once by the resident driver manager before the first display client.
bool nx769j_sweet_surface_start(IOService *provider)
{
	IOCoreSurfaceRoot *root = OSTypeAlloc(IOCoreSurfaceRoot);
	bool attached = root && root->init() && root->attach(provider);
	bool started = attached && root->start(provider);
	if (attached && !started) root->detach(provider);
	OSSafeReleaseNULL(root);
	return started;
}
#endif

#ifdef NX769J_RESIDENT_IO
#include <kern/clock.h>
#include <kern/thread_call.h>
#include <mach/mach_time.h>
#include "Nx769jSurfaceEvents.inc"
#endif

class IOSurfaceRootUserClient : public IOUserClient {
	OSDeclareDefaultStructors(IOSurfaceRootUserClient);

	task_t   fTask;
	IOLock  *fLock;
	OSArray *fRefs;
#ifdef NX769J_RESIDENT_IO
	nx_values::Blob *fBridged = nullptr;
	bool fValuesClosed = false;
    nx_events::Client fEvents{};
    static IOReturn sendEvent(OSAsyncReference64 ref, io_user_reference_t *args)
    {
        return sendAsyncResult64WithOptions(ref, kIOReturnSuccess, args, 3,
                                             kIOUserNotifyOptionCanDrop);
    }
public:
    IOReturn trapEventWait(void *port, void *value, void *timeout, void *, void *, void *)
    {
        return nx_events::report(6, fEvents.wait(uintptr_t(port), uintptr_t(value), uintptr_t(timeout)));
    }
    IOReturn trapEventSignal(void *port, void *value, void *, void *, void *, void *)
    {
        return nx_events::report(7, fEvents.signal(uintptr_t(port), uintptr_t(value), sendEvent));
    }
private:
#endif

	SweetSurfaceRef *findRef(uint32_t id, unsigned int *index);
	IOReturn addRef(SweetSurface *s, SweetSurfaceRef **refOut, bool *existing);
	IOReturn returnSurface(SweetSurface *s, IOExternalMethodArguments *args);
	IOReturn create(IOExternalMethodArguments *args);

public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type) APPLE_KEXT_OVERRIDE;
	void free() APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target,
	    void *reference) APPLE_KEXT_OVERRIDE;
	IOExternalTrap *getTargetAndTrapForIndex(IOService **targetP, UInt32 index) APPLE_KEXT_OVERRIDE;

	IOReturn trapIncrementUse(void *id, void *category, void *, void *, void *, void *);
	IOReturn trapDecrementUse(void *id, void *category, void *, void *, void *, void *);
	IOReturn trapLock(void *id, void *options, void *seedOut, void *, void *, void *);
	IOReturn trapUnlock(void *id, void *options, void *seedOut, void *, void *, void *);
	IOReturn trapRelease(void *id, void *, void *, void *, void *, void *);
#ifdef NX769J_RESIDENT_IO
	IOReturn trapClearBridged(void *id, void *seedOut, void *, void *, void *, void *);
	IOReturn trapClearBulk(void *id, void *mask, void *, void *, void *, void *);
#endif
};

OSDefineMetaClassAndStructors(IOSurfaceRootUserClient, IOUserClient);

static uint64_t sweet_surf_logged;      /* selectors / traps already logged (< 64) */

static void
sweet_surf_log_once(const char *what, uint32_t n)
{
	uint32_t bit = (what[0] == 't' ? 48 : 0) + n;
	if (bit >= 64 || (__atomic_fetch_or(&sweet_surf_logged, 1ULL << bit, __ATOMIC_RELAXED) & (1ULL << bit))) {
		return;
	}
	char name[32];
	proc_selfname(name, sizeof(name));
	IOLog("SWEET SURF: %s %s %u\n", name, what, n);
}

bool
IOSurfaceRootUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type)) {
		return false;
	}
	fTask = owningTask;
	fLock = IOLockAlloc();
	fRefs = OSArray::withCapacity(16);
#ifdef NX769J_RESIDENT_IO
	if (!fEvents.open(owningTask)) return false;
#endif
	return fLock != NULL && fRefs != NULL;
}

void
IOSurfaceRootUserClient::free()
{
#ifdef NX769J_RESIDENT_IO
	fEvents.close();
	if (fBridged) fBridged->release();
#endif
	OSSafeReleaseNULL(fRefs);
	if (fLock != NULL) {
		IOLockFree(fLock);
		fLock = NULL;
	}
	IOUserClient::free();
}

IOReturn
IOSurfaceRootUserClient::clientClose(void)
{
#ifdef NX769J_RESIDENT_IO
	fEvents.close();
#endif
	IOLockLock(fLock);
#ifdef NX769J_RESIDENT_IO
	fValuesClosed = true;
	auto *keys = fBridged;
	fBridged = nullptr;
#endif
	fRefs->flushCollection();
	IOLockUnlock(fLock);
#ifdef NX769J_RESIDENT_IO
	if (keys) keys->release();
#endif
	terminate();
	return kIOReturnSuccess;
}

/* Lock held. */
SweetSurfaceRef *
IOSurfaceRootUserClient::findRef(uint32_t id, unsigned int *index)
{
	for (unsigned int i = 0; i < fRefs->getCount(); i++) {
		SweetSurfaceRef *ref = (SweetSurfaceRef *)fRefs->getObject(i);
		if (ref->surface->id == id) {
			if (index != NULL) {
				*index = i;
			}
			return ref;
		}
	}
	return NULL;
}

/*
 * Count one more create/lookup of s by this client, mapping it into the
 * task the first time. Takes over the caller's user count on s.
 *
 * A lookup of a surface this client already has maps nothing and counts
 * nothing (*existing): IOSurface.framework then gets base address -1 in the
 * lock result and reuses its cached IOSurfaceClient. Counting it instead
 * made the framework build a second client for the same id; releasing that
 * one (traps 4 + 5) unmapped the memory under the first (backboardd
 * snapshot crash in CGDataProviderCreateWithData).
 */
IOReturn
IOSurfaceRootUserClient::addRef(SweetSurface *s, SweetSurfaceRef **refOut, bool *existing)
{
	*existing = false;
	IOLockLock(fLock);
	SweetSurfaceRef *ref = findRef(s->id, NULL);
	if (ref != NULL && ref->surface == s) {
		ref->retain(); // Keep the mappings alive while formatting the reply.
		IOLockUnlock(fLock);
		sweet_surface_put(s);
		*refOut = ref;
		*existing = true;
		return kIOReturnSuccess;
	}
	IOLockUnlock(fLock);

	ref = OSTypeAlloc(SweetSurfaceRef);
	if (ref == NULL || !ref->init()) {
		OSSafeReleaseNULL(ref);
		sweet_surface_put(s);
		return kIOReturnNoMemory;
	}
	s->retain();
	ref->surface = s;
	ref->count = 1;
	ref->data = s->memory->createMappingInTask(fTask, 0, kIOMapAnywhere | s->mapCache);
	ref->state = s->state->createMappingInTask(fTask, 0, kIOMapAnywhere | kIOMapReadOnly);
	if (ref->data == NULL || ref->state == NULL) {
		ref->release();
		return kIOReturnVMError;
	}
	IOLockLock(fLock);
	SweetSurfaceRef *raced = findRef(s->id, NULL);
	if (raced != NULL && raced->surface == s) {
		/* The winner already owns the mapping for this client. */
		raced->retain();
		IOLockUnlock(fLock);
		ref->release();
		*refOut = raced;
		*existing = true;
		return kIOReturnSuccess;
	}
	bool inserted = fRefs->setObject(ref);
	IOLockUnlock(fLock);
	if (!inserted) {
		ref->release();
		return kIOReturnNoMemory;
	}
	*refOut = ref;
	return kIOReturnSuccess;
}

static void
put32(uint8_t *p, uint32_t off, uint32_t v)
{
	memcpy(p + off, &v, 4);
}

static void
put64(uint8_t *p, uint32_t off, uint64_t v)
{
	memcpy(p + off, &v, 8);
}

/* IOSurface.framework's lock result (copied to IOSurfaceClient + 0x68). */
static void
sweet_surface_fill_result(SweetSurface *s, SweetSurfaceRef *ref, uint8_t *out)
{
	bzero(out, SWEET_SURFACE_RESULT_SIZE);
	put64(out, 0x00, ref->data->getAddress());
	put64(out, 0x08, ref->state->getAddress());
	put64(out, 0x10, ref->state->getAddress() + SWEET_SURFACE_TIMESTAMPS);
	put32(out, 0x18, s->id);
	put32(out, 0x1c, s->allocSize);
	put32(out, 0x20, s->width);
	put32(out, 0x24, s->height);
	put32(out, 0x28, s->bytesPerRow);
	put32(out, 0x2c, s->offset);
	put32(out, 0x30, s->pixelFormat);
	put32(out, 0x34, s->allocSize);
	put32(out, 0x38, s->planeCount);
	memcpy(out + 0x40, &s->bytesPerElement, 2);
	out[0x42] = s->elementWidth;
	out[0x43] = s->elementHeight;
	put32(out, 0x44, s->cacheMode);
	put32(out, 0x50, s->parentID);
	put32(out, 0x54, 1);
	for (uint32_t i = 0; i < s->planeCount; i++) {
		uint8_t *p = out + 0x68 + i * 0x80;
		const struct sweet_surface_plane *pl = &s->planes[i];
		put32(p, 0x00, pl->width);
		put32(p, 0x04, pl->height);
		/* iOS 16 IOSurfaceClient reads rows at client+0xe0+plane*0x80. */
		put32(p, 0x10, pl->bytesPerRow);
		put32(p, 0x0c, pl->offset);
		put32(p, 0x14, pl->size);
		memcpy(p + 0x18, &pl->bytesPerElement, 2);
		p[0x1a] = pl->elementWidth;
		p[0x1b] = pl->elementHeight;
	}
}

// IOUserClient provides pageable OOL buffers. A successful prepare always
// owns one complete, even if copying stops before the end of the request.
static IOReturn
sweet_read_descriptor(IOMemoryDescriptor *descriptor, void *buf, uint32_t len)
{
	IOReturn status = descriptor->prepare(kIODirectionOut);
	if (status != kIOReturnSuccess) return status;
	const auto copied = descriptor->readBytes(0, buf, len);
	status = descriptor->complete(kIODirectionOut);
	return copied == len ? status : kIOReturnIOError;
}

static IOReturn
sweet_struct_out(IOExternalMethodArguments *args, const void *buf, uint32_t len)
{
	if (args->structureOutputDescriptor != NULL) {
		auto *descriptor = args->structureOutputDescriptor;
		if (len > descriptor->getLength()) return kIOReturnNoSpace;
		if (len) {
			IOReturn status = descriptor->prepare(kIODirectionIn);
			if (status != kIOReturnSuccess) return status;
			const auto copied = descriptor->writeBytes(0, buf, len);
			status = descriptor->complete(kIODirectionIn);
			if (copied != len) return kIOReturnIOError;
			if (status != kIOReturnSuccess) return status;
		}
		args->structureOutputDescriptorSize = len;
		return kIOReturnSuccess;
	}
	if (args->structureOutput == NULL || len > args->structureOutputSize) {
		return kIOReturnNoSpace;
	}
	memcpy(args->structureOutput, buf, len);
	args->structureOutputSize = len;
	return kIOReturnSuccess;
}

/* Map s for this client and answer with its lock result. Takes s's user count. */
IOReturn
IOSurfaceRootUserClient::returnSurface(SweetSurface *s, IOExternalMethodArguments *args)
{
	SweetSurfaceRef *ref = NULL;
	bool existing = false;
	IOReturn ret = addRef(s, &ref, &existing);
	if (ret != kIOReturnSuccess) {
		return ret;
	}
	uint32_t bytes = SWEET_SURFACE_RESULT_SIZE;
#ifdef NX769J_RESIDENT_IO
	// The wider NX789J client reserves 0xc68 bytes. Return only populated planes.
	const uint64_t capacity = args->structureOutputDescriptor ?
	    args->structureOutputDescriptor->getLength() : args->structureOutputSize;
	const bool wide = capacity >= 0xc68;
	const uint32_t planes = s->planeCount ? s->planeCount : 1;
	if (wide) bytes = 0x88 + 0x98 * planes;
#endif
	uint8_t *out = (uint8_t *)IOMallocZeroData(bytes);
	if (out == NULL) {
		ret = kIOReturnNoMemory;
	} else {
#ifdef NX769J_RESIDENT_IO
		if (wide) {
			put64(out, 0, ref->data->getAddress());
			put64(out, 8, ref->state->getAddress());
			put64(out, 0x10, ref->state->getAddress() + SWEET_SURFACE_TIMESTAMPS);
			put32(out, 0x18, s->id);
			put64(out, 0x20, s->allocSize);
			put64(out, 0x28, s->width);
			put64(out, 0x30, s->height);
			put64(out, 0x38, s->bytesPerRow);
			put64(out, 0x40, s->offset);
			put32(out, 0x48, s->pixelFormat);
			put32(out, 0x58, s->planeCount);
			memcpy(out + 0x60, &s->bytesPerElement, 2);
			out[0x62] = s->elementWidth;
			out[0x63] = s->elementHeight;
			put32(out, 0x64, s->cacheMode);
			put32(out, 0x70, s->parentID);
			put32(out, 0x74, 1);
			for (unsigned i = 0; i < planes; ++i) {
				uint8_t *p = out + 0x88 + 0x98 * i;
				const auto &pl = s->planes[i];
				put64(p, 0, s->planeCount ? pl.width : s->width);
				put64(p, 8, s->planeCount ? pl.height : s->height);
				put64(p, 0x18, s->planeCount ? pl.offset : s->offset);
				put64(p, 0x20, s->planeCount ? pl.bytesPerRow : s->bytesPerRow);
				put64(p, 0x28, s->planeCount ? pl.size : s->allocSize - s->offset);
				memcpy(p + 0x30, s->planeCount ? &pl.bytesPerElement : &s->bytesPerElement, 2);
				p[0x32] = s->planeCount ? pl.elementWidth : s->elementWidth;
				p[0x33] = s->planeCount ? pl.elementHeight : s->elementHeight;
			}
		} else
#endif
		sweet_surface_fill_result(s, ref, out);
		if (existing) {
			put64(out, 0x00, ~0ULL);        /* "already yours": use the cached client */
		}
		ret = sweet_struct_out(args, out, bytes);
		IOFreeData(out, bytes);
	}
	if (ret != kIOReturnSuccess && !existing) {
		/* The caller never learns the id: undo this create/lookup. */
		trapRelease((void *)(uintptr_t)s->id, NULL, NULL, NULL, NULL, NULL);
	}
	ref->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::create(IOExternalMethodArguments *args)
{
	const char *buf = (const char *)args->structureInput;
	uint32_t len = args->structureInputSize;
	char *copy = NULL;
	IOReturn ret;

	if (args->structureInputDescriptor != NULL) {
		const auto length = args->structureInputDescriptor->getLength();
		if (len || length == 0 || length > SWEET_SURFACE_MAX_PROPS) {
			return kIOReturnBadArgument;
		}
		len = (uint32_t)length;
		copy = (char *)IOMallocData(len);
		if (copy == NULL) {
			return kIOReturnNoMemory;
		}
		ret = sweet_read_descriptor(args->structureInputDescriptor, copy, len);
		if (ret != kIOReturnSuccess) {
			IOFreeData(copy, len);
			return ret;
		}
		buf = copy;
	}
	OSObject *obj = (buf != NULL && len > 0) ? OSUnserializeXML(buf, len) : NULL;
	if (copy != NULL) {
		IOFreeData(copy, len);
	}
	OSDictionary *props = OSDynamicCast(OSDictionary, obj);
	if (props == NULL) {
		OSSafeReleaseNULL(obj);
		IOLog("SWEET SURF: create: bad property dictionary (%u bytes)\n", len);
		return kIOReturnBadArgument;
	}

	SweetSurface *s = sweet_surface_alloc();
	if (s == NULL) {
		props->release();
		return kIOReturnNoMemory;
	}
	s->parentID = args->scalarInputCount > 0 ? (uint32_t)args->scalarInput[0] : 0;
	ret = sweet_surface_layout(s, props);
	if (ret == kIOReturnSuccess) {
		IOBufferMemoryDescriptor *mem = NULL;
		if ((uint64_t)OSAddAtomic64(s->allocSize, (volatile SInt64 *)&sweet_surface_wired) +
		    s->allocSize <= SWEET_SURFACE_WIRED_MAX) {
			mem = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
                            uint32_t(kIODirectionInOut) | uint32_t(kIOMemoryKernelUserShared), s->allocSize, page_size);
		}
		if (mem == NULL) {
			OSAddAtomic64(-(SInt64)s->allocSize, (volatile SInt64 *)&sweet_surface_wired);
			ret = kIOReturnNoMemory;
		} else {
			bzero(mem->getBytesNoCopy(), s->allocSize);
			houji_surface_clean_new_zeros(mem->getBytesNoCopy(),s->allocSize);
			s->memory = mem;
			s->mapCache = kIOMapDefaultCache;
			if (!sweet_surface_publish(s)) {
				ret = kIOReturnNoResources;
			}
		}
	}
	if (ret != kIOReturnSuccess || sweet_surface_creates_logged < 64) {
		char name[32];
		proc_selfname(name, sizeof(name));
		sweet_surface_creates_logged++;
		IOLog("SWEET SURF: %s create id %u %ux%u fmt 0x%x bpe %u bpr %u planes %u size %u keys %u -> 0x%x\n",
		    name, s->id, s->width, s->height, s->pixelFormat, s->bytesPerElement,
		    s->bytesPerRow, s->planeCount, s->allocSize, props->getCount(), ret);
	}
	props->release();
	if (ret != kIOReturnSuccess) {
		s->release();
		return ret;
	}
	ret = returnSurface(s, args);   /* takes the creator's user count */
	s->release();
	return ret;
}

static SweetSurface *sweet_surface_held(IOLock *, OSArray *, uint32_t);
static SweetSurface *sweet_surface_held_locked(OSArray *, uint32_t);

#ifdef NX769J_RESIDENT_IO
// 24A446 client+0x80 holds the timestamp region, not the state page.
// Init supplies the 48-bit default and the unmodified Mach timestamp.
// Set updates only masked bits and leaves the indexed timestamp intact.
static IOReturn
sweet_surface_set_detach(task_t owner, IOLock *lock, OSArray *refs, const bool &closed,
    const IOExternalMethodArguments *args)
{
	if (!owner || current_task() != owner) return kIOReturnNotPermitted;
	if (!lock || !refs || !args || !args->scalarInput || args->scalarInputCount != 4 ||
	    args->scalarOutputCount || args->asyncWakePort || args->asyncReferenceCount ||
	    args->structureInputDescriptor || args->structureInputSize ||
	    args->structureOutputDescriptor || args->structureOutputDescriptorSize ||
	    args->structureOutputSize || args->structureVariableOutputData) return kIOReturnBadArgument;
	const uint64_t *in = args->scalarInput;
	const uint64_t id = in[0], mask = in[1], bits = in[2], stamp = in[3];
	if (!id || id > UINT32_MAX) return kIOReturnBadArgument;
	if (stamp && (mask != UINT64_MAX || bits != 0x0000ffffffffffffull)) return kIOReturnUnsupported;

	// Keep this exact surface, including its state page, across client close.
	IOLockLock(lock);
	SweetSurface *s = closed ? nullptr : sweet_surface_held_locked(refs, uint32_t(id));
	IOLockUnlock(lock);
	if (!s) return kIOReturnNotFound;
	constexpr unsigned timeOffset = SWEET_SURFACE_TIMESTAMPS + 0x10;
	constexpr unsigned codeOffset = SWEET_SURFACE_TIMESTAMPS + 0x28;
	static_assert((timeOffset | codeOffset) % alignof(uint64_t) == 0);
	IOReturn result = kIOReturnIOError;
	auto *base = s->state ? static_cast<uint8_t *>(s->state->getBytesNoCopy()) : nullptr;
	if (base && !(uintptr_t(base) % alignof(uint64_t)) &&
	    s->state->getLength() >= codeOffset + sizeof(uint64_t)) {
		auto *code = reinterpret_cast<uint64_t *>(base + codeOffset);
		auto *time = reinterpret_cast<uint64_t *>(base + timeOffset);
		// Serialize short updates from different clients. Never change the
		// content seed, property seed, use counters or bulk attachments.
		IOLockLock(sweet_surface_lock);
		const uint64_t old = __atomic_load_n(code, __ATOMIC_RELAXED);
		__atomic_store_n(code, (old & ~mask) | (bits & mask), __ATOMIC_RELEASE);
		if (stamp) __atomic_store_n(time, stamp, __ATOMIC_RELEASE);
		IOLockUnlock(sweet_surface_lock);
		result = kIOReturnSuccess;
	}
	s->release();
	return result;
}

// 24A446 IOSurfaceClientGetBulkAttachments reads up to 0x84 bytes at
// shared+0x34. The bit order comes from _getDirtyMask. Byte 0x67 is padding.
namespace nx_bulk {
struct Field { uint8_t offset, length; };
static constexpr Field fields[] = {
	{0x00,32}, {0x20,16}, {0x30,8}, {0x38,1}, {0x39,1}, {0x3a,1},
	{0x3b,1}, {0x3c,1}, {0x3d,1}, {0x3e,1}, {0x3f,1}, {0x40,24},
	{0x58,4}, {0x5c,8}, {0x64,1}, {0x68,8}, {0x70,4}, {0x65,1},
	{0x66,1}, {0x74,12}, {0x80,2}, {0x82,2}
};
static constexpr uint32_t count = sizeof(fields) / sizeof(fields[0]);
static constexpr uint64_t all = (1ULL << count) - 1;
static constexpr uint32_t bytes = 0x84;
static_assert(count == 22 && 0x34 + bytes < SWEET_SURFACE_TIMESTAMPS, "24A446 shared page");

static uint8_t *sharedPage(SweetSurface *s)
{
	if (!s->state || s->state->getLength() < 0x34 + bytes) return nullptr;
	return static_cast<uint8_t *>(s->state->getBytesNoCopy());
}

using nx_values::Blob;

// Record the first accepted and rejected operation of each kind. Never
// export keys, values or client identifiers through the observer.
static IOReturn report(unsigned op, IOReturn status)
{
	static uint32_t seen;
	const unsigned index = op == 54 ? 4u : op - 8u;
	const uint32_t bit = 1u << (index + (status == kIOReturnSuccess ? 0u : 8u));
	if (!(__atomic_fetch_or(&seen, bit, __ATOMIC_RELAXED) & bit))
		IOLog("NX769J VALUES op=%u status=0x%x\n", op, unsigned(status));
	return status;
}

// A surface can outlive its table slot. Hold the actual object across
// mutation. Only value writers take the per-surface lock. The shared lock
// protects publication together with the bulk fields and the reader seed.
static void publishSize(SweetSurface *s, uint8_t *page)
{
	uint8_t any = 0;
	for (unsigned i = 0; i < bytes; ++i) any |= page[0x34 + i];
	const uint32_t size = s->values ? s->values->length - 12 : (any ? 8u : 0u);
	__atomic_store_n(reinterpret_cast<uint32_t *>(page + 0x28), size, __ATOMIC_RELEASE);
}

static IOReturn change(SweetSurface *s, unsigned selector, const uint8_t *data, unsigned n,
    uint32_t &seed)
{
	uint8_t *page = sharedPage(s);
	if (!page || !s->valueLock) return kIOReturnIOError;
	IOLockLock(s->valueLock);
	Blob *old = s->values, *next = nullptr;
	IOReturn status = nx_values::replace(old, selector, data, n, &next);
	if (!status) {
		IOLockLock(sweet_surface_lock);
		memcpy(&seed, page + 0x20, sizeof(seed));
		seed = (seed | 1u) + 2u;
		if (next) memcpy(next->wire() + 4, &seed, sizeof(seed));
		if (selector == 8) bzero(page + 0x34, bytes);
		s->values = next;
		publishSize(s, page);
		__atomic_store_n(reinterpret_cast<uint32_t *>(page + 0x20), seed, __ATOMIC_RELEASE);
		IOLockUnlock(sweet_surface_lock);
	}
	IOLockUnlock(s->valueLock);
	if (!status && old) old->release();
	return status;
}

// Selector 54 belongs to the calling client. A different connection must
// not be able to redefine the keys removed by this client's trap 8.
static IOReturn writeValues(IOLock *lock, OSArray *refs, Blob *&keys, bool &closed,
    unsigned selector, IOExternalMethodArguments *args)
{
	if (!lock || !refs || args->scalarInputCount ||
	    (args->structureInputDescriptor && args->structureInputSize)) return kIOReturnBadArgument;
	const bool registration = selector == 54;
	if (!registration && (args->structureOutputDescriptor || !args->structureOutput ||
	    args->structureOutputSize < sizeof(uint32_t))) return kIOReturnNoSpace;
	nx_values::Admission admission;
	if (!admission.ok) return kIOReturnBusy;
	auto *descriptor = args->structureInputDescriptor;
	const uint64_t length = descriptor ? descriptor->getLength() : args->structureInputSize;
	if (length <= 12 || length > nx_values::maxBytes ||
	    (!descriptor && !args->structureInput)) return kIOReturnBadArgument;
	// Snapshot an out-of-line request once. Never parse a mutable mapping.
	auto *input = static_cast<uint8_t *>(IOMallocData(length));
	if (!input) return kIOReturnNoMemory;
	IOReturn status = kIOReturnSuccess;
	if (descriptor) {
		status = sweet_read_descriptor(descriptor, input, uint32_t(length));
	} else {
		memcpy(input, args->structureInput, length);
	}
	uint32_t seed = 0;
	const unsigned n = unsigned(length) - 12;
	if (!status && registration) {
		status = nx_values::apply(nullptr, selector, input + 12, n);
		if (!status) {
			Blob *replacement = Blob::make(input + 12, n);
			if (!replacement) status = kIOReturnNoMemory;
			else {
				IOLockLock(lock);
				if (!closed) {
					Blob *old = keys;
					keys = replacement;
					replacement = old;
				} else status = kIOReturnNotFound;
				IOLockUnlock(lock);
				if (replacement) replacement->release();
			}
		}
	} else if (!status) {
		uint32_t id;
		memcpy(&id, input, sizeof(id));
		SweetSurface *s = sweet_surface_held(lock, refs, id);
		if (!s) status = kIOReturnNotFound;
		else {
			status = change(s, selector, input + 12, n, seed);
			s->release();
		}
	}
	IOFreeData(input, length);
	if (!status && !registration) return sweet_struct_out(args, &seed, sizeof(seed));
	return status;
}

static IOReturn clearBridged(IOLock *lock, OSArray *refs, Blob *&keys, uint32_t id, uint32_t &seed)
{
	nx_values::Admission admission;
	if (!admission.ok) return kIOReturnBusy;
	if (!lock || !refs || !id) return kIOReturnNotFound;
	// clientClose drops both references under this same lock.
	IOLockLock(lock);
	SweetSurface *s = sweet_surface_held_locked(refs, id);
	Blob *snapshot = s ? keys : nullptr;
	if (snapshot) snapshot->retain();
	IOLockUnlock(lock);
	if (!s) return kIOReturnNotFound;
	IOReturn status = change(s, 8, snapshot ? snapshot->wire() + 12 : nullptr,
	    snapshot ? snapshot->length - 12 : 0, seed);
	if (snapshot) snapshot->release();
	s->release();
	return status;
}

// Only surfaces held by this client are eligible. Retain across the client
// unlock and serialize shared-page writers across all clients. No user I/O
// or reference release occurs under the table lock.
static IOReturn
update(IOLock *lock, OSArray *refs, uint32_t id, uint64_t mask,
    const uint8_t *data, uint64_t size)
{
	if (size > bytes || (mask & ~all)) return kIOReturnBadArgument;
	for (unsigned i = 0; i < count; ++i) {
		if ((mask & (1ULL << i)) && fields[i].offset + fields[i].length > size)
			return kIOReturnBadArgument;
	}
	SweetSurface *s = sweet_surface_held(lock, refs, id);
	if (!s) return kIOReturnNotFound;
	uint8_t *page = sharedPage(s);
	if (!page) { s->release(); return kIOReturnIOError; }
	uint8_t *bulk = page + 0x34;
	IOLockLock(sweet_surface_lock);
	for (unsigned i = 0; i < count; ++i) {
		if (!(mask & (1ULL << i))) continue;
		const Field f = fields[i];
		if (data) memcpy(bulk + f.offset, data + f.offset, f.length);
		else bzero(bulk + f.offset, f.length);
	}
	publishSize(s, page);
	IOLockUnlock(sweet_surface_lock);
	s->release();
	// Bound output to the first write, straight-alpha write and removal.
	static unsigned seen;
	unsigned kind = !data ? 4 : ((mask & (1u << 14)) && data[0x64] == 1) ? 2 : 1;
	if (!(__atomic_fetch_or(&seen, kind, __ATOMIC_RELAXED) & kind)) {
		IOLog("NX769J bulk op=%s id=%u mask=0x%x\n",
		    kind == 4 ? "clear" : kind == 2 ? "straight" : "set", id, (uint32_t)mask);
	}
	return kIOReturnSuccess;
}

static IOReturn
set(IOLock *lock, OSArray *refs, IOExternalMethodArguments *args)
{
	// IOConnectCallMethod sends this fixed-size request in band.
	if (args->scalarInputCount || args->structureInputDescriptor ||
	    !args->structureInput || args->structureInputSize != 0xa0)
		return kIOReturnBadArgument;
	const auto *input = static_cast<const uint8_t *>(args->structureInput);
	uint64_t size, mask;
	uint32_t id;
	memcpy(&size, input + 0x88, sizeof(size));
	memcpy(&mask, input + 0x90, sizeof(mask));
	memcpy(&id, input + 0x98, sizeof(id));
	return update(lock, refs, id, mask, input, size);
}

// IOSurfaceClientUpdateNonBulkValueCache requests a dictionary with an
// empty key. The framework merges bulk fields itself after this reply.
static IOReturn
copyValues(IOLock *lock, OSArray *refs, IOExternalMethodArguments *args)
{
	if (args->scalarInputCount || args->structureInputDescriptor ||
	    !args->structureInput || args->structureInputSize != 13)
		return kIOReturnBadArgument;
	const auto *input = static_cast<const uint8_t *>(args->structureInput);
	if (input[12]) return kIOReturnBadArgument;
	uint32_t id;
	memcpy(&id, input, sizeof(id));
	SweetSurface *s = sweet_surface_held(lock, refs, id);
	if (!s) return kIOReturnNotFound;
	uint32_t reply[5] = {0, 0, 0, 0, kOSSerializeDictionary | kOSSerializeEndCollecton};
	static_assert(sizeof(kOSSerializeBinarySignature) == 4, "OSSerialize header");
	memcpy(&reply[3], kOSSerializeBinarySignature, sizeof(kOSSerializeBinarySignature));
	const auto *page = sharedPage(s);
	if (!page) { s->release(); return kIOReturnIOError; }
	IOLockLock(sweet_surface_lock);
	Blob *snapshot = s->values;
	if (snapshot) snapshot->retain();
	memcpy(&reply[1], page + 0x20, sizeof(reply[1]));
	uint32_t size;
	memcpy(&size, page + 0x28, sizeof(size));
	IOLockUnlock(sweet_surface_lock);
	s->release();
	if (!snapshot) return sweet_struct_out(args, reply, size ? sizeof(reply) : 0);
	IOReturn result = sweet_struct_out(args, snapshot->wire(), snapshot->length);
	snapshot->release();
	return result;
}
} // namespace nx_bulk

IOReturn
IOSurfaceRootUserClient::trapClearBulk(void *id, void *mask, void *, void *, void *, void *)
{
	if ((uintptr_t)id > UINT32_MAX) return kIOReturnBadArgument;
	return nx_bulk::update(fLock, fRefs, (uint32_t)(uintptr_t)id, (uintptr_t)mask,
	    nullptr, nx_bulk::bytes);
}

IOReturn
IOSurfaceRootUserClient::trapClearBridged(void *id, void *seedOut, void *, void *, void *, void *)
{
	if ((uintptr_t)id > UINT32_MAX) return kIOReturnBadArgument;
	uint32_t seed = 0;
	IOReturn ret = nx_bulk::clearBridged(fLock, fRefs, fBridged, (uint32_t)(uintptr_t)id, seed);
	if (ret == kIOReturnSuccess && seedOut && copyout(&seed, (user_addr_t)seedOut, sizeof(seed)))
		return nx_bulk::report(8, kIOReturnBadArgument);
	return nx_bulk::report(8, ret);
}
#endif

IOReturn
IOSurfaceRootUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target,
    __unused void *reference)
{
#ifdef NX769J_RESIDENT_IO
    if (selector == kSweetSurfaceSetDetachModeCode) {
        sweet_surf_log_once("sel", selector);
        return sweet_surface_set_detach(fTask, fLock, fRefs, fValuesClosed, args);
    }
    if (selector >= 36 && selector <= 41) {
        return nx_events::report(selector, fEvents.call(selector, args, sendEvent));
    }
#endif
	uint64_t arg0 = args->scalarInputCount > 0 ? args->scalarInput[0] : 0;

	switch (selector) {
#ifdef NX769J_RESIDENT_IO
	case kSweetSurfaceSetBulk:
		sweet_surf_log_once("sel", selector);
		return nx_bulk::set(fLock, fRefs, args);
	case kSweetSurfaceSetValues:
	case kSweetSurfaceRemoveValue:
	case kSweetSurfaceSetBridgedKeys:
		sweet_surf_log_once("sel", selector);
		return nx_bulk::report(selector,
		    nx_bulk::writeValues(fLock, fRefs, fBridged, fValuesClosed, selector, args));
	case kSweetSurfaceCopyValues:
		sweet_surf_log_once("sel", selector);
		return nx_bulk::report(selector, nx_bulk::copyValues(fLock, fRefs, args));
	case kSweetSurfaceSetYCbCrMatrix: {
		if (args->scalarInputCount != 2 || arg0 > UINT32_MAX || args->scalarInput[1] > UINT8_MAX)
			return kIOReturnBadArgument;
		uint8_t data[nx_bulk::bytes] = {};
		data[0x3a] = (uint8_t)args->scalarInput[1];
		sweet_surf_log_once("sel", selector);
		return nx_bulk::update(fLock, fRefs, (uint32_t)arg0, 1ULL << 5, data, sizeof(data));
	}
#endif
	case kSweetSurfaceLimits: {
#ifdef NX769J_RESIDENT_IO
		uint64_t capacity = args->structureOutputDescriptor ?
		    args->structureOutputDescriptor->getLength() : args->structureOutputSize;
		if (capacity >= 0x28) {
			uint8_t wide[0x28] = {};
			put32(wide, 0, page_size - 1);
			put32(wide, 4, SWEET_SURFACE_ROW_ALIGN - 1);
			put64(wide, 8, SWEET_SURFACE_MAX_DIM * 16);
			put64(wide, 0x10, SWEET_SURFACE_MAX_DIM);
			put64(wide, 0x18, SWEET_SURFACE_MAX_DIM);
			wide[0x22] = 1;
			sweet_surf_log_once("sel", selector);
			return sweet_struct_out(args, wide, sizeof(wide));
		}
#endif
		uint8_t limits[0x18] = { 0 };
		put32(limits, 0x0, SWEET_SURFACE_ROW_ALIGN - 1);
		put32(limits, 0x4, SWEET_SURFACE_ROW_ALIGN - 1);
		limits[0x16] = 1;
		sweet_surf_log_once("sel", selector);
		return sweet_struct_out(args, limits, sizeof(limits));
	}
	case kSweetSurfaceCreate:
		return create(args);
	case kSweetSurfaceLookup: {
		SweetSurface *s = sweet_surface_copy((uint32_t)arg0);
		IOReturn ret = kIOReturnNotFound;
		if (s != NULL) {
			ret = sweet_surface_get(s) ? returnSurface(s, args) : kIOReturnNotFound;
			s->release();
		}
		sweet_surf_log_once("sel", selector);
		return ret;
	}
	case kSweetSurfaceLookupFromPort: {
		OSObject *obj = NULL;
		IOReturn ret = IOUserClient::copyObjectForPortNameInTask(fTask, (mach_port_name_t)arg0, &obj);
		SweetSurface *s = OSDynamicCast(SweetSurface, obj);
		if (ret == kIOReturnSuccess) {
			ret = (s != NULL && sweet_surface_get(s)) ? returnSurface(s, args) : kIOReturnBadArgument;
		}
		OSSafeReleaseNULL(obj);
		sweet_surf_log_once("sel", selector);
		return ret;
	}
	case kSweetSurfaceCreatePort: {
		SweetSurface *s = sweet_surface_copy((uint32_t)arg0);
		if (s == NULL || args->scalarOutputCount < 1) {
			OSSafeReleaseNULL(s);
			return kIOReturnNotFound;
		}
		args->scalarOutput[0] = sweet_surface_port_in_task(s, fTask);
		args->scalarOutputCount = 1;
		s->release();
		sweet_surf_log_once("sel", selector);
		return kIOReturnSuccess;
	}
	default:
		/* Values, notifications, ownership, timestamps...: accept and ignore. */
		for (uint32_t i = 0; i < args->scalarOutputCount; i++) {
			args->scalarOutput[i] = 0;
		}
		if (args->structureOutput != NULL) {
			bzero(args->structureOutput, args->structureOutputSize);
		}
		sweet_surf_log_once("sel", selector);
		return kIOReturnSuccess;
	}
}

// IOSurfaceClientIsInUse reads the shared word at state+0x18.
// Resident tracks the two categories separately, as in NX789J T121.
static uint64_t houji_surface_use_stats[6]; // up/down/underflow/missing/overflow/zero-cache-bytes
static void houji_surface_clean_new_zeros(void *memory,uint64_t bytes)
{
    // Fresh, unpublished CPU-owned memory only: no dirty initialization lines
    // may later evict zeros over pixels written by the GPU.
    uint64_t ctr;__asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
    const uintptr_t line=uintptr_t(4) << ((ctr>>16)&15);
    const uintptr_t begin=uintptr_t(memory),end=begin+uintptr_t(bytes);
    for(uintptr_t at=begin;at<end;at+=line)__asm__ volatile("dc civac, %0"::"r"(at):"memory");
    __asm__ volatile("dsb ish":::"memory");
    __atomic_fetch_add(&houji_surface_use_stats[5],bytes,__ATOMIC_RELAXED);
}

#ifdef NX769J_RESIDENT_IO
static IOReturn houji_surface_use(IOLock *lock,OSArray *refs,void *id,bool up,void *category)
{
    const unsigned group = uint32_t(uintptr_t(category));
    if (group > 1) return kIOReturnBadArgument;
    IOReturn status = kIOReturnNotFound;
    unsigned stat = 3;
    IOLockLock(lock);
    for (unsigned i = 0; i < refs->getCount(); ++i) {
        auto *ref = static_cast<SweetSurfaceRef *>(refs->getObject(i));
        if (ref->surface->id != uint32_t(uintptr_t(id))) continue;
        const bool redundant = !up && !ref->use.held[group];
        const bool ok = ref->use.update(ref->surface->sharedUse(), group, up);
        stat = !ok ? 4 : redundant ? 2 : up ? 0 : 1;
        status = ok ? kIOReturnSuccess : kIOReturnNoResources;
        break;
    }
    IOLockUnlock(lock);
    __atomic_fetch_add(&houji_surface_use_stats[stat],1ull,__ATOMIC_RELAXED);
    return status;
}
#else
static IOReturn houji_surface_use(IOLock *lock,OSArray *refs,void *id,bool up,__unused void *category)
{
    SweetSurface *surface=sweet_surface_held(lock,refs,uint32_t(uintptr_t(id)));
    if(!surface){__atomic_fetch_add(&houji_surface_use_stats[3],1ull,__ATOMIC_RELAXED);return kIOReturnNotFound;}
    auto *count=reinterpret_cast<volatile uint64_t *>(static_cast<uint8_t *>(surface->state->getBytesNoCopy())+0x18);
    uint64_t after=0;auto result=houjiSurfaceUseAdjust(count,up,after);
    unsigned stat=result==HoujiSurfaceUseResult::Underflow?2:result==HoujiSurfaceUseResult::Overflow?4:up?0:1;
    __atomic_fetch_add(&houji_surface_use_stats[stat],1ull,__ATOMIC_RELAXED);
    surface->release();return result==HoujiSurfaceUseResult::Overflow?kIOReturnNoResources:kIOReturnSuccess;
}
#endif
IOReturn IOSurfaceRootUserClient::trapIncrementUse(void *id,void *category,void *,void *,void *,void *)
{return houji_surface_use(fLock,fRefs,id,true,category);}
IOReturn IOSurfaceRootUserClient::trapDecrementUse(void *id,void *category,void *,void *,void *,void *)
{return houji_surface_use(fLock,fRefs,id,false,category);}
extern "C" void houji_surface_use_report(void)
{
    uint64_t v[6];for(unsigned i=0;i<6;i++)v[i]=__atomic_load_n(&houji_surface_use_stats[i],__ATOMIC_RELAXED);
    IOLog("HOUJI SURFACE USE: inc=%llu dec=%llu underflow=%llu missing=%llu overflow=%llu zero-clean-bytes=%llu shared=0x18\n",v[0],v[1],v[2],v[3],v[4],v[5]);
}

static IOReturn
sweet_surface_seed_out(SweetSurface *s, void *seedOut, bool bump)
{
	uint32_t seed = bump ? OSIncrementAtomic((volatile SInt32 *)sweet_surface_seed(s)) + 1 :
	    *sweet_surface_seed(s);
	if (seedOut != NULL && copyout(&seed, (user_addr_t)seedOut, sizeof(seed)) != 0) {
		return kIOReturnBadArgument;
	}
	return kIOReturnSuccess;
}

/* Retained surface this client created or looked up, or NULL. */
static SweetSurface *
sweet_surface_held_locked(OSArray *refs, uint32_t id)
{
	for (unsigned int i = 0; i < refs->getCount(); i++) {
		SweetSurfaceRef *ref = (SweetSurfaceRef *)refs->getObject(i);
		if (ref && ref->surface && ref->surface->id == id) {
			ref->surface->retain();
			return ref->surface;
		}
	}
	return NULL;
}

static SweetSurface *
sweet_surface_held(IOLock *lock, OSArray *refs, uint32_t id)
{
	if (!lock || !refs || !id) return NULL;
	IOLockLock(lock);
	SweetSurface *s = sweet_surface_held_locked(refs, id);
	IOLockUnlock(lock);
	return s;
}

IOReturn
IOSurfaceRootUserClient::trapLock(void *id, __unused void *options, void *seedOut,
    void *, void *, void *)
{
	SweetSurface *s = sweet_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
	IOReturn ret = sweet_surface_seed_out(s, seedOut, false);
	s->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::trapUnlock(void *id, void *options, void *seedOut,
    void *, void *, void *)
{
	SweetSurface *s = sweet_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
	IOReturn ret = sweet_surface_seed_out(s, seedOut,
	    !((uintptr_t)options & kIOSurfaceLockReadOnly));
	s->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::trapRelease(void *id, void *, void *, void *, void *, void *)
{
	unsigned int index;
	IOLockLock(fLock);
	SweetSurfaceRef *ref = findRef((uint32_t)(uintptr_t)id, &index);
	if (ref != NULL && --ref->count == 0) {
		fRefs->removeObject(index);     /* unmaps and drops the user count */
	}
	IOLockUnlock(fLock);
	return ref != NULL ? kIOReturnSuccess : kIOReturnNotFound;
}

static IOExternalTrap sweet_surface_traps[] = {
	[kSweetSurfaceTrapIncrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapIncrementUse },
	[kSweetSurfaceTrapDecrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapDecrementUse },
	[kSweetSurfaceTrapLock]          = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapLock },
	[kSweetSurfaceTrapUnlock]        = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUnlock },
	[kSweetSurfaceTrapRelease]       = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapRelease },
	[kSweetSurfaceTrapReleaseFailed] = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapRelease },
#ifdef NX769J_RESIDENT_IO
    [6] = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapEventWait },
    [7] = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapEventSignal },
	[kSweetSurfaceTrapClearBridged]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapClearBridged },
	[kSweetSurfaceTrapClearBulk]     = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapClearBulk },
#endif
};

IOExternalTrap *
IOSurfaceRootUserClient::getTargetAndTrapForIndex(IOService **targetP, UInt32 index)
{
	if (index >= sizeof(sweet_surface_traps) / sizeof(sweet_surface_traps[0]) ||
	    !sweet_surface_traps[index].func) {
		sweet_surf_log_once("trap", index);
		return NULL;
	}
	sweet_surf_log_once("trap", index);
	*targetP = this;
	return &sweet_surface_traps[index];
}
#endif /* SWEET */
