// SPDX-License-Identifier: BSD-2-Clause-Patent
// iOS network discovery follows the caihong IOService hierarchy. BSD already
// owns the name. Network configuration opens the stack to finish naming.
#pragma once
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSData.h>
#include <kern/task.h>

namespace {
uint64_t en0Entry;
bool mayNameInterface(task_t task) {
    OSObject *entitlement = IOUserClient::copyClientEntitlement(
        task, "com.apple.networking.ionetworkstack.user-client");
    const bool allowed = entitlement == kOSBooleanTrue;
    OSSafeReleaseNULL(entitlement);
    return allowed;
}
} // namespace

class IO80211Controller : public IOService { OSDeclareDefaultStructors(IO80211Controller); };
// The retained 24A446 IONetworkingFamily already owns IONetworkInterface
// and the network stack. Keep board services in their own metaclass space.
class IO80211Interface : public IOService { OSDeclareDefaultStructors(IO80211Interface); };
class Nx769jNetworkStackUserClient : public IOUserClient {
    OSDeclareDefaultStructors(Nx769jNetworkStackUserClient);
public:
    // IONetworkingFamily IONetworkStack.h commands 0, 1 and 2. The sole
    // interface is already named. Confirm only that same target and unit.
    IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE {
        if (!mayNameInterface(current_task())) return kIOReturnNotPrivileged;
        const uint64_t id = __atomic_load_n(&en0Entry, __ATOMIC_ACQUIRE);
        if (!id) return kIOReturnNotReady;
        auto *dict = OSDynamicCast(OSDictionary, properties);
        if (!dict) return kIOReturnBadArgument;
        auto *command = OSDynamicCast(OSNumber, dict->getObject("IONetworkStackUserCommand"));
        const auto op = command ? command->unsigned64BitValue() : 1;
        if (op == 2) return kIOReturnSuccess;
        if (op > 2) return kIOReturnUnsupported;
        auto *unit = OSDynamicCast(OSNumber, dict->getObject("IOInterfaceUnit"));
        if (!unit || unit->unsigned64BitValue()) return kIOReturnBadArgument;
        auto *data = OSDynamicCast(OSData, dict->getObject(gIORegistryEntryIDKey));
        if (data && data->getLength() == sizeof(id))
            return !memcmp(data->getBytesNoCopy(), &id, sizeof(id)) ? kIOReturnSuccess : kIOReturnNoDevice;
        auto *path = OSDynamicCast(OSString, dict->getObject(gIOPathMatchKey));
        if (!path) return kIOReturnBadArgument;
        auto *entry = IORegistryEntry::fromPath(path->getCStringNoCopy());
        const bool match = entry && entry->getRegistryEntryID() == id;
        OSSafeReleaseNULL(entry);
        return match ? kIOReturnSuccess : kIOReturnNoDevice;
    }
    IOReturn clientClose() APPLE_KEXT_OVERRIDE {
        terminate();
        return kIOReturnSuccess;
    }
};
class Nx769jNetworkStack : public IOService {
    OSDeclareDefaultStructors(Nx769jNetworkStack);
public:
    IOReturn newUserClient(task_t task, void *security, UInt32 type, OSDictionary *,
                           IOUserClient **handler) APPLE_KEXT_OVERRIDE {
        if (!mayNameInterface(task)) return kIOReturnNotPrivileged;
        auto *client = OSTypeAlloc(Nx769jNetworkStackUserClient);
        if (!client) return kIOReturnNoMemory;
        if (!client->initWithTask(task, security, type) || !client->attach(this)) {
            client->release();
            return kIOReturnError;
        }
        if (!client->start(this)) {
            client->detach(this);
            client->release();
            return kIOReturnError;
        }
        *handler = client;
        return kIOReturnSuccess;
    }
};
OSDefineMetaClassAndStructors(IO80211Controller, IOService);
OSDefineMetaClassAndStructors(IO80211Interface, IOService);
OSDefineMetaClassAndStructors(Nx769jNetworkStackUserClient, IOUserClient);
OSDefineMetaClassAndStructors(Nx769jNetworkStack, IOService);

namespace nx_wifi::net {
namespace {
struct Registry {
    IOService *stack, *controller, *wlan;
    bool stackPublished, controllerPublished, wlanPublished;

    static bool publish(IOService *service, IOService *provider, const char *name, bool &published) {
        service->setName(name);
        if (!service->attach(provider)) return false;
        if (!service->start(provider)) {
            service->detach(provider);
            return false;
        }
        service->registerService();
        published = true;
        return true;
    }

    bool start(const uint8_t *mac) {
        auto *platform = IOService::getPlatform();
        stack = OSTypeAlloc(Nx769jNetworkStack);
        controller = OSTypeAlloc(IO80211Controller);
        wlan = OSTypeAlloc(IO80211Interface);
        const bool ready = platform && stack && controller && wlan &&
            stack->init() && controller->init() && wlan->init() &&
            controller->setProperty("IOMACAddress", const_cast<uint8_t *>(mac), 6) &&
            controller->setProperty("IOBuiltin", true) &&
            wlan->setProperty("IOInterfaceName", "en0") &&
            wlan->setProperty("BSD Name", "en0") &&
            wlan->setProperty("IOInterfaceNamePrefix", "en") &&
            wlan->setProperty("IOInterfaceType", static_cast<unsigned long long>(IFT_ETHER), 32) &&
            wlan->setProperty("IOInterfaceUnit", 0ULL, 32) &&
            wlan->setProperty("IOBuiltin", true) &&
            wlan->setProperty("IOPrimaryInterface", true) &&
            wlan->setProperty("IO80211InterfaceRole", "Infrastructure") &&
            publish(controller, platform, "NX769JWLANController", controllerPublished) &&
            publish(wlan, controller, "NX769JWLAN", wlanPublished);
        if (!ready) return false;
        __atomic_store_n(&en0Entry, wlan->getRegistryEntryID(), __ATOMIC_RELEASE);
        return publish(stack, platform, "Nx769jNetworkStack", stackPublished);
    }

    static void remove(IOService *&service, bool published) {
        if (!service) return;
        if (published) service->terminate();
        OSSafeReleaseNULL(service);
    }

    void stop() {
        __atomic_store_n(&en0Entry, 0, __ATOMIC_RELEASE);
        remove(wlan, wlanPublished);
        remove(controller, controllerPublished);
        remove(stack, stackPublished);
    }
};
} // namespace
} // namespace nx_wifi::net
