// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP adapter for the NX769J SPMI sampler. The keyboard collection is for
// generic HID matching, as in UniXNU-sheng. Only physical Consumer bits are sent.
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

static_assert(sizeof(IOHIDDevice) == 0xd0, "D94AP IOHIDDevice extent");
extern "C" {
extern kmod_info_t g_kernel_kmod_info;
kern_return_t OSKextLoadKextWithIdentifier(const char *);
void native_hid_static_init(void) __asm__("__GLOBAL__sub_I_NativeHidInput.cpp");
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
}

class NativeHidInput : public IOHIDDevice {
    OSDeclareDefaultStructors(NativeHidInput)
    IOWorkLoop *loop = nullptr;
public:
    IOWorkLoop *getWorkLoop() const override { return loop; }
    OSString *newTransportString() const override { return OSString::withCString("SPMI"); }
    OSString *newProductString() const override { return OSString::withCString("NX769J side keys"); }
    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(descriptor, sizeof(descriptor), kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    bool start(IOService *provider) override {
        loop = IOWorkLoop::workLoop();
        return loop && setProperty("HIDDefaultBehavior", true) && setProperty("Built-In", true) &&
            IOHIDDevice::start(provider);
    }
    void free() override {
        OSSafeReleaseNULL(loop);
        IOHIDDevice::free();
    }
    IOReturn submit(uint8_t mask) {
        uint8_t report[] = {2, mask};
        auto buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
        if (!buffer) return kIOReturnNoMemory;
        IOReturn status = handleReport(buffer, kIOHIDReportTypeInput, 0);
        buffer->release();
        return status;
    }
};
OSDefineMetaClassAndStructors(NativeHidInput, IOHIDDevice)

// All three calls run on the side-key sampler. Hold the initial reference for
// its lifetime. Do not retry a partially registered metaclass or send on stop.
static NativeHidInput *device;
extern "C" void nx769j_hid_start(void) {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-hid", &enabled, sizeof(enabled)) || enabled != 1) return;
    auto status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
    const OSSymbol *name = OSSymbol::withCString("IOHIDDevice");
    const auto meta = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    const unsigned size = meta ? meta->getClassSize() : 0;
    OSSafeReleaseNULL(name);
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
    auto keys = result ? nullptr : new NativeHidInput;
    bool valid = keys && keys->metaCast("IOHIDDevice") && keys->init();
    bool attached = valid && keys->attach(resource);
    bool started = attached && keys->start(resource);
    printf("NX769J HID meta=0x%x init=%u attach=%u start=%u\n", (unsigned)result, valid, attached, started);
    if (started) device = keys;
    else {
        if (attached) keys->detach(resource);
        OSSafeReleaseNULL(keys);
    }
    resource->release();
}

extern "C" void nx769j_hid_status(void) {
    static unsigned last = ~0u;
    if (!device) return;
    unsigned state = device->isInactive() ? 0 : attachment(device, 4);
    if (last == state) return;
    last = state;
    printf("NX769J HID interface=%u driver=%u registered=%u active=%u\n",
        state & 1, (state >> 1) & 1, state >> 2, !device->isInactive());
}

extern "C" int nx769j_hid_keys(uint32_t down) {
    if (!device || device->isInactive() || (down & ~7u)) return 0;
    uint8_t mask = (uint8_t)(down << 1);
    IOReturn result = device->submit(mask);
    printf("NX769J HID report=2 mask=0x%x status=0x%x\n", mask, result);
    return result == kIOReturnSuccess;
}
