// SPDX-License-Identifier: BSD-2-Clause-Patent
// 24A446 public IOReport channels. Only the counters owned by this board
// are available. Each connection gets its own read-only user mapping.
#include <IOKit/IOLib.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOKernelReporters.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <mach/mach_time.h>
#include <sys/proc.h>
#include "Nx769jReport.h"

static_assert(sizeof(IOReportInterest) == sizeof(nx_report::Interest));
static_assert(sizeof(IOReportElement) == sizeof(nx_report::Record));
static_assert(offsetof(IOReportInterestList, interests) == 8);
static_assert(offsetof(IOReportElement, timestamp) == offsetof(nx_report::Record, timestamp));
static_assert(offsetof(IOReportElement, values) == offsetof(nx_report::Record, value));

namespace {
IOSimpleReporter *published;
uint64_t providerID;
static unsigned logged;
void reportOp(unsigned op, unsigned count, IOReturn status) {
    if (__atomic_fetch_add(&logged, 1u, __ATOMIC_RELAXED) >= 48) return;
    char name[32]{};
    proc_selfname(name, sizeof(name));
    IOLog("NX769J IOREPORT proc=%s op=%u count=%u rc=0x%x\n", name, op, count, unsigned(status));
}
}

class IOReportHub : public IOService {
    OSDeclareDefaultStructors(IOReportHub);
public:
    bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(IOReportHub, IOService);

class Nx769jReportClient : public IOUserClient {
    OSDeclareDefaultStructors(Nx769jReportClient);
    IOLock *guard;
    bool opened, closed;
    IOBufferMemoryDescriptor *buffer;
    nx_report::Selection channels;
    IOReturn invoke(uint32_t, IOExternalMethodArguments *);
public:
    bool start(IOService *) APPLE_KEXT_OVERRIDE;
    IOReturn externalMethod(uint32_t, IOExternalMethodArguments *, IOExternalMethodDispatch *,
                            OSObject *, void *) APPLE_KEXT_OVERRIDE;
    IOReturn clientMemoryForType(UInt32, IOOptionBits *, IOMemoryDescriptor **) APPLE_KEXT_OVERRIDE;
    IOReturn clientClose() APPLE_KEXT_OVERRIDE;
    void free() APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(Nx769jReportClient, IOUserClient);

bool IOReportHub::start(IOService *provider)
{
    if (!IOService::start(provider) || !setProperty(kIOUserClientClassKey, "Nx769jReportClient"))
        return false;
    auto *counters = IOSimpleReporter::with(this, kIOReportCategoryField, kIOReportUnitEvents);
    if (!counters) return false;
    const char *names[] = {"PMIC observations", "Rejected PMIC observations", "USB transitions"};
    for (unsigned i = 0; i < nx_report::count; ++i) {
        if (counters->addChannel(nx_report::channels[i], names[i]) != kIOReturnSuccess ||
            counters->setValue(nx_report::channels[i], 0) != kIOReturnSuccess) {
            counters->release();
            return false;
        }
    }
    if (IOReportLegend::addReporterLegend(this, counters, "NX769J", "Power") != kIOReturnSuccess ||
        !getProperty("IOReportLegend") || !getRegistryEntryID()) {
        counters->release();
        return false;
    }
    setName("IOReportHub");
    providerID = getRegistryEntryID();
    __atomic_store_n(&published, counters, __ATOMIC_RELEASE);
    registerService();
    return true;
}

bool Nx769jReportClient::start(IOService *provider)
{
    if (!OSDynamicCast(IOReportHub, provider) || !IOUserClient::start(provider)) return false;
    guard = IOLockAlloc();
    return guard != nullptr;
}

IOReturn Nx769jReportClient::invoke(uint32_t op, IOExternalMethodArguments *args)
{
    if (closed || !args || args->structureInputDescriptor || args->structureOutputDescriptor ||
        args->structureOutputSize || args->asyncWakePort) return kIOReturnBadArgument;
    if (op == 0 || op == 1) {
        if (args->scalarInputCount || args->scalarOutputCount || args->structureInputSize)
            return kIOReturnBadArgument;
        if (op == 0 && opened) return kIOReturnExclusiveAccess;
        if (op == 1 && !opened) return kIOReturnNotOpen;
        opened = op == 0;
        closed = !opened;
        return kIOReturnSuccess;
    }
    if (!opened) return kIOReturnNotOpen;
    auto *counters = __atomic_load_n(&published, __ATOMIC_ACQUIRE);
    if (!counters) return kIOReturnNotReady;
    if (op == 2) {
        nx_report::Selection selection{};
        if (buffer || args->scalarInputCount || args->scalarOutputCount != 1 ||
            !args->scalarOutput || !selection.configure(args->structureInput, args->structureInputSize,
                                                        providerID))
            return kIOReturnBadArgument;
        auto *memory = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
            uint32_t(kIODirectionOut) | uint32_t(kIOMemoryKernelUserShared), page_size, page_size);
        if (!memory || !memory->getBytesNoCopy()) {
            OSSafeReleaseNULL(memory);
            return kIOReturnNoMemory;
        }
        bzero(memory->getBytesNoCopy(), page_size);
        buffer = memory;
        channels = selection;
        args->scalarOutput[0] = nx_report::mapping;
        return kIOReturnSuccess;
    }
    if (op != 3 && op != 5) return kIOReturnUnsupported;
    if (!buffer || args->scalarInputCount != (op == 3 ? 1u : 2u) ||
        !args->scalarInput || args->scalarInput[0] != nx_report::mapping ||
        args->scalarOutputCount || args->structureInputSize) return kIOReturnBadArgument;
    bool ok = channels.update(buffer->getBytesNoCopy(), buffer->getLength(),
        mach_absolute_time(), op == 5, op == 5 ? args->scalarInput[1] : 0,
        [counters](uint64_t id, uint64_t &out) {
            int64_t value = counters->getValue(id);
            if (value < 0) return false;
            out = uint64_t(value);
            return true;
        });
    return ok ? kIOReturnSuccess : kIOReturnNotReady;
}

IOReturn Nx769jReportClient::externalMethod(uint32_t op, IOExternalMethodArguments *args,
    IOExternalMethodDispatch *, OSObject *, void *)
{
    if (!guard) return kIOReturnNotReady;
    IOLockLock(guard);
    IOReturn result = invoke(op, args);
    unsigned count = channels.size;
    IOLockUnlock(guard);
    reportOp(op, count, result);
    return result;
}

IOReturn Nx769jReportClient::clientMemoryForType(UInt32 type, IOOptionBits *options,
                                                 IOMemoryDescriptor **memory)
{
    if (!guard || !options || !memory || type != nx_report::mapping)
        return kIOReturnBadArgument;
    *memory = nullptr;
    IOLockLock(guard);
    if (opened && !closed && buffer) {
        *options = kIOMapReadOnly;
        buffer->retain();
        *memory = buffer;
    }
    IOLockUnlock(guard);
    return *memory ? kIOReturnSuccess : kIOReturnNotReady;
}

IOReturn Nx769jReportClient::clientClose()
{
    if (guard) {
        IOLockLock(guard);
        closed = true;
        IOLockUnlock(guard);
    }
    if (!isInactive()) terminate();
    return kIOReturnSuccess;
}

void Nx769jReportClient::free()
{
    OSSafeReleaseNULL(buffer);
    if (guard) IOLockFree(guard);
    IOUserClient::free();
}

extern "C" bool nx769j_report_start(void);
extern "C" bool nx769j_report_start(void)
{
    auto *parent = IOService::getResourceService();
    auto *hub = OSTypeAlloc(IOReportHub);
    if (!parent || !hub || !hub->init() || !hub->attach(parent)) {
        OSSafeReleaseNULL(hub);
        return false;
    }
    if (!hub->start(parent)) {
        hub->detach(parent);
        hub->release();
        return false;
    }
    IOLog("NX769J IOREPORT registered id=%llu channels=%u\n", providerID, nx_report::count);
    return true;
}

extern "C" void nx769j_report_event(bool valid, bool changed);
extern "C" void nx769j_report_event(bool valid, bool changed)
{
    auto *counters = __atomic_load_n(&published, __ATOMIC_ACQUIRE);
    if (!counters) return;
    counters->incrementValue(nx_report::channels[0], 1);
    if (!valid) counters->incrementValue(nx_report::channels[1], 1);
    if (changed) counters->incrementValue(nx_report::channels[2], 1);
}
