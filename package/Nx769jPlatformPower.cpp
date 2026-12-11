// SPDX-License-Identifier: MIT
// Start the original 20F66 PMGR kext and report IOKit matching on a RAM boot.
#include <IOKit/IOCatalogue.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOKitKeys.h>
#include <libkern/c++/OSOrderedSet.h>
#include <IOKit/IOService.h>
#include <libkern/c++/OSSymbol.h>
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
class ApplePMGR;
extern "C" IOService *nx769j_original_pmgr_nub_create(IORegistryEntry *, ApplePMGR *);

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

extern "C" void nx769j_pmgr_start(void)
{
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-pmgr", &enabled, sizeof(enabled)) || (enabled < 1 || enabled > 3)) return;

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
