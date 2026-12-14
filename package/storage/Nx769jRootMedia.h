// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the 24A446 ShengUfs adapter. The public base and both transport
// classes register together after the original IOStorageFamily has loaded.
#pragma once
#include <IOKit/storage/IOBlockStorageDevice.h>
#include <IOKit/storage/IOStorageDeviceCharacteristics.h>
#include <IOKit/storage/IOStorageProtocolCharacteristics.h>
#include <IOKit/IOBSD.h>
#include <libkern/OSKextLib.h>
#include <mach/kmod.h>
#include <kern/thread.h>
#include <vm/vm_kern.h>
#include <vm/vm_kern_xnu.h>
#include <vm/vm_map.h>
#include <mach/mach_vm.h>
#include "verified_root.h"
#include "VerifiedBlockPolicy.h"
#include "RootWindowRead.h"
#include "RootPublication.h"
#include "NxRootIdentity.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" const vr_crypto vr_xnu_crypto;
extern "C" const uint8_t verified_root_key[VR_KEY_BYTES];
extern "C" void nxStorageBaseInit() __asm__("__GLOBAL__sub_I_IOBlockStorageDevice.cpp");
extern "C" void nxStorageUfsInit() __asm__("__GLOBAL__sub_I_Nx769jUfsProbe.cpp");
#ifdef NX769J_RAM_DATA
extern "C" void nxStorageRamInit() __asm__("__GLOBAL__sub_I_NativeRamBlock.cpp");
extern "C" volatile uint64_t native_ram_block_bytes;
extern "C" volatile uint32_t native_ram_block_sparse;
#endif
static const OSMetaClass *storageParent;

extern "C" const OSMetaClass *native_source_storage_parent()
{
    if (!storageParent) panic("SourceStorage: early base class registration");
    return storageParent;
}

// One polled slot shared by both volumes. The snapshot is protected through
// the final copy to IOMemoryDescriptor. Completion may re-enter the driver.
static IOLock *readLock;
static uint8_t *bounce;

#ifdef NX769J_RAM_DATA
#include "Nx769jAdspSplit.h"
#include "../battery/adsp/FirmwarePair.h"
static_assert(nx_modem::RunBytes <= kDataMax, "firmware read exceeds the transport slot");

// Enter only after both root windows are published. The firmware reader
// owns no queue or DMA buffers. The shared grant ends before unlocking.
static bool nxFirmwareTransfer(nx_modem::Request request, void *to)
{
    uint8_t cdb[10] = {};
    if (request.blocks) {
        if (!to || request.blocks > nx_modem::RunBlocks) return false;
        cdb[0] = 0x28;
        putBe32(cdb + 2, request.lba);
        cdb[8] = uint8_t(request.blocks);
    }
    uint32_t scsi = 0;
    IOLockLock(readLock);
    bool ok = false;
    if (gHost.ready && !gHost.poisoned && !nxFirmwareRequest.phase) {
        nxFirmwareRequest = request;
        const auto status = hostScsi(4, cdb, request.blocks ? 10 : 6, request.blocks != 0,
                                     request.blocks * 4096, 200000, &scsi);
        nxFirmwareRequest = {};
        ok = status == kIOReturnSuccess && !scsi;
        if (ok && request.blocks) memcpy(to, ufsSlot(0).data, request.blocks * 4096);
    }
    IOLockUnlock(readLock);
    return ok;
}

struct NxSplitHash {
    SHA384_CTX context;
    void start() { SHA384_Init(&context); }
    void update(const uint8_t *data, size_t length) { SHA384_Update(&context, data, length); }
    bool finish(uint8_t *digest) { SHA384_Final(digest, &context); return true; }
};

// PAS consumes contiguous metadata, separate from the sparse PT_LOAD image.
// Both allocations stay private in staging mode. No address is submitted.
struct NxPasMetadata {
    IOBufferMemoryDescriptor *buffer;
    bool prepared;
    nx769j_power::FirmwarePair::Metadata view;
    bool pack(const void *mdt, size_t bytes) {
        const size_t size = round_page(bytes);
        buffer = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
            IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryPhysicallyContiguous) |
            IOOptionBits(kIOMemoryMapperNone), size, 4096);
        if (!buffer || buffer->prepare() != kIOReturnSuccess) return false;
        prepared = true;
        IOByteCount contiguous = 0;
        const auto phys = buffer->getPhysicalSegment(0, &contiguous, kIOMemoryMapperNone);
        void *data = buffer->getBytesNoCopy();
        if (!data || !phys || (phys & 4095) || contiguous < size) return false;
        memset(data, 0, size);
        memcpy(data, mdt, bytes);
        cacheCivac(data, size);
        view = {static_cast<const uint8_t *>(data), phys, size};
        return !memcmp(data, mdt, bytes);
    }
    void release() {
        if (prepared) buffer->complete();
        if (buffer) buffer->release();
        buffer = nullptr;
        prepared = false;
    }
};

static void nxModemSurvey()
{
    static nx_modem::Reader reader;
    static unsigned started;
    const auto arg = [](const char *name, uint32_t expected) {
        uint32_t value = 0;
        return PE_parse_boot_argn(name, &value, sizeof(value)) && value == expected;
    };
    if (!arg("nx769j-modem-ro", 1) || !arg("nx769j-adsp-ro", 1) || !arg("nx769j-cdc-wd", 1) ||
        !arg("nx769j-cdc-early", 1) || !arg("data-persist", 0) || !arg("sheng-data-persist", 0) ||
        __atomic_exchange_n(&started, 1, __ATOMIC_ACQ_REL)) return;
    const bool ok = reader.inspect(nxFirmwareTransfer, vr_xnu_crypto.sha256);
    printf("NX769J ADSP modem ok=%u step=%u family=%u reads=%u calls=%u\n",
           unsigned(ok), reader.step, reader.matched, reader.reads, reader.calls);
    if (ok || (reader.step >= 5 && reader.planStatus))
        printf("NX769J ADSP plan status=%u loads=%u bytes=%u zero=%u config=%u\n",
               reader.planStatus, reader.segments, reader.loaded, reader.zero, reader.config);
    if (!ok || !arg("nx769j-split-ro", 1)) return;
    static nx_modem::SplitAudit audit;
    NxSplitHash sha;
    auto *scratch = static_cast<uint8_t *>(IOMallocData(nx_modem::RunBytes));
    const bool staging = arg("nx769j-adsp-stage", 1);
    vm_offset_t memory = 0;
    constexpr auto size = nx_modem::AdspStage::Capacity;
    if (staging && scratch && kmem_alloc(kernel_map, &memory, size,
        static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA | KMA_NOPAGEWAIT), VM_KERN_MEMORY_IOKIT) != KERN_SUCCESS)
        memory = 0;
    nx_modem::AdspStage stage = {reinterpret_cast<uint8_t *>(memory), size, 0, 0, 0, false};
    const auto status = audit.run(reader, scratch, nx_modem::RunBytes, sha, memory ? &stage : nullptr);
    if (scratch) IOFreeData(scratch, nx_modem::RunBytes);
    printf("NX769J ADSP split status=%u image=%u program=%u files=%u hashed=%u bytes=%u reads=%u calls=%u\n",
           unsigned(status), audit.image, audit.program, audit.files, audit.hashed, audit.bytes, reader.reads, reader.calls);
    if (!staging) return;
    NxPasMetadata dtb = {}, dsp = {};
    const bool sealed = stage.ready && mach_vm_protect(kernel_map, memory, size, TRUE, VM_PROT_READ) == KERN_SUCCESS;
    const bool config = sealed && dtb.pack(reader.dtbFile, sizeof(reader.dtbFile));
    const bool firmware = config && dsp.pack(reader.file, sizeof(reader.file));
    printf("NX769J ADSP stage alloc=%u loads=%u copied=%u zero=%u sealed=%u meta=%u,%u submitted=0\n",
           unsigned(memory != 0), stage.loads, stage.copied, stage.zeroed,
           unsigned(sealed), unsigned(config), unsigned(firmware));
    // Root publication and the last readLock release precede this handoff.
    // Never wait for a grant with a UFS command or the shared slot held.
    const nx769j_power::FirmwarePair pair{dtb.view, dsp.view, stage.memory, size, reader.matched};
    const unsigned retained = firmware ? nx769j_adsp_pair_verified(&pair) : 0;
    if (!(retained & 2)) dsp.release();
    if (!(retained & 1)) dtb.release();
    if (memory) kmem_free(kernel_map, memory, size);
}
#endif

class NativeUfsBlock : public IOBlockStorageDevice {
    OSDeclareDefaultStructors(NativeUfsBlock)
    const RootWindow *window = nullptr;
    vr_view verified = {};
    vm_offset_t envelope = 0;
    vm_size_t allocation = 0;
    bool online = false;
public:
    bool prepare(unsigned i);
    bool authenticates(unsigned i, uint8_t *digest) const;
    bool start(IOService *provider) override;
    void free() override;
    IOReturn doEjectMedia() override { return kIOReturnUnsupported; }
    IOReturn doFormatMedia(UInt64) override { return kIOReturnNotWritable; }
    UInt32 doGetFormatCapacities(UInt64 *, UInt32) const override { return 0; }
    char *getVendorString() override { return const_cast<char *>("Native"); }
    char *getProductString() override { return const_cast<char *>(window ? window->name : "UFS"); }
    char *getRevisionString() override { return const_cast<char *>("1.0"); }
    char *getAdditionalDeviceInfoString() override { return const_cast<char *>("NX769J read-only unixnu"); }
    IOReturn reportBlockSize(UInt64 *value) override { *value = 512; return kIOReturnSuccess; }
    IOReturn reportEjectability(bool *value) override { *value = false; return kIOReturnSuccess; }
    IOReturn reportMaxValidBlock(UInt64 *value) override {
        if (!window) return kIOReturnNotReady;
        *value = window->size / 512 - 1;
        return kIOReturnSuccess;
    }
    IOReturn reportMediaState(bool *present, bool *changed) override {
        *present = online;
        if (changed) *changed = false;
        return kIOReturnSuccess;
    }
    IOReturn reportRemovability(bool *value) override { *value = false; return kIOReturnSuccess; }
    IOReturn reportWriteProtection(bool *value) override { *value = true; return kIOReturnSuccess; }
    IOReturn doSynchronizeCache() override { return online ? kIOReturnSuccess : kIOReturnNotReady; }
    IOReturn doSynchronize(UInt64, UInt64, IOOptionBits) override { return doSynchronizeCache(); }
    IOReturn getWriteCacheState(bool *value) override { *value = false; return kIOReturnSuccess; }
    IOReturn setWriteCacheState(bool) override { return kIOReturnUnsupported; }
    IOReturn doAsyncReadWrite(IOMemoryDescriptor *, UInt64, UInt64, IOStorageAttributes *, IOStorageCompletion *) override;
};
OSDefineMetaClassAndStructors(NativeUfsBlock, IOBlockStorageDevice)

bool NativeUfsBlock::prepare(unsigned i)
{
    const RootWindow &disk = layout.window[i], &table = layout.object[i];
    const auto &policy = verified_root_policies[i];
    vr_view header = {};
    int status = vr_open_header(policy.manifest, policy.manifestBytes, verified_root_key, 1, &vr_xnu_crypto, &header);
    printf("NX769J UFS RO policy %s header=%d blocks=%llu\n", disk.name, status, (unsigned long long)header.block_count);
    if (status != VR_OK || memcmp(header.volume_uuid, nxRootUuid[i], 16) ||
        header.image_bytes != disk.size || (disk.size & 4095) || memcmp(header.image_sha256, disk.sha256, 32) ||
        header.block_count * 32 != table.size || memcmp(policy.manifest + 88, table.sha256, 32) ||
        (table.size & 4095) || table.size > 128ULL * 1024 * 1024) return false;
    const size_t bytes = policy.manifestBytes + table.size;
    allocation = round_page(bytes);
    if (kmem_alloc(kernel_map, &envelope, allocation, static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA),
                   VM_KERN_MEMORY_SECURITY) != KERN_SUCCESS) {
        envelope = 0;
        return false;
    }
    auto *data = reinterpret_cast<uint8_t *>(envelope);
    memcpy(data, policy.manifest, policy.manifestBytes);
    // The transport copies from the DMA slot. Do not use the 4 KiB GPT scratch here.
    for (uint64_t at = 0; at < table.size; ) {
        uint32_t blocks = static_cast<uint32_t>(min(uint64_t(kDataMax), table.size - at) / 4096);
        if (hostRead4k(0, kNxFirst + (table.offset + at) / 4096, blocks,
                       data + policy.manifestBytes + at) != kIOReturnSuccess) return false;
        at += blocks * 4096;
    }
    if (mach_vm_protect(kernel_map, envelope, allocation, TRUE, VM_PROT_READ) != KERN_SUCCESS) return false;
    status = vr_open(data, bytes, verified_root_key, 1, &vr_xnu_crypto, &verified);
    printf("NX769J UFS RO verified %s status=%d table=%llu\n", disk.name, status, (unsigned long long)table.size);
    if (status != VR_OK || !verified.hashes || verified.image_bytes != disk.size) return false;
    window = &disk;
    return true;
}

static NativeUfsBlock *nxPublished[2];

bool NativeUfsBlock::authenticates(unsigned i, uint8_t *digest) const
{
    if (!online || !envelope || !verified.hashes || i >= 2 || window != &layout.window[i] ||
        verified.image_bytes != window->size || memcmp(verified.volume_uuid, nxRootUuid[i], 16)) return false;
    if (digest) {
        const size_t length = VR_HEADER_BYTES + VR_SIGNATURE_BYTES + verified.block_count * 32;
        if (length > allocation) return false;
        SHA384_CTX context;
        SHA384_Init(&context);
        SHA384_Update(&context, reinterpret_cast<const void *>(envelope), length);
        SHA384_Final(digest, &context);
    }
    return true;
}

#include "Nx769jRootBinding.h"

void NativeUfsBlock::free()
{
    for (auto &block : nxPublished) if (block == this) block = nullptr;
    if (envelope) kmem_free(kernel_map, envelope, allocation);
    IOBlockStorageDevice::free();
}

bool NativeUfsBlock::start(IOService *provider)
{
    if (!window || !verified.hashes || !IOBlockStorageDevice::start(provider)) return false;
    OSDictionary *protocol = OSDictionary::withCapacity(2);
    OSString *location = OSString::withCString(kIOPropertyInternalKey);
    OSString *type = OSString::withCString(kIOPropertyPhysicalInterconnectTypeVirtual);
    bool ok = protocol && location && type && protocol->setObject(kIOPropertyPhysicalInterconnectLocationKey, location) &&
              protocol->setObject(kIOPropertyPhysicalInterconnectTypeKey, type) &&
              setProperty(kIOPropertyProtocolCharacteristicsKey, protocol);
    OSSafeReleaseNULL(location);
    OSSafeReleaseNULL(type);
    OSSafeReleaseNULL(protocol);
    if (!ok) return false;
    unsigned index = window == &layout.window[0] ? 0 : 1;
    if (nxPublished[index] || window != &layout.window[index]) return false;
    online = true;
    nxPublished[index] = this;
    registerService();
    return true;
}

IOReturn NativeUfsBlock::doAsyncReadWrite(IOMemoryDescriptor *buffer, UInt64 block, UInt64 count,
                                          IOStorageAttributes *, IOStorageCompletion *completion)
{
    if (!online || !window) return kIOReturnNotReady;
    if (!buffer || !completion || !completion->action || !count || count > buffer->getLength() / 512)
        return kIOReturnBadArgument;
    if (buffer->getDirection() != kIODirectionIn) return kIOReturnNotWritable;
    struct Operations {
        IOMemoryDescriptor *destination;
        const vr_view *view;
        void lock() { IOLockLock(readLock); }
        void unlock() { IOLockUnlock(readLock); }
        IOReturn read(uint64_t lba, uint32_t blocks, void *dst) { return hostRead4k(0, lba, blocks, dst); }
        IOReturn verify(uint64_t index, const void *data, size_t size) {
            return vr_verify_block(view, index, data, size, &vr_xnu_crypto) == VR_OK
                ? kIOReturnSuccess : kIOReturnNotPrivileged;
        }
        uint64_t copy(uint64_t at, const void *data, uint64_t size) { return destination->writeBytes(at, data, size); }
    } ops = {buffer, &verified};
    auto result = ufsReadWindow(ops, uint64_t(kNxFirst) * 4096 + window->offset, window->size, block, count, bounce);
    if (result.status != kIOReturnSuccess)
        printf("NX769J UFS RO failure %s read=%llx status=%x\n", window->name, block, result.status);
    completion->action(completion->target, completion->parameter, result.status, result.done);
    return kIOReturnSuccess;
}

class NativeUfs : public IOService {
    OSDeclareDefaultStructors(NativeUfs)
public:
    bool start(IOService *provider) override;
};
OSDefineMetaClassAndStructors(NativeUfs, IOService)

static bool nxMediaReady(const char *uuid, NativeUfsBlock *window)
{
    OSDictionary *matching = IOService::serviceMatching("IOMedia");
    OSDictionary *properties = OSDictionary::withCapacity(1);
    OSString *wanted = OSString::withCString(uuid);
    OSIterator *iter = matching && properties && wanted && properties->setObject("UUID", wanted) &&
        matching->setObject("IOPropertyMatch", properties) ? IOService::getMatchingServices(matching) : nullptr;
    OSSafeReleaseNULL(wanted);
    OSSafeReleaseNULL(properties);
    OSSafeReleaseNULL(matching);
    if (!iter) return false;
    auto *media = OSDynamicCast(IORegistryEntry, iter->getNextObject());
    bool unique = media && !iter->getNextObject() && iter->isValid();
    IORegistryIterator *parents = unique ? IORegistryIterator::iterateOver(media, gIOServicePlane,
        kIORegistryIterateRecursively | kIORegistryIterateParents) : nullptr;
    bool found = parents && ufsMediaHasAncestor(*parents, window);
    OSSafeReleaseNULL(parents);
    iter->release();
    return found;
}

struct NxPublication {
    NativeUfs *owner;
    NativeUfsBlock *device[2];
    bool attached[2];
    UfsRootPlan plan;
    bool prepare(unsigned i) {
        device[i] = OSTypeAlloc(NativeUfsBlock);
        return device[i] && device[i]->init(nullptr) && device[i]->prepare(i) && (attached[i] = device[i]->attach(owner));
    }
    void discard(unsigned i) {
        if (attached[i]) device[i]->detach(owner);
        OSSafeReleaseNULL(device[i]);
    }
    bool validate() { return memcmp(nxRootUuid[0], nxRootUuid[1], 16) != 0; }
    bool start(unsigned i) {
        if (!device[i]->start(owner)) return false;
        printf("NativeUfs: published %s\n", layout.window[i].name);
        return true;
    }
    bool wait(unsigned i) {
        for (unsigned tick = 0; tick <= 300; ++tick) {
            if (nxMediaReady(nxRootUuidString[i], device[i])) {
                printf("NativeUfs: %s volume %s ready\n", layout.window[i].name, nxRootUuidString[i]);
                return true;
            }
            if (tick && tick % 50 == 0)
                printf("NativeUfs: %s volume %s still missing after %u s, window busy %u\n",
                       layout.window[i].name, nxRootUuidString[i], tick / 10, device[i]->getBusyState());
            IOSleep(100);
        }
        return false;
    }
    static void publish(void *context, wait_result_t) {
        auto &pub = *static_cast<NxPublication *>(context);
        const auto result = ufsPublishRootWindows(pub, pub.plan);
        if (result.phase != UfsRootPhase::Complete)
            panic("SourceStorage: media phase %u window %u published %u", unsigned(result.phase), result.index, result.published);
#ifdef NX769J_RAM_DATA
        nxModemSurvey();
#endif
    }
    bool schedule() {
        thread_t worker = nullptr;
        if (kernel_thread_start(publish, this, &worker) != KERN_SUCCESS) return false;
        thread_deallocate(worker);
        return true;
    }
};

bool NativeUfs::start(IOService *provider)
{
    static NxPublication pub = {};
    const char *names[] = {layout.window[0].name, layout.window[1].name};
    if (!IOService::start(provider) || !ufsBuildRootPlan(names, 2, pub.plan)) return false;
    pub.owner = this;
    readLock = IOLockAlloc();
    bounce = static_cast<uint8_t *>(IOMallocData(kDataMax));
    if (!readLock || !bounce) return false;
    const auto result = ufsPrepareRootWindows(pub, 2);
    if (result.phase != UfsRootPhase::Complete)
        panic("SourceStorage: prepare phase %u window %u command %u result %x", unsigned(result.phase), result.index,
              gRootDiagnostic.command, gRootDiagnostic.result);
    return true;
}

static void nxStartRootMedia()
{
    uint32_t active = 0;
    if (!PE_parse_boot_argn("nx769j-root", &active, sizeof(active)) || active != 1) return;
    printf("SourceStorage: startup root-policies\n");
    uint8_t digest[32];
    if (!vr_xnu_crypto.sha256(gScratch, 4096, digest) || memcmp(digest, nxRootManifest, sizeof(digest)) ||
        verified_root_policy_count != 2 || layout.windows != 2 || layout.objects != 2 ||
        strcmp(layout.window[0].name, "OS") || strcmp(layout.window[1].name, "SystemOS") ||
        strcmp(layout.object[0].name, "OS.vroot") || strcmp(layout.object[1].name, "SystemOS.vroot"))
        panic("SourceStorage: wrong unixnu manifest for 24A446");
    printf("SourceStorage: startup storage-family\n");
    OSReturn status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOStorageFamily");
    if (status != kOSReturnSuccess) panic("SourceStorage: IOStorageFamily load %x", status);
    const OSSymbol *name = OSSymbol::withCString("IOBlockStorageDevice");
    storageParent = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    OSSafeReleaseNULL(name);
    if (!storageParent || storageParent->getClassSize() != sizeof(IOBlockStorageDevice))
        panic("SourceStorage: IOBlockStorageDevice ABI %u expected %lu",
              storageParent ? storageParent->getClassSize() : 0, sizeof(IOBlockStorageDevice));
    printf("SourceStorage: startup apfs-family\n");
    status = OSKextLoadKextWithIdentifier("com.apple.filesystems.apfs");
    if (status != kOSReturnSuccess) panic("SourceStorage: APFS load %x", status);
    printf("SourceStorage: startup storage-classes\n");
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) panic("SourceStorage: cannot begin class registration");
    nxStorageBaseInit();
    nxStorageUfsInit();
#ifdef NX769J_RAM_DATA
    nxStorageRamInit();
#endif
    status = OSMetaClass::postModLoad(handle);
    if (status != kOSReturnSuccess) panic("SourceStorage: class registration failed %x", status);
    printf("SourceStorage: startup platform-provider\n");
    OSDictionary *matching = IOService::serviceMatching("IOPlatformExpertDevice");
    IOService *provider = matching ? IOService::waitForMatchingService(matching, 5000000000ULL) : nullptr;
    if (!provider) panic("SourceStorage: missing platform root");
    printf("SourceStorage: startup ufs-start\n");
    NativeUfs *service = OSTypeAlloc(NativeUfs);
    if (!service || !service->init() || !service->attach(provider) || !service->start(provider))
        panic("SourceStorage: UFS service start failed");
    printf("SourceStorage: UFS started through public IOStorageFamily interface\n");
#ifdef NX769J_RAM_DATA
    printf("SourceStorage: startup data-start\n");
    IOService *disk = OSDynamicCast(IOService, OSMetaClass::allocClassWithName("NativeRamBlock"));
    if (!disk || !disk->init() || !disk->attach(provider) || !disk->start(provider))
        panic("SourceStorage: cannot start the Data disk");
    if (!native_ram_block_sparse || !native_ram_block_bytes || native_ram_block_bytes > (2ULL << 30))
        panic("SourceStorage: expected packed RAM Data up to 2 GiB");
    printf("NX769J RAM Data started bytes=%llu\n", (unsigned long long)native_ram_block_bytes);
#endif
}
