// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP adapter for the NX769J SPMI sampler and Goodix frame worker.
// The keyboard and digitizer have independent report descriptors and work loops.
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
void nx769j_touch_start(void);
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
    reportStatus(device, "", keys);
    reportStatus(digitizer, "touch ", touch);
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
    if (!device || device->isInactive() || (down & ~7u)) return 0;
    uint8_t mask = (uint8_t)(down << 1);
    uint8_t report[] = {2, mask};
    IOReturn result = device->submit(report, sizeof(report));
    printf("NX769J HID report=2 mask=0x%x status=0x%x\n", mask, result);
    return result == kIOReturnSuccess;
}
