// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP adapter for the NX769J SPMI sampler and Goodix frame worker.
// The keyboard and digitizer have independent report descriptors and work loops.
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOCatalogue.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSCollectionIterator.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSSymbol.h>
#include <libkern/c++/OSUnserialize.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <libkern/c++/OSArray.h>
#include <string.h>
#include "KeyReport.h"
#include "../hid/Nx769jHidPersonalities.h"
#if __has_feature(ptrauth_calls)
#include <ptrauth.h>
#endif

static_assert(sizeof(IOHIDDevice) == 0xd0, "D94AP IOHIDDevice extent");
extern "C" {
extern kmod_info_t g_kernel_kmod_info;
void nx769j_touch_start(void);
kern_return_t OSKextLoadKextWithIdentifier(const char *);
void native_hid_static_init(void) __asm__("__GLOBAL__sub_I_NativeHidInput.cpp");
void nx769j_hid_family_boot(void) __attribute__((weak));
void nx769j_hid_family_prepare(void) __attribute__((weak));
void nx769j_hid_family_construct(void) __attribute__((weak));
void nx769j_hid_family_start(void) __attribute__((weak));
}

namespace {
// Report 1: keyboard. Report 2: padding, Power, Volume +, Volume -, padding.
// The low bit used for Home on sheng is constant here. No test events.
constexpr uint8_t descriptor[] = {
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x08,0x81,0x02,
    0x75,0x08,0x95,0x01,0x81,0x03,
    0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
    0x75,0x08,0x95,0x06,0x81,0x00,
    0x85,0x02,0x05,0x0c,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x01,0x81,0x03,
    0x09,0x30,0x09,0xe9,0x09,0xea,0x95,0x03,0x81,0x02,
    0x75,0x04,0x95,0x01,0x81,0x03,0xc0
};

// As in UniXNU-sheng and houji, one collection contains ten fingers. Report 3
// carries tip, confidence, padding, contact ID, X and Y per finger, then count.
#define NX_FINGER \
    0x09,0x22,0xa1,0x02, 0x09,0x42,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x01,0x81,0x02, \
    0x09,0x47,0x81,0x02,0x75,0x06,0x95,0x01,0x81,0x03, \
    0x09,0x51,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02, \
    0x05,0x01,0x09,0x30,0x15,0x00,0x26,0xff,0x7f,0x75,0x10,0x95,0x01,0x81,0x02, \
    0x09,0x31,0x81,0x02,0x05,0x0d,0xc0
constexpr uint8_t digitizerDescriptor[] = {
    0x05,0x0d,0x09,0x04,0xa1,0x01,0x85,0x03,
    NX_FINGER, NX_FINGER, NX_FINGER, NX_FINGER, NX_FINGER,
    NX_FINGER, NX_FINGER, NX_FINGER, NX_FINGER, NX_FINGER,
    0x09,0x54,0x75,0x08,0x95,0x01,0x15,0x00,0x25,0x0a,0x81,0x02,0xc0
};
#undef NX_FINGER

namespace edge {
enum {kSlots=256,kDispatch=198,kGetType=18,kGetInteger=23,kSetInteger=24,kGetFixed=25,kContacts=256};
enum : uint32_t {kDigitizer=11,kX=0xB0000,kY=0xB0001,kIndex=0xB0005,kMask=0xB0007,kTouch=0xB0009,kMaskTouch=2,kFromEdgeTip=0x800};
// 48 panel pixels of 1116 x 2480 in the driver's normalised IOFixed coordinates.
static const int32_t kEdgeX=48*65536/1116,kEdgeY=48*65536/2480;
#if __has_feature(ptrauth_calls)
static void (*originalDispatch)(IOService *,OSObject *,IOOptionBits);
#else
static uintptr_t originalDispatch;
#endif
static bool fromEdge[kContacts];
static volatile uint32_t beginnings, edgings, skipped;
static bool ready() { return originalDispatch != nullptr; }
static uint32_t begun() { return beginnings; }
static uint32_t atEdge() { return edgings; }
static uint32_t missed() { return skipped; }
#if __has_feature(ptrauth_calls)
// arm64e (iPadOS 27): an object's vtable pointer is signed with the DA key (address of the object, discriminator 0xcda1 of OSMetaClassBase),
// each slot with the IA key (address of the slot, the discriminator of the virtual function). IOHIDFamily-2238.120.5 keeps the slot numbers
// above; the discriminators are those of 24A446's vtables.
enum : uint16_t {kDivDispatch=0x1134,kDivGetType=0x8758,kDivGetInteger=0x02c5,kDivSetInteger=0x130e,kDivGetFixed=0xf637,kVptrDiscriminator=0xcda1};
static void **vtableOf(void *object) {
    return reinterpret_cast<void **>(ptrauth_auth_data(*reinterpret_cast<void **>(object),ptrauth_key_process_independent_data,
        ptrauth_blend_discriminator(object,kVptrDiscriminator)));
}
template <typename R,typename... A> static R call(void *object,unsigned slot,uint16_t diversity,A... args) {
    void **entry=vtableOf(object)+slot;
    void *function=ptrauth_auth_and_resign(*entry,ptrauth_key_function_pointer,ptrauth_blend_discriminator(entry,diversity),
        ptrauth_key_function_pointer,0);
    return reinterpret_cast<R (*)(void *,A...)>(function)(object,args...);
}
#else
template <typename R,typename... A> static R call(void *object,unsigned slot,uint16_t,A... args) {
    return reinterpret_cast<R (*)(void *,A...)>((*reinterpret_cast<uintptr_t **>(object))[slot])(object,args...);
}
enum : uint16_t {kDivDispatch=0,kDivGetType=0,kDivGetInteger=0,kDivSetInteger=0,kDivGetFixed=0};
#endif
// One finger event; true when it now carries the bit.
static bool mark(void *child) {
    if(call<uint32_t,IOOptionBits>(child,kGetType,kDivGetType,0)!=kDigitizer)return false;   // the scan-time vendor child
    const uint32_t index=(uint32_t)call<int32_t,uint32_t,IOOptionBits>(child,kGetInteger,kDivGetInteger,kIndex,0);
    if(index>=kContacts) {skipped = skipped + 1;return false;}
    const uint32_t mask=(uint32_t)call<int32_t,uint32_t,IOOptionBits>(child,kGetInteger,kDivGetInteger,kMask,0);
    const bool touch=call<int32_t,uint32_t,IOOptionBits>(child,kGetInteger,kDivGetInteger,kTouch,0)!=0;
    if((mask&kMaskTouch) && touch) {   // the contact begins: its position now decides
        const int32_t x=call<int32_t,uint32_t,IOOptionBits>(child,kGetFixed,kDivGetFixed,kX,0),y=call<int32_t,uint32_t,IOOptionBits>(child,kGetFixed,kDivGetFixed,kY,0);
        fromEdge[index]=x<kEdgeX || x>65536-kEdgeX || y<kEdgeY || y>65536-kEdgeY;
        beginnings = beginnings + 1;
        if(fromEdge[index])edgings = edgings + 1;
    }
    const bool edged=fromEdge[index];
    if(edged)call<void,uint32_t,int32_t,IOOptionBits>(child,kSetInteger,kDivSetInteger,kMask,(int32_t)(mask|kFromEdgeTip),0);
    if(!touch && (mask&kMaskTouch))fromEdge[index]=false;   // the lift keeps the bit; the next contact with this index starts fresh
    return edged;
}
static void dispatch(IOService *self,OSObject *event,IOOptionBits options) {
    if(event && call<uint32_t,IOOptionBits>(event,kGetType,kDivGetType,0)==kDigitizer) {
        OSArray *children=*reinterpret_cast<OSArray **>(reinterpret_cast<uint8_t *>(event)+24);
        if(children && OSDynamicCast(OSArray,children) && children->getCount()) {
            // A collection (the driver's touch-screen dispatch): its mask is the union of its fingers', so it takes the bit as well.
            bool any=false;
            for(unsigned i=0;i<children->getCount();++i) {
                OSObject *child=children->getObject(i);
                if(child && child->metaCast("IOHIDEvent"))any|=mark(child);
                else skipped = skipped + 1;
            }
            if(any) {
                const uint32_t mask=(uint32_t)call<int32_t,uint32_t,IOOptionBits>(event,kGetInteger,kDivGetInteger,kMask,0);
                call<void,uint32_t,int32_t,IOOptionBits>(event,kSetInteger,kDivSetInteger,kMask,(int32_t)(mask|kFromEdgeTip),0);
            }
        } else if(!children) mark(event);   // one transducer dispatched on its own
    }
#if __has_feature(ptrauth_calls)
    originalDispatch(self,event,options);
#else
    reinterpret_cast<void (*)(IOService *,OSObject *,IOOptionBits)>(originalDispatch)(self,event,options);
#endif
}
// This device's own event driver gets the wrapped copy; any other driver keeps the original table.
#if __has_feature(ptrauth_calls)
// The copy's slots are signed for their new addresses, each with its own discriminator. Those are Apple's: the diversity of each slot's
// authenticated fixup in 24A446's kernelcache (IOHIDEventDriver's vtable, 220 slots, IOHIDFamily-2238.120.5; ipsw kernel cpp --methods).
// They are not searched for: a kernel pointer's PAC has about 24 bits, so among 65536 discriminators a slot often has a second one whose
// signature for the old address is the same, and the first match found was then wrong for the copy (slot 214, 0xcca1: a PAC failure in
// IOHIDFamily and dead touch, untagged-31ec7a92ba). Every slot is checked against the original table before the copy is used; a table that
// is not this one (another OS build) is left alone.
static const uint16_t kSlotDiversity[]={
    0x3771,0x56b7,0xbaa2,0x3607,0x2e4a,0x3a87,0x89a9,0xfffc,0xfc74,0x5635,0xbe60,0x32e5,
    0x9209,0x4a6a,0xedc5,0x5c68,0x6a10,0x7a2a,0xaf75,0x137e,0x0655,0x43aa,0x12e9,0x4578,
    0x4275,0xff53,0x1814,0x122e,0x13f6,0x1d35,0xacb1,0x7eb0,0x1262,0x82eb,0x164e,0x37a5,
    0xb659,0x6c51,0xa20f,0xb3b6,0x6bcb,0x5a20,0x5062,0x00d7,0x7c85,0x8a26,0x3539,0x688b,
    0x1e60,0x1955,0x0689,0xc256,0xa383,0xf021,0x1f0a,0xb4bb,0x8ffc,0xb5b9,0x8764,0x5d96,
    0x80d9,0x0c9c,0x5d0a,0xcbcc,0x617d,0x848a,0x2312,0x3540,0xc257,0x3025,0x9fc2,0x5038,
    0xc666,0x6cc3,0x550c,0xa19a,0xa51b,0x4577,0x573c,0x1a4e,0x6c3d,0xb049,0xc4b2,0xc90d,
    0x7d59,0x4897,0x3c68,0xb085,0x4529,0x639f,0xccfb,0x55eb,0xe933,0xaec3,0x5ec5,0x5219,
    0xc6b2,0x8a43,0x4a20,0xd9f2,0x981a,0xa27f,0xc4f9,0x6b87,0x60a1,0x7e78,0x36aa,0x86ef,
    0x9be9,0x7318,0x93b7,0x638e,0x61a6,0x9175,0x136b,0xdb58,0x4a31,0x0988,0x5393,0xabe0,
    0x0ad9,0x6c99,0xd52d,0xe213,0x308f,0xd78d,0x3a1d,0xa390,0x240b,0x1b89,0x8d3c,0x2652,
    0x7f14,0x0759,0x63c4,0x800f,0x9cc2,0x02ac,0x785f,0xcc6b,0x82cd,0x808e,0x37ce,0xa4c7,
    0xe8de,0xa343,0x4bc0,0xf8a6,0xac7f,0x7974,0xea1b,0x4b35,0x9eb4,0x595a,0x5b2b,0x699e,
    0x2b52,0xf40e,0x0ddb,0x0f88,0x8700,0x36c3,0x058e,0xf16e,0x3a71,0xda1e,0x10b6,0x8654,
    0x96c3,0x4cb5,0x19b8,0x6518,0x5717,0xd2bf,0x09fa,0xad91,0xd335,0x4902,0xae57,0xaad9,
    0x5299,0xe604,0x8660,0x0189,0xc3de,0x41f6,0x5c1e,0xb54e,0xef25,0x4bdd,0xefa8,0x9835,
    0xae71,0x67cf,0xa85e,0x7b4f,0x4abb,0xc0d0,0x1134,0x7eca,0xf128,0xc748,0xa49a,0xde1d,
    0x90ba,0xea29,0xce88,0xc62d,0x0078,0x0dce,0x454b,0xc58b,0xe23b,0x2684,0xcca1,0xfe11,
    0x69fc,0xaaca,0x6518,0x7547,
};
static constexpr unsigned kDriverSlots=sizeof(kSlotDiversity)/sizeof(kSlotDiversity[0]);
static_assert(kDriverSlots>kDispatch && kDriverSlots<=kSlots,"the dispatch slot lies in the table");
static void install(IORegistryEntry *driver) {
    if(originalDispatch || !driver)return;
    if(kSlotDiversity[kDispatch]!=kDivDispatch)return;
    // The table fits these classes only, each checked in 24A446's kernelcache to have exactly these 220 slots with these discriminators:
    // IOHIDEventDriver, and AppleUserHIDEventService, its subclass that drives this device (the user-space HID driver's service). Any
    // other subclass may have slots past the table, which a copy of this size would lose.
    const OSMetaClass *meta=driver->getMetaClass();
    const char *name=meta?meta->getClassName():nullptr;
    if(!name || (strcmp(name,"IOHIDEventDriver") && strcmp(name,"AppleUserHIDEventService"))) return;
    void **table=vtableOf(driver);
    void **copy=static_cast<void **>(IOMalloc(kDriverSlots*sizeof(void *)));
    if(!copy)return;
    unsigned copied=0;
    for(unsigned i=0;i<kDriverSlots;++i) {
        void *entry=table[i];
        void *function=entry?ptrauth_strip(entry,ptrauth_key_function_pointer):nullptr;
        if(!entry || ptrauth_sign_unauthenticated(function,ptrauth_key_function_pointer,
               ptrauth_blend_discriminator(&table[i],kSlotDiversity[i]))!=entry) {
            copied=0;break;
        }
        if(i==kDispatch) {
            originalDispatch=reinterpret_cast<void (*)(IOService *,OSObject *,IOOptionBits)>(
                ptrauth_sign_unauthenticated(function,ptrauth_key_function_pointer,0));
            function=ptrauth_strip(reinterpret_cast<void *>(&dispatch),ptrauth_key_function_pointer);
        }
        copy[i]=ptrauth_sign_unauthenticated(function,ptrauth_key_function_pointer,ptrauth_blend_discriminator(&copy[i],kSlotDiversity[i]));
        copied=i+1;
    }
    if(copied!=kDriverSlots || !originalDispatch) {
        originalDispatch=nullptr;IOFree(copy,kDriverSlots*sizeof(void *));return;
    }
    __asm__ volatile("dmb ish":::"memory");
    *reinterpret_cast<void **>(driver)=ptrauth_sign_unauthenticated(copy,ptrauth_key_process_independent_data,
        ptrauth_blend_discriminator(driver,kVptrDiscriminator));
}
#else
static void install(IORegistryEntry *driver) {
    if(originalDispatch || !driver)return;
    uintptr_t *table=*reinterpret_cast<uintptr_t **>(driver);
    uintptr_t *copy=static_cast<uintptr_t *>(IOMalloc(kSlots*sizeof(uintptr_t)));
    if(!copy)return;
    memcpy(copy,table,kSlots*sizeof(uintptr_t));
    originalDispatch=copy[kDispatch];copy[kDispatch]=(uintptr_t)&dispatch;
    __asm__ volatile("dmb ish":::"memory");
    *reinterpret_cast<uintptr_t **>(driver)=copy;
}
#endif
}  // namespace edge

// Search only this provider's subtree. A global event service may be unrelated.
unsigned attachment(IORegistryEntry *parent, unsigned depth) {
    if (!depth) return 0;
    auto children = parent->getChildIterator(gIOServicePlane);
    if (!children) return 0;
    unsigned result = 0;
    while (OSObject *object = children->getNextObject()) {
        auto child = OSDynamicCast(IOService, object);
        if (!child || child->isInactive()) continue;
        if (child->metaCast("IOHIDInterface")) result |= 1;
        if (child->metaCast("IOHIDEventDriver")) result |= 2;
        if (child->metaCast("IOHIDEventService") && (child->getState() & kIOServiceRegisteredState)) result |= 4;
        result |= attachment(child, depth - 1);
    }
    children->release();
    return result;
}

IOService *eventDriver(IOService *parent, unsigned depth) {
    if (!depth) return nullptr;
    auto children = parent->getChildIterator(gIOServicePlane);
    if (!children) return nullptr;
    IOService *found = nullptr;
    while (OSObject *object = children->getNextObject()) {
        auto child = OSDynamicCast(IOService, object);
        if (child) found = child->metaCast("IOHIDEventDriver") ? child : eventDriver(child, depth - 1);
        if (found) break;
    }
    children->release();
    return found;
}

static void installEdge(IOService *digitizer) {
    if (!digitizer || digitizer->isInactive() || edge::ready()) return;
    IOService *driver = eventDriver(digitizer, 4);
    if (!driver) return;
    edge::install(driver);
    if (edge::ready()) printf("NX769J HID edge wrapper installed\n");
}
}

class NativeHidInput : public IOHIDDevice {
    OSDeclareDefaultStructors(NativeHidInput)
    IOWorkLoop *loop = nullptr;
    bool touch = false;
public:
    void setDigitizer() { touch = true; }
    IOWorkLoop *getWorkLoop() const override { return loop; }
    OSString *newTransportString() const override { return OSString::withCString(touch ? "SPI" : "SPMI"); }
    OSString *newProductString() const override {
        return OSString::withCString(touch ? "NX769J GT9916R" : "NX769J side keys");
    }
    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(touch ? digitizerDescriptor : descriptor,
            touch ? sizeof(digitizerDescriptor) : sizeof(descriptor), kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    bool start(IOService *provider) override {
        loop = IOWorkLoop::workLoop();
        if (touch && (!setProperty("DisplayIntegrated", true) || !setProperty("DigitizerCollectionDispatch", true)))
            return false;
        return loop && setProperty("HIDDefaultBehavior", true) && setProperty("Built-In", true) &&
            IOHIDDevice::start(provider);
    }
    void free() override {
        OSSafeReleaseNULL(loop);
        IOHIDDevice::free();
    }
    IOReturn submit(const uint8_t *report, unsigned size) {
        auto buffer = IOBufferMemoryDescriptor::withBytes(report, size, kIODirectionNone);
        if (!buffer) return kIOReturnNoMemory;
        IOReturn status = handleReport(buffer, kIOHIDReportTypeInput, 0);
        buffer->release();
        return status;
    }
};
OSDefineMetaClassAndStructors(NativeHidInput, IOHIDDevice)

// Hold the initial references for the lifetime of this diagnostic boot. Start
// the Goodix worker only after publishing its owner. It never touches the keys.
static NativeHidInput *device, *digitizer;
static nx769j_keys::ConsumerReportQueue keyReports;
static unsigned keyReportsAccepted, keyReportsRefused;

static unsigned publishHidPersonalities() {
    // Resident MH_EXECUTE has no IOHIDFamily Info.plist, so IOHIDResource and
    // the event-driver personalities are published from the rewritten donor
    // catalogue. NX769J Digitizer matches Goodix usage page 0x0d usage 4.
    if (!gIOCatalogue) {
        printf("NX769J HID catalogue absent\n");
        return 0;
    }
    OSObject *parsed = OSUnserializeXML(nx769j_hid_personalities);
    OSDictionary *dict = OSDynamicCast(OSDictionary, parsed);
    if (!dict) {
        printf("NX769J HID personalities parse failed\n");
        OSSafeReleaseNULL(parsed);
        return 0;
    }
    OSArray *array = OSArray::withCapacity(dict->getCount());
    OSCollectionIterator *iter = OSCollectionIterator::withCollection(dict);
    if (!array || !iter) {
        printf("NX769J HID personalities array failed\n");
        OSSafeReleaseNULL(iter);
        OSSafeReleaseNULL(array);
        parsed->release();
        return 0;
    }
    unsigned count = 0;
    while (OSObject *next = iter->getNextObject()) {
        OSSymbol *key = OSDynamicCast(OSSymbol, next);
        OSDictionary *person = key ? OSDynamicCast(OSDictionary, dict->getObject(key)) : nullptr;
        if (person && array->setObject(person)) count++;
    }
    bool added = count && gIOCatalogue->addDrivers(array, true);
    printf("NX769J HID personalities=%u added=%u\n", count, added ? 1 : 0);
    iter->release();
    array->release();
    parsed->release();
    return added ? count : 0;
}

static NativeHidInput *startInput(IOService *resource, bool touch) {
    auto input = new NativeHidInput;
    if (input && touch) input->setDigitizer();
    bool valid = input && input->metaCast("IOHIDDevice") && input->init();
    bool attached = valid && input->attach(resource);
    bool started = attached && input->start(resource);
    printf("NX769J HID %s init=%u attach=%u start=%u\n", touch ? "digitizer" : "keys", valid, attached, started);
    if (started) return input;
    if (attached) input->detach(resource);
    OSSafeReleaseNULL(input);
    return nullptr;
}

extern "C" void nx769j_hid_start(void) {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-hid", &enabled, sizeof(enabled)) || enabled != 1) return;
    if (nx769j_hid_family_prepare) {
        // Family OSMetaClass constructors only stall for registration when
        // preModLoad is active. The resident image has no IOHIDFamily kext, so
        // the kernel identifier records those classes with the other board
        // drivers. Kext starts run after postModLoad so IOHIDResource can match.
        nx769j_hid_family_prepare();
        void *familyHandle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
        if (!familyHandle) {
            printf("NX769J HID family no metaclass handle\n");
        } else {
            if (nx769j_hid_family_construct) nx769j_hid_family_construct();
            auto familyMeta = OSMetaClass::postModLoad(familyHandle);
            printf("NX769J HID family meta=0x%x\n", (unsigned)familyMeta);
        }
        if (nx769j_hid_family_start) nx769j_hid_family_start();
    } else if (nx769j_hid_family_boot) {
        nx769j_hid_family_boot();
    }
    const OSSymbol *name = OSSymbol::withCString("IOHIDDevice");
    auto meta = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    unsigned size = meta ? meta->getClassSize() : 0;
    OSSafeReleaseNULL(name);
    // Resident kernels embed the original family, so a fileset kext load is
    // unnecessary once IOHIDDevice already has the D94AP size.
    kern_return_t status = KERN_SUCCESS;
    if (size != sizeof(IOHIDDevice)) {
        status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
        name = OSSymbol::withCString("IOHIDDevice");
        meta = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
        size = meta ? meta->getClassSize() : 0;
        OSSafeReleaseNULL(name);
        if (status && size == sizeof(IOHIDDevice)) status = KERN_SUCCESS;
    }
    if (!status && size == sizeof(IOHIDDevice)) publishHidPersonalities();
    auto match = !status && size == sizeof(IOHIDDevice) ? IOService::serviceMatching("IOHIDResource") : nullptr;
    auto resource = match ? IOService::waitForMatchingService(match, 5000000000ULL) : nullptr;
    OSSafeReleaseNULL(match);
    printf("NX769J HID family=0x%x size=0x%x resource=%u\n", status, size, resource != nullptr);
    if (!resource) return;
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        resource->release();
        printf("NX769J HID no metaclass handle\n");
        return;
    }
    native_hid_static_init();
    auto result = OSMetaClass::postModLoad(handle);
    printf("NX769J HID meta=0x%x\n", (unsigned)result);
    if (!result) {
        device = startInput(resource, false);
        unsigned touch = 0;
        if (PE_parse_boot_argn("nx769j-touch", &touch, sizeof(touch)) && touch == 1)
            digitizer = startInput(resource, true);
    }
    resource->release();
    if (digitizer) nx769j_touch_start();
}

static void reportStatus(NativeHidInput *input, const char *name, unsigned &last) {
    if (!input) return;
    unsigned state = input->isInactive() ? 0 : 8 | attachment(input, 4);
    if (last == state) return;
    last = state;
    printf("NX769J HID %sinterface=%u driver=%u registered=%u active=%u\n", name,
        state & 1, (state >> 1) & 1, (state >> 2) & 1, state >> 3);
}

extern "C" void nx769j_hid_status(void) {
    static unsigned keys = ~0u, touch = ~0u;
    static uint32_t lastBegun, lastAtEdge, lastSkipped;
    reportStatus(device, "", keys);
    reportStatus(digitizer, "touch ", touch);
    if (digitizer) {
        installEdge(digitizer);
        if (edge::ready()) {
            const uint32_t b = edge::begun(), a = edge::atEdge(), s = edge::missed();
            if (b != lastBegun || a != lastAtEdge || s != lastSkipped) {
                printf("NX769J HID edge begun=%u at_edge=%u skipped=%u\n", b, a, s);
                lastBegun = b; lastAtEdge = a; lastSkipped = s;
            }
        }
    }
}

extern "C" int nx769j_hid_touch(const uint8_t *report, unsigned size) {
    static unsigned accepted, refused;
    if (!digitizer || digitizer->isInactive() || size != 62 || report[0] != 3 || !report[61] || report[61] > 10)
        return 0;
    IOReturn result = digitizer->submit(report, size);
    unsigned n = result ? ++refused : ++accepted;
    if (n <= 3 || n % 128 == 0)
        printf("NX769J HID report=3 contacts=%u status=0x%x accepted=%u refused=%u\n",
            report[61], result, accepted, refused);
    return result == kIOReturnSuccess;
}

extern "C" int nx769j_hid_keys(uint32_t down) {
	return keyReports.push(down) ? 1 : 0;
}

extern "C" void nx769j_hid_flush_keys(void) {
	constexpr unsigned kDrainBudget = 4;
	for (unsigned sent = 0; sent < kDrainBudget; ++sent) {
		uint32_t down = 0;
		if (!keyReports.front(down)) return;
		if (!device || device->isInactive()) return;
		uint8_t report[] = {nx769j_keys::kConsumerReportId, nx769j_keys::consumerReportMask(down)};
		IOReturn result = device->submit(report, sizeof(report));
		if (result != kIOReturnSuccess) {
			++keyReportsRefused;
			if (keyReportsRefused <= 3 || keyReportsRefused % 128 == 0)
				printf("NX769J HID report=2 mask=0x%x status=0x%x accepted=%u refused=%u pending=%u\n",
				    report[1], result, keyReportsAccepted, keyReportsRefused, keyReports.size());
			return;
		}
		keyReports.pop();
		++keyReportsAccepted;
	}
}
