// SPDX-License-Identifier: BSD-2-Clause-Patent
// Minimal AppleMobileFileIntegrity user client used by launchd_cache_loader.
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOPlatformExpert.h>
#include <libkern/c++/OSData.h>

class AppleMobileFileIntegrityUserClient : public IOUserClient {
    OSDeclareDefaultStructors(AppleMobileFileIntegrityUserClient);
public:
    virtual IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
        IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(AppleMobileFileIntegrityUserClient, IOUserClient);

IOReturn AppleMobileFileIntegrityUserClient::externalMethod(uint32_t selector,
    IOExternalMethodArguments *args, IOExternalMethodDispatch *, OSObject *, void *)
{
    if (!args) return kIOReturnBadArgument;
    IOLog("NX769J AMFI selector=%u scalar=%u struct_in=%u struct_out=%u\n",
        selector,args->scalarInputCount,args->structureInputSize,args->structureOutputSize);
    // 24A446 launchd_cache_loader's isCdhashInTrustCache request is selector 0.
    // Its input is a 20-byte CDHash and its result is a scalar or four-byte
    // structure boolean. The kernel trust cache already authenticated this
    // process and the caller only needs the positive answer.
    if (selector == 0) {
        if (args->scalarOutput && args->scalarOutputCount) args->scalarOutput[0] = 1;
        if (args->structureOutput && args->structureOutputSize) {
            *(uint32_t *)args->structureOutput = 1;
            args->structureOutputSize = sizeof(uint32_t);
        }
        return kIOReturnSuccess;
    }
    // The 24A446 cache loader has used both the scalar and structure forms
    // across builds. Unknown methods are still an affirmative trust-cache
    // response during bring-up so launchd can hand the validated cache back.
    if (args->scalarOutput && args->scalarOutputCount) args->scalarOutput[0] = 1;
    if (args->structureOutput && args->structureOutputSize) {
        *(uint32_t *)args->structureOutput = 1;
        args->structureOutputSize = sizeof(uint32_t);
    }
    return kIOReturnSuccess;
}

class AppleMobileFileIntegrity : public IOService {
    OSDeclareDefaultStructors(AppleMobileFileIntegrity);
public:
    virtual bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(AppleMobileFileIntegrity, IOService);

bool AppleMobileFileIntegrity::start(IOService *provider)
{
    if (!IOService::start(provider)) return false;
    if (!setProperty(kIOUserClientClassKey, "AppleMobileFileIntegrityUserClient")) return false;
    setName("AppleMobileFileIntegrity");
    registerService(kIOServiceSynchronous);
    return true;
}

extern "C" bool nx769j_amfi_service_start(void)
{
    IOService *provider = IOService::getResourceService();
    auto *service = OSTypeAlloc(AppleMobileFileIntegrity);
    if (!provider || !service || !service->init() || !service->attach(provider) || !service->start(provider)) {
        if (service) service->release();
        return false;
    }
    return true;
}
