// SPDX-License-Identifier: BSD-2-Clause-Patent
// Mounted-device checks for the two signed 24A446 windows. See sheng's
// SourceRootBinding.cpp and the shared owner-root and SystemOS hooks.
#pragma once
#include <sys/param.h>
#include <libkern/c++/OSNumber.h>

extern "C" int native_verified_block_root_authorized(dev_t device);
extern "C" int native_verified_block_volume_device(const char *uuid, dev_t *device, char *path, size_t size);
extern "C" int native_verified_block_manifest_sha384(dev_t device, const char *uuid, uint8_t digest[48]);

// Both queries must return the same unique IOMedia. Keep the iterator alive
// while using its result. Reject registry changes during parent traversal.
static OSIterator *nxMediaQuery(const char *uuid, dev_t device)
{
    OSDictionary *match = IOService::serviceMatching("IOMedia");
    OSDictionary *props = OSDictionary::withCapacity(2);
    OSString *volume = uuid ? OSString::withCString(uuid) : nullptr;
    OSNumber *unit = uuid ? nullptr : OSNumber::withNumber(unsigned(major(uint32_t(device))), 32);
    OSNumber *part = uuid ? nullptr : OSNumber::withNumber(unsigned(minor(uint32_t(device))), 32);
    bool ok = match && props && (uuid ? (volume && props->setObject("UUID", volume)) :
        (device != NODEV && unit && part && props->setObject(kIOBSDMajorKey, unit) &&
         props->setObject(kIOBSDMinorKey, part))) && match->setObject("IOPropertyMatch", props);
    OSIterator *iter = ok ? IOService::getMatchingServices(match) : nullptr;
    OSSafeReleaseNULL(volume);
    OSSafeReleaseNULL(unit);
    OSSafeReleaseNULL(part);
    OSSafeReleaseNULL(props);
    OSSafeReleaseNULL(match);
    return iter;
}

static IOService *nxUniqueMedia(OSIterator *iter)
{
    if (!iter) return nullptr;
    IOService *media = OSDynamicCast(IOService, iter->getNextObject());
    return media && !iter->getNextObject() && iter->isValid() ? media : nullptr;
}

static bool nxBoundMedia(unsigned index, dev_t expected, dev_t *found, char *path, size_t size, uint8_t *digest)
{
    auto *block = nxPublished[index];
    if (!block) return false;
    const char *uuid = nxRootUuidString[index];
    OSIterator *byUuid = nxMediaQuery(uuid, NODEV);
    IOService *media = nxUniqueMedia(byUuid);
    OSString *name = media ? OSDynamicCast(OSString, media->getProperty(kIOBSDNameKey)) : nullptr;
    OSString *identity = media ? OSDynamicCast(OSString, media->getProperty("UUID")) : nullptr;
    OSNumber *unit = media ? OSDynamicCast(OSNumber, media->getProperty(kIOBSDMajorKey)) : nullptr;
    OSNumber *part = media ? OSDynamicCast(OSNumber, media->getProperty(kIOBSDMinorKey)) : nullptr;
    bool valid = name && identity && unit && part && identity->getLength() == 36 &&
        !strcmp(identity->getCStringNoCopy(), uuid) && unit->unsigned64BitValue() <= 255 &&
        part->unsigned64BitValue() <= 0xffffff;
    dev_t candidate = valid ? dev_t(makedev(unit->unsigned32BitValue(), part->unsigned32BitValue())) : NODEV;
    valid = valid && candidate != NODEV && (expected == NODEV || expected == candidate);
    OSIterator *byDevice = valid ? nxMediaQuery(nullptr, candidate) : nullptr;
    valid = valid && nxUniqueMedia(byDevice) == media;
    IORegistryIterator *parents = valid ? IORegistryIterator::iterateOver(media, gIOServicePlane,
        kIORegistryIterateRecursively | kIORegistryIterateParents) : nullptr;
    valid = parents && ufsMediaHasAncestor(*parents, block) && byUuid->isValid() && byDevice->isValid() &&
            block->authenticates(index, digest);
    if (valid && path) {
        const char *bsd = name->getCStringNoCopy();
        valid = bsd && name->getLength() && name->getLength() < size - 5 && !strchr(bsd, '/') &&
                !strncmp(bsd, "disk", 4);
        if (valid) snprintf(path, size, "/dev/%s", bsd);
    }
    if (valid && found) *found = candidate;
    OSSafeReleaseNULL(parents);
    OSSafeReleaseNULL(byDevice);
    OSSafeReleaseNULL(byUuid);
    return valid;
}

// The boot path checks OS before it requests the SystemOS mount. Do not let
// the second signed window qualify as OS during the initial root decision.
static dev_t nxSystemDevice = NODEV;

extern "C" int native_verified_block_root_authorized(dev_t device)
{
    unsigned index = device == nxSystemDevice ? 1 : 0;
    bool valid = device != NODEV && nxBoundMedia(index, device, nullptr, nullptr, 0, nullptr);
    printf("NX769J root binding %s dev=%x valid=%u\n", layout.window[index].name, unsigned(device), unsigned(valid));
    return valid;
}

extern "C" int native_verified_block_volume_device(const char *uuid, dev_t *device, char *path, size_t size)
{
    if (!device || !path || size < 6) return 0;
    *device = NODEV;
    path[0] = 0;
    if (!uuid) return 0;
    for (unsigned i = 0; i < 2; ++i) {
        if (strcmp(uuid, nxRootUuidString[i])) continue;
        if (!nxBoundMedia(i, NODEV, device, path, size, nullptr)) return 0;
        if (i == 1) nxSystemDevice = *device;
        printf("NX769J root device %s %s\n", layout.window[i].name, path);
        return 1;
    }
    return 0;
}

extern "C" int native_verified_block_manifest_sha384(dev_t device, const char *uuid, uint8_t digest[48])
{
    if (!digest) return 0;
    bzero(digest, 48);
    if (device == NODEV || !uuid) return 0;
    unsigned index = device == nxSystemDevice ? 1 : 0;
    bool valid = !strcmp(uuid, nxRootUuidString[index]) && nxBoundMedia(index, device, nullptr, nullptr, 0, digest);
    printf("NX769J root manifest %s valid=%u\n", layout.window[index].name, unsigned(valid));
    return valid;
}
