// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board side of drivers/AppleKeyStoreState for NX769J.
// D94AP: the late registration follows houji 7f433e5 and UniXNU-sheng.
// Only a supervised boot with volatile Data can publish this test service.
//
// The board has no SEP, and the iOS 16.5 kernelcache carries no AppleSEPKeyStore, so keybagd finds no AppleKeyStore,
// cannot load the system bag and reboots into recovery. With sheng-aks=1 this publishes the AppleKeyStoreState stand-in
// on IOResources before launchd starts. It answers the state queries of a device with no passcode and nothing locked;
// it holds no key and protects nothing.
//
// The hooks follow UniXNU-sheng package/KeyStoreProbe.cpp (08cde20e), without its diagnostic page rows.
#include <IOKit/IOService.h>
#include <IOKit/IODeviceTreeSupport.h>
#ifdef NX769J_D94AP_RAM_EVENTS
#include <mach/kmod.h>
extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" void nx769j_events_init(void) __asm__("__GLOBAL__sub_I_NativeKeyStoreEvents.cpp");
#endif
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSSymbol.h>
#include <pexpert/pexpert.h>
#include <string.h>

extern "C" IOService *native_keyevents_allocate(void);

extern "C" {
volatile uint32_t native_keyevents_refused_opens, native_aks_opens, native_aks_calls;
volatile int nx769j_keystore_status = -1;

void native_keyevents_open_refused(void) { native_keyevents_refused_opens = native_keyevents_refused_opens + 1; }

#if defined(NX769J_AKS_CATALOG_HOOKS)
// The static arm64e kernel must resolve even weak imports. A negative
// policy response defers both decisions to AppleKeyStoreState. Leave
// detailed call telemetry disabled and retain no scalar input.
__attribute__((weak)) int native_aks_per_user_not_found(void) { return -1; }
__attribute__((weak)) int native_aks_soft_screen_lock(void) { return -1; }
__attribute__((weak)) void native_aks_call_detail(uint32_t, uint32_t, uint64_t, int32_t) {}
#endif

#ifdef NX769J_D94AP_RAM_EVENTS
static bool flag(const char *key, unsigned expected) {
    unsigned value = ~expected;
    return PE_parse_boot_argn(key, &value, sizeof(value)) && value == expected;
}
#endif

bool native_aks_state_enabled(void) {
    static int cached = -1;
    if (cached < 0) {
#ifdef NX769J_D94AP_RAM_EVENTS
        unsigned unused;
        cached = flag("offline-key-events", 1) && flag("sheng-aks", 1) && flag("nx769j-cdc-wd", 1) &&
            flag("nx769j-ufs-ro", 1) && flag("data-persist", 0) && flag("sheng-data-persist", 0) &&
            !PE_parse_boot_argn("offline-keystore", &unused, sizeof(unused)) &&
            !PE_parse_boot_argn("sheng-aks-sls", &unused, sizeof(unused));
#else
        unsigned value = 0;
        cached = PE_parse_boot_argn("sheng-aks", &value, sizeof(value)) && value == 1;
#endif
    }
    return cached == 1;
}

uint32_t native_aks_lock_state(void) {
#ifdef NX769J_D94AP_RAM_EVENTS
    // The new RAM fixture has no keybag or passcode. No runtime override.
    return 0;
#else
    // 20F66 allows a diagnostic state override.
    static int cached = -1;
    if (cached < 0) {
        unsigned value = 0;
        if (!PE_parse_boot_argn("sheng-aks-sls", &value, sizeof(value)) || value > 7) value = 0;
        cached = (int)value;
    }
    return (uint32_t)cached;
#endif
}

// Software wrapping identity. Prefer /chosen/unique-chip-id, then a fixed
// RAM-fixture value. This is not SEP-backed storage and protects nothing.
size_t native_aks_device_id(uint8_t *out, size_t capacity) {
    if (!out || !capacity) return 0;
    IORegistryEntry *chosen = IORegistryEntry::fromPath("/chosen", gIODTPlane);
    OSData *id = chosen ? OSDynamicCast(OSData, chosen->getProperty("unique-chip-id")) : nullptr;
    size_t n = 0;
    if (id && id->getLength() >= 8 && id->getLength() <= capacity) {
        const uint8_t *bytes = static_cast<const uint8_t *>(id->getBytesNoCopy());
        bool nonzero = false;
        for (unsigned i = 0; i < id->getLength(); ++i) {
            out[i] = bytes[i];
            nonzero |= bytes[i] != 0;
        }
        if (nonzero) n = id->getLength();
    }
    if (chosen) chosen->release();
    if (n) return n;
    static const uint8_t fixture[8] = {'N', 'X', '7', '6', '9', 'J', 'A', 'K'};
    if (capacity < sizeof fixture) return 0;
    memcpy(out, fixture, sizeof fixture);
    return sizeof fixture;
}

void native_aks_opened(void) {
    native_aks_opens = native_aks_opens + 1;
    if (native_aks_opens == 1) IOLog("NX769J AKS: first open\n");
}

// Selectors the stand-in refuses, so the panel shows what keybagd and the other daemons miss.
void native_aks_call(uint32_t selector, int32_t result) {
    native_aks_calls = native_aks_calls + 1;
    // Once per selector: libaks retries wrap-key (10) every few seconds and would bury the panel.
    static uint64_t reported[2];
    if (result && selector < 128 && !(reported[selector / 64] & (1ULL << (selector % 64)))) {
        reported[selector / 64] |= 1ULL << (selector % 64);
        IOLog("NX769J AKS: selector %u -> 0x%x (reported once)\n", selector, (uint32_t)result);
    }
}

static int publishStatus(int status) {
    nx769j_keystore_status = status;
    return status;
}

// Called from bsd_init before load_init_program. Returns the IOReturn of the attempt.
int nx769j_keystore_publish(void) {
    if (!native_aks_state_enabled()) return publishStatus(kIOReturnNotPermitted);
#ifdef NX769J_D94AP_RAM_EVENTS
    // The late archive has no automatic constructor. Do not replace an
    // existing service or register a second copy of either metaclass.
    if (nx769j_keystore_status != -1) return nx769j_keystore_status;
    const char *classes[] = {"AppleKeyStore", "AppleKeyStoreUserClient"};
    for (const char *cls : classes) {
        const OSSymbol *symbol = OSSymbol::withCString(cls);
        const bool absent = symbol && !OSMetaClass::getMetaClassWithName(symbol);
        OSSafeReleaseNULL(symbol);
        if (!absent) return publishStatus(kIOReturnUnsupported);
    }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) return publishStatus(kIOReturnNoResources);
    nx769j_events_init();
    const auto rc = OSMetaClass::postModLoad(handle);
    if (rc) return publishStatus(rc);
#endif
    const OSSymbol *name = OSSymbol::withCString("AppleKeyStore");
    const OSMetaClass *existing = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    OSSafeReleaseNULL(name);
    // The stand-in registers its own AppleKeyStore class. Any other one would be a real keystore: leave it alone.
    if (!existing || strcmp(existing->getClassName(), "AppleKeyStore") || existing->getKmodName() == nullptr ||
        strcmp(existing->getKmodName()->getCStringNoCopy(), "__kernel__")) {
        return publishStatus(kIOReturnUnsupported);
    }
    IOService *provider = IOService::getResourceService();
    IOService *service = provider ? native_keyevents_allocate() : nullptr;
    bool initialized = service && service->init();
    bool attached = initialized && service->attach(provider);
    bool started = attached && service->start(provider);
    if (!started) {
        if (attached) service->detach(provider);
        OSSafeReleaseNULL(service);
        return publishStatus(kIOReturnError);
    }
    service->release();
    IOLog("NX769J AKS: AppleKeyStore stand-in published (no passcode, unlocked, no keys)\n");
    return publishStatus(kIOReturnSuccess);
}
}
