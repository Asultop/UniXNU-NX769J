// SPDX-License-Identifier: MIT
// Start the original 20F66 PMGR kext and report IOKit matching on a RAM boot.
#include <IOKit/IOLib.h>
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

extern "C" void nx769j_pmgr_start(void)
{
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-pmgr", &enabled, sizeof(enabled)) || enabled != 1) return;

    const char *bundle = "com.apple.driver.ApplePMGR";
    IOLog("NX769J PMGR loading %s\n", bundle);
    watch_publication("AppleARMIODevice", "pmgr1,bring-up");
    watch_publication("ApplePMGR");
    watch_publication("ApplePMGRNub");
    kern_return_t result = OSKextLoadKextWithIdentifier(bundle);
    IOLog("NX769J PMGR load=0x%x\n", result);
    if (result != KERN_SUCCESS) return;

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
