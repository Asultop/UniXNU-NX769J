// SPDX-License-Identifier: MIT
// Start the original 20F66 PMGR kext and report IOKit matching on a RAM boot.
#include <IOKit/IOCatalogue.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOKitKeys.h>
#include <libkern/c++/OSOrderedSet.h>
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOPMGR.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

extern "C" kern_return_t OSKextLoadKextWithIdentifier(const char *);

static bool pmgr_published(void *, void *, IOService *service, IONotifier *)
{
    IOService *parent = service->getProvider();
    IOLog("NX769J PMGR published class=%s name=%s parent=%s\n",
          service->getMetaClass()->getClassName(), service->getName(),
          parent ? parent->getMetaClass()->getClassName() : "none");
    return true;
}

static void watch_publication(const char *className, const char *name = nullptr)
{
    OSDictionary *match = IOService::serviceMatching(className);
    if (!match || (name && !IOService::nameMatching(name, match))) {
        OSSafeReleaseNULL(match);
        IOLog("NX769J PMGR cannot build match for %s\n", className);
        return;
    }
    // A kernel-lifetime listener receives existing services and later arrivals.
    IONotifier *watch = IOService::addMatchingNotification(gIOFirstPublishNotification,
                                                          match, pmgr_published, nullptr);
    if (!watch) IOLog("NX769J PMGR cannot watch %s\n", className);
    match->release();
}

// Ask the running catalogue, not the prelink plist. findDrivers(service, ...)
// walks the real metaclass chain; it neither probes hardware nor starts a driver.
static void check_parent_class(const char *name, const OSDictionary *personality)
{
    OSObject *object = OSMetaClass::allocClassWithName(name);
    IOService *service = OSDynamicCast(IOService, object);
    SInt32 generation = 0;
    bool initialized = service && service->init();
    OSOrderedSet *candidates = initialized ? gIOCatalogue->findDrivers(service, &generation) : nullptr;
    IOLog("NX769J PMGR parent class=%s init=%u eligible=%u generation=%d\n", name,
          initialized, candidates && candidates->containsObject(personality), (int)generation);
    OSSafeReleaseNULL(candidates);
    OSSafeReleaseNULL(object);
}

static void check_parent_contract()
{
    OSDictionary *query = OSDictionary::withCapacity(2);
    if (!query) return;
    const OSSymbol *driver = OSSymbol::withCString("AppleBringUpPMGR");
    const OSSymbol *bundle = OSSymbol::withCString("com.apple.driver.ApplePMGR");
    bool ready = driver && bundle && query->setObject(kIOClassKey, driver) &&
                 query->setObject("CFBundleIdentifier", bundle);
    OSSafeReleaseNULL(driver);
    OSSafeReleaseNULL(bundle);
    SInt32 generation = 0;
    OSOrderedSet *found = ready ? gIOCatalogue->findDrivers(query, &generation) : nullptr;
    query->release();
    unsigned count = found ? found->getCount() : 0;
    OSDictionary *personality = count == 1 ? OSDynamicCast(OSDictionary, found->getObject(0)) : nullptr;
    OSString *parent = personality ? OSDynamicCast(OSString, personality->getObject(kIOProviderClassKey)) : nullptr;
    OSString *name = personality ? OSDynamicCast(OSString, personality->getObject(kIONameMatchKey)) : nullptr;
    IOLog("NX769J PMGR catalogue count=%u parent=%s name=%s generation=%d\n", count,
          parent ? parent->getCStringNoCopy() : "-", name ? name->getCStringNoCopy() : "-", (int)generation);
    if (parent && parent->isEqualTo("AppleARMIODevice") && name && name->isEqualTo("pmgr1,bring-up")) {
        // Never attach or register either control. A class match alone does not
        // establish that the board implements Apple PMGR registers or AON state.
        check_parent_class("IOPlatformDevice", personality);
        check_parent_class("AppleARMIODevice", personality);
    }
    OSSafeReleaseNULL(found);
}

// Private 20F66 factory. The prelink step checks the cache, slide and owning module.
// D22AP 20F66 only. The archive builder generates the opaque slot list and
// defers the C++ initializer until the original base has registered with XNU.
class ApplePMGR : public IOPMGR {
    OSDeclareAbstractStructors(ApplePMGR)
protected:
    unsigned char originalStorage[0x36938 - sizeof(IOPMGR)];
public:
#define NX_OPAQUE(n) virtual void opaque##n() = 0;
#define NX_AON() virtual uint32_t readAon() = 0; virtual void writeAon(uint64_t) = 0;
#include "Nx769jPmgrSlots.inc"
#undef NX_AON
#undef NX_OPAQUE
};
static_assert(sizeof(ApplePMGR) == 0x36938, "20F66 ApplePMGR size");

extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" void nx769j_pmgr_init_class() __asm__("__GLOBAL__sub_I_Nx769jPlatformPower.cpp");
extern "C" IOService *nx769j_original_pmgr_nub_create(IORegistryEntry *, ApplePMGR *);
extern "C" uint32_t nx769j_original_pmgr_nub_read(IOService *);
extern "C" void nx769j_original_pmgr_nub_write(IOService *, uint64_t);

// No Apple register map on this board. Only implement a boot-scoped state
// word. Refuse all other PMGR operations, including hardware power changes.
class Nx769jPlatformPower : public ApplePMGR {
    OSDeclareDefaultStructors(Nx769jPlatformPower)
    uint32_t stateWord;
    static void unsupported(unsigned slot) { panic("NX769J PMGR unsupported slot %u", slot); }
public:
    void enableCPUCore(unsigned, uint64_t) override { unsupported(168); }
    void enableCPUCore(unsigned) override { unsupported(169); }
    void disableCPUCore(unsigned) override { unsupported(170); }
    void enableCPUCluster(unsigned) override { unsupported(171); }
    void disableCPUCluster(unsigned) override { unsupported(172); }
    void initCPUIdle(ml_processor_info_t *) override { unsupported(173); }
    void enterCPUIdle(UInt64 *) override { unsupported(174); }
    void exitCPUIdle(UInt64 *) override { unsupported(175); }
    void updateCPUIdle(UInt64 *) override { unsupported(176); }
#define NX_OPAQUE(n) void opaque##n() override { unsupported(n); }
#define NX_AON() \
    uint32_t readAon() override { return __atomic_load_n(&stateWord, __ATOMIC_ACQUIRE); } \
    void writeAon(uint64_t v) override { __atomic_store_n(&stateWord, (uint32_t)v, __ATOMIC_RELEASE); }
#include "Nx769jPmgrSlots.inc"
#undef NX_AON
#undef NX_OPAQUE
};
OSDefineMetaClassWithInit(Nx769jPlatformPower, ApplePMGR, )
OSMetaClassConstructorInit(Nx769jPlatformPower, ApplePMGR, )
OSDefineBasicStructors(Nx769jPlatformPower, ApplePMGR)
// The original class is larger than kalloc_type's size limit.
void *Nx769jPlatformPower::operator new(size_t size) { return OSObject::operator new(size); }
void Nx769jPlatformPower::operator delete(void *p, size_t size) { OSObject::operator delete(p, size); }

static const OSMetaClass *pmgr_class(const char *name, unsigned size)
{
    const OSSymbol *key = OSSymbol::withCString(name);
    const OSMetaClass *meta = key ? OSMetaClass::getMetaClassWithName(key) : nullptr;
    OSSafeReleaseNULL(key);
    const OSSymbol *owner = meta ? meta->getKmodName() : nullptr;
    return owner && owner->isEqualTo("com.apple.driver.ApplePMGR") &&
           meta->getClassSize() == size ? meta : nullptr;
}

// Exercise the stock factory with an empty description as in Sheng's lifecycle test.
// These objects stay private. Published services require a working board backend.
static void check_original_nub()
{
    const OSMetaClass *driver = pmgr_class("AppleBringUpPMGR", 0x36938);
    const OSMetaClass *family = pmgr_class("ApplePMGR", 0x36938);
    const OSMetaClass *nubClass = pmgr_class("ApplePMGRNub", 0x740);
    if (!driver || !family || !nubClass) {
        IOLog("NX769J PMGR factory class ABI mismatch\n");
        return;
    }
    unsigned drivers = driver->getInstanceCount(), nubs = nubClass->getInstanceCount();
    OSObject *instance = driver->alloc();
    IOService *provider = OSDynamicCast(IOService, instance);
    IORegistryEntry *description = new IORegistryEntry;
    IOService *nub = nullptr;
    if (provider && provider->metaCast(family) && provider->init() && description && description->init()) {
        description->setName("nx769j-platform-power");
        nub = nx769j_original_pmgr_nub_create(description, reinterpret_cast<ApplePMGR *>(provider));
    }
    bool typed = nub && nub->getMetaClass() == nubClass;
    IOService *bound = nullptr;
    if (typed) memcpy(&bound, reinterpret_cast<const char *>(nub) + 0x88, sizeof(bound));
    IOLog("NX769J PMGR factory typed=%u bound=%u attached=%u registered=%u\n", typed,
          typed && bound == provider, nub && nub->getProvider() != nullptr,
          nub && (nub->getState() & kIOServiceRegisteredState));
    OSSafeReleaseNULL(nub);
    OSSafeReleaseNULL(description);
    OSSafeReleaseNULL(instance);
    IOLog("NX769J PMGR factory released provider=%u nub=%u\n",
          driver->getInstanceCount() == drivers, nubClass->getInstanceCount() == nubs);
}

static void publish_ram_nub()
{
    const OSMetaClass *family = pmgr_class("ApplePMGR", 0x36938);
    const OSMetaClass *nubClass = pmgr_class("ApplePMGRNub", 0x740);
    IOService *platform = IOService::getPlatform();
    if (!platform || !family || family != &ApplePMGR::gMetaClass || !nubClass ||
        nubClass->getInstanceCount()) {
        IOLog("NX769J PMGR RAM missing platform, ABI mismatch or existing nub\n");
        return;
    }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        IOLog("NX769J PMGR RAM cannot begin class registration\n");
        return;
    }
    nx769j_pmgr_init_class();
    if (OSMetaClass::postModLoad(handle) != KERN_SUCCESS) {
        IOLog("NX769J PMGR RAM class registration failed\n");
        return;
    }
    Nx769jPlatformPower *provider = new Nx769jPlatformPower;
    IORegistryEntry *description = new IORegistryEntry;
    IOService *nub = nullptr;
    OSDictionary *match = IOService::serviceMatching("ApplePMGRNub");
    const char *stage = "init";
    do {
        if (!match || !provider || !provider->metaCast(family) || !provider->init() ||
            !description || !description->init()) break;
        description->setName("nx769j-ram-power");
        provider->writeAon(0);
        stage = "factory";
        nub = nx769j_original_pmgr_nub_create(description, provider);
        if (!nub || nub->getMetaClass() != nubClass) break;
        ApplePMGR *bound = nullptr;
        memcpy(&bound, reinterpret_cast<const char *>(nub) + 0x88, sizeof(bound));
        if (bound != provider || nub->getProvider() || provider->getProvider()) break;
        stage = "roundtrip";
        if (nx769j_original_pmgr_nub_read(nub) != 0) break;
        nx769j_original_pmgr_nub_write(nub, 0xa55a5aa5u);
        uint32_t echoed = nx769j_original_pmgr_nub_read(nub);
        nx769j_original_pmgr_nub_write(nub, 0);
        if (echoed != 0xa55a5aa5u || nx769j_original_pmgr_nub_read(nub) != 0) break;
        IOLog("NX769J PMGR RAM roundtrip=1 initial=0 persistent=0\n");
        stage = "attach provider";
        if (!provider->attach(platform)) break;
        stage = "start provider";
        if (!provider->start(platform)) {
            provider->detach(platform);
            break;
        }
        stage = "attach/start nub";
        bool attached = nub->attach(provider);
        if (!attached || !nub->start(provider)) {
            if (attached) nub->detach(provider);
            provider->stop(platform);
            provider->detach(platform);
            break;
        }
        provider->registerService(kIOServiceSynchronous);
        nub->registerService(kIOServiceSynchronous);
        IOService *found = IOService::waitForMatchingService(match, 1000000);
        bool valid = found == nub && nub->getProvider() == provider && provider->getProvider() == platform &&
                     (nub->getState() & provider->getState() & kIOServiceRegisteredState);
        OSSafeReleaseNULL(found);
        OSSafeReleaseNULL(match);
        OSSafeReleaseNULL(description);
        // Both objects now have external users. Keep their initial references
        // for this boot: the private nub holds a raw pointer to its provider.
        IOLog("NX769J PMGR RAM discovered=%u\n", valid);
        if (!valid) panic("NX769J PMGR RAM service discovery failed");
        return;
    } while (false);
    IOLog("NX769J PMGR RAM failed at %s\n", stage);
    OSSafeReleaseNULL(match);
    OSSafeReleaseNULL(nub);
    OSSafeReleaseNULL(description);
    OSSafeReleaseNULL(provider);
}

extern "C" void nx769j_pmgr_start(void)
{
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-pmgr", &enabled, sizeof(enabled)) || (enabled < 1 || enabled > 4)) return;
    unsigned persist = 1;
    if (enabled == 4 && (!PE_parse_boot_argn("data-persist", &persist, sizeof(persist)) || persist)) {
        IOLog("NX769J PMGR RAM requires explicit data-persist=0\n");
        return;
    }

    const char *bundle = "com.apple.driver.ApplePMGR";
    IOLog("NX769J PMGR loading %s\n", bundle);
    watch_publication("AppleARMIODevice", "pmgr1,bring-up");
    watch_publication("ApplePMGR");
    watch_publication("ApplePMGRNub");
    kern_return_t result = OSKextLoadKextWithIdentifier(bundle);
    IOLog("NX769J PMGR load=0x%x\n", result);
    if (result != KERN_SUCCESS) return;

    if (enabled >= 2) check_parent_contract();
    if (enabled == 3) check_original_nub();
    if (enabled == 4) publish_ram_nub();

    const char *classes[] = {"AppleARMIODevice", "AppleBringUpPMGR", "ApplePMGRNub"};
    for (const char *name : classes) {
        const OSSymbol *key = OSSymbol::withCString(name);
        const OSMetaClass *meta = key ? OSMetaClass::getMetaClassWithName(key) : nullptr;
        const OSSymbol *owner = meta ? meta->getKmodName() : nullptr;
        IOLog("NX769J PMGR class=%s owner=%s size=0x%x instances=%u\n", name,
              owner ? owner->getCStringNoCopy() : "absent", meta ? meta->getClassSize() : 0,
              meta ? meta->getInstanceCount() : 0);
        OSSafeReleaseNULL(key);
    }
}
