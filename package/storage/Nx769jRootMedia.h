// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the 24A446 ShengUfs source adapter. The verified NativeUfs
// driver owns the UFS transport, root-window verification and publication.
// This header only adds the NX769J board policy: the compiled-in owner
// policies, the unixnu GPT geometry check, the RAM Data disk and the LUN 4
// modem/ADSP survey. It follows sheng's SourceStorage.cpp start-up order.
#pragma once
#include <IOKit/IOService.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <IOKit/storage/IOBlockStorageDevice.h>
#include <libkern/OSKextLib.h>
#include <libkern/crypto/sha2.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/libkern.h>
#include <mach/kmod.h>
#include <mach/mach_time.h>
#include <machine/machine_routines.h>
#include <sys/param.h>
#include <kern/task.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <vm/vm_kern.h>
#if __has_include(<vm/vm_kern_xnu.h>)
#include <vm/vm_kern_xnu.h>
#endif
#include <vm/vm_map.h>
#include <mach/mach_vm.h>
#include <string.h>
#include "verified_root.h"
#include "VerifiedBlockPolicy.h"
#include "NxRootIdentity.h"
#include "Nx769jRootPolicy.h"
#include "Nx769jRootBinding.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" void nxStorageBaseInit() __asm__("__GLOBAL__sub_I_IOBlockStorageDevice.cpp");
extern "C" void nxStorageUfsInit() __asm__("__GLOBAL__sub_I_NativeUfs.cpp");
#ifdef NX769J_RAM_DATA
extern "C" void nxStorageRamInit() __asm__("__GLOBAL__sub_I_NativeRamBlock.cpp");
extern "C" volatile uint64_t native_ram_block_bytes;
extern "C" volatile uint32_t native_ram_block_sparse;
#endif
extern "C" IOService *native_ufs_source_create(void);
extern "C" int native_ufs_part_find(const char *name, uint32_t *lun, uint64_t *first, uint64_t *blocks);
extern "C" int native_ufs_part_read(uint32_t lun, uint64_t lba, uint32_t blocks, void *dst);
extern "C" volatile uint32_t native_ufs_root_step;
extern "C" const char *volatile native_ufs_root_failure;
extern "C" bool native_source_root_policies_load(void);
extern "C" volatile uint32_t native_ufs_blocks_published;

static const OSMetaClass *storageParent;

extern "C" const OSMetaClass *native_source_storage_parent(void)
{
    if (!storageParent) panic("SourceStorage: metaclass initialized before original family");
    return storageParent;
}

// SpaceAttribution only sizes media that publish an internal interconnect
// identity. Add the stock iPhone identity before IOStorageFamily clients can
// observe a newly published block-storage device. Existing values are never
// replaced, and nx769j-storage-internal=0 leaves control images unchanged.
static IONotifier *nxStorageTraitsNotifier;
static volatile uint32_t nxStorageTraitsMarked;

static bool nxStorageTraitsPublished(void *, void *, IOService *device, IONotifier *)
{
    if (!device) return true;
    OSDictionary *protocol = OSDynamicCast(OSDictionary, device->getProperty("Protocol Characteristics"));
    const bool hadProtocol = protocol != nullptr;
    OSDictionary *owned = nullptr;
    if (!protocol) {
        owned = OSDictionary::withCapacity(2);
        protocol = owned;
    }
    if (!protocol) return true;
    bool changed = false;
    if (!protocol->getObject("Physical Interconnect")) {
        OSString *interconnect = OSString::withCString("Apple Fabric");
        changed = interconnect && protocol->setObject("Physical Interconnect", interconnect);
        OSSafeReleaseNULL(interconnect);
    }
    if (!protocol->getObject("Physical Interconnect Location")) {
        OSString *location = OSString::withCString("Internal");
        changed = (location && protocol->setObject("Physical Interconnect Location", location)) || changed;
        OSSafeReleaseNULL(location);
    }
    if (!protocol->getObject("Physical Interconnect") ||
        !protocol->getObject("Physical Interconnect Location")) {
        OSSafeReleaseNULL(owned);
        return true;
    }
    if (owned) {
        const bool published = device->setProperty("Protocol Characteristics", owned);
        OSSafeReleaseNULL(owned);
        if (!published) return true;
    } else if (!changed) {
        return true;
    }
    const uint32_t marked = __atomic_add_fetch(&nxStorageTraitsMarked, 1, __ATOMIC_RELAXED);
    printf("NX769J storage traits marked=%u had=%u\n", marked, unsigned(hadProtocol));
    return true;
}

static void nxStorageTraitsInstall()
{
    uint32_t enabled = 1;
    if (PE_parse_boot_argn("nx769j-storage-internal", &enabled, sizeof(enabled)) && enabled == 0) {
        printf("NX769J storage traits internal=0\n");
        return;
    }
    if (nxStorageTraitsNotifier) return;
    OSDictionary *matching = IOService::serviceMatching("IOBlockStorageDevice");
    if (!matching) {
        printf("NX769J storage traits matching failed\n");
        return;
    }
    nxStorageTraitsNotifier = IOService::addMatchingNotification(
        gIOPublishNotification, matching, nxStorageTraitsPublished, nullptr, nullptr, 0);
    matching->release();
    printf("NX769J storage traits installed internal=1 marked=%u\n",
           __atomic_load_n(&nxStorageTraitsMarked, __ATOMIC_RELAXED));
}

#ifdef NX769J_RAM_DATA
#include <IOKit/IOBufferMemoryDescriptor.h>
#include "Nx769jAdspSplit.h"
#include "Nx769jMpssHandoff.h"
#include "../battery/adsp/FirmwarePair.h"

// All LUN 4 reads are field-checked here before reaching the verified driver.
// The owner-root windows live on LUN 0; this grant never widens to them.
static bool nxFirmwareTransfer(nx_modem::Request request, void *to)
{
    if (!request.blocks) return request.phase == 1 && request.lba == 0;
    if (!to) return false;
    if (request.phase == 1) {
        if (!((request.lba == 1 && request.blocks == 1) ||
              (request.lba == 2 && request.blocks == 3))) return false;
    } else if (request.phase == 2 || request.phase == 3) {
        if (request.blocks > (request.phase == 3 ? nx_modem::RunBlocks : 1u)) return false;
        if (request.lba < nx_modem::First || request.lba - nx_modem::First >= nx_modem::Blocks ||
            request.blocks > nx_modem::Blocks - (request.lba - nx_modem::First)) return false;
    } else return false;
    return native_ufs_part_read(4, request.lba, request.blocks, to) != 0;
}

static void nxCacheCivac(const void *start, size_t length)
{
    uintptr_t address = reinterpret_cast<uintptr_t>(start) & ~uintptr_t(63);
    uintptr_t end = reinterpret_cast<uintptr_t>(start) + length;
    for (; address < end; address += 64)
        __asm__ volatile("dc civac, %0" :: "r"(address) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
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
        nxCacheCivac(data, size);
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

static bool nxModemSurveyEnabled()
{
    const auto arg = [](const char *name, uint32_t expected) {
        uint32_t value = 0;
        return PE_parse_boot_argn(name, &value, sizeof(value)) && value == expected;
    };
    if (!arg("nx769j-cdc-wd", 1) || !arg("nx769j-cdc-early", 1) ||
        !arg("data-persist", 0) || !arg("sheng-data-persist", 0)) return false;
    if (arg("nx769j-modem-ro", 1) && arg("nx769j-adsp-ro", 1)) return true;
    // A production boot with no PIL provider need not stage a second copy
    // of the modem firmware. This path has no cold power or launch grant.
    return arg("nx769j-batt", 2) && arg("nx769j-adsp-stage", 1) &&
           arg("nx769j-ufs-ro", 1) && arg("native-ufs-root", 1) && nx769j_adsp_pil_pending();
}

static void nxModemSurvey()
{
    static nx_modem::Reader reader;
    static unsigned started;
    const auto arg = [](const char *name, uint32_t expected) {
        uint32_t value = 0;
        return PE_parse_boot_argn(name, &value, sizeof(value)) && value == expected;
    };
    if (!nxModemSurveyEnabled() || __atomic_exchange_n(&started, 1, __ATOMIC_ACQ_REL)) return;
    const bool ok = reader.inspect(nxFirmwareTransfer, vr_xnu_crypto.sha256);
    printf("NX769J ADSP modem ok=%u step=%u family=%u reads=%u calls=%u\n",
           unsigned(ok), reader.step, reader.matched, reader.reads, reader.calls);
    if (ok || (reader.step >= 5 && reader.planStatus))
        printf("NX769J ADSP plan status=%u loads=%u bytes=%u zero=%u config=%u\n",
               reader.planStatus, reader.segments, reader.loaded, reader.zero, reader.config);
    // The stage request implies split verification; the split-only flag still works.
    if (!ok || !(arg("nx769j-split-ro", 1) || arg("nx769j-adsp-stage", 1))) return;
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
    // The verified driver owns the shared transport; no slot is held here.
    const nx769j_power::FirmwarePair pair{dtb.view, dsp.view, stage.memory, size, reader.matched};
    const unsigned retained = firmware ? nx769j_adsp_pair_verified(&pair) : 0;
    if (!(retained & 2)) dsp.release();
    if (!(retained & 1)) dtb.release();
    if (memory) kmem_free(kernel_map, memory, size);
}

// Observe the media as published to clients, including the Data device. The
// signed windows and APFS containers overlap, so never sum these capacities.
static void nxStorageRegistry(unsigned pass)
{
    OSDictionary *matching = IOService::serviceMatching("IOMedia");
    OSIterator *iterator = matching ? IOService::getMatchingServices(matching) : nullptr;
    OSSafeReleaseNULL(matching);
    unsigned count = 0;
    while (iterator && count < 24) {
        OSObject *object = iterator->getNextObject();
        if (!object) break;
        IOService *media = OSDynamicCast(IOService, object);
        if (!media) continue;
        OSString *bsd = OSDynamicCast(OSString, media->getProperty("BSD Name"));
        OSNumber *size = OSDynamicCast(OSNumber, media->getProperty("Size"));
        OSNumber *block = OSDynamicCast(OSNumber, media->getProperty("Preferred Block Size"));
        printf("NX769J media pass=%u disk=%.20s bytes=%llu sector=%llu whole=%u writable=%u busy=%u\n",
               pass, bsd ? bsd->getCStringNoCopy() : "-",
               size ? (unsigned long long)size->unsigned64BitValue() : 0ULL,
               block ? (unsigned long long)block->unsigned64BitValue() : 0ULL,
               unsigned(media->getProperty("Whole") == kOSBooleanTrue),
               unsigned(media->getProperty("Writable") == kOSBooleanTrue), unsigned(media->getBusyState()));
        ++count;
    }
    OSSafeReleaseNULL(iterator);
    printf("NX769J media pass=%u count=%u root_busy=%u\n", pass, count,
           unsigned(IOService::getServiceRoot()->getBusyState()));
}

// Run the survey only after both signed root windows are published.
static void nxModemSurveyThread(void *, wait_result_t)
{
    for (unsigned tick = 0; tick != 600 && native_ufs_blocks_published < 2; ++tick) IOSleep(100);
    if (native_ufs_blocks_published < 2) return;
    nxModemSurvey();
    // The MPSS worker has a separate LUN 4 grant. Do not hold an ADSP
    // staging allocation or delay the authenticated battery launch for it.
    nx_mpss::start();
    // No media references or provider locks survive between observations.
    IOSleep(5000);
    nxStorageRegistry(1);
    IOSleep(120000);
    nxStorageRegistry(2);
}
#endif

static void nxVerifyRootMedia()
{
    uint8_t *manifest = static_cast<uint8_t *>(IOMallocData(4096));
    if (!manifest) panic("SourceStorage: root manifest allocation failed");
    uint8_t digest[32] = {};
    const bool read = native_ufs_part_read(0, kNxFirst, 1, manifest) != 0;
    const bool hashed = read && vr_xnu_crypto.sha256(manifest, 4096, digest);
    const bool match = hashed && !memcmp(digest, nxRootManifest, sizeof(digest));
    IOFreeData(manifest, 4096);
    if (!match) {
        if (!read) panic("SourceStorage: unixnu manifest read failed");
        panic("SourceStorage: wrong unixnu manifest for 24A446");
    }
    uint32_t lun = 0;
    uint64_t first = 0, blocks = 0;
    if (!native_ufs_part_find("unixnu", &lun, &first, &blocks) || lun != 0 ||
        first != kNxFirst || blocks != kNxLast - kNxFirst + 1)
        panic("SourceStorage: unexpected unixnu partition geometry");
    printf("NX769J root media unixnu lun=%u first=%llu blocks=%llu\n", lun,
           (unsigned long long)first, (unsigned long long)blocks);
}

static void nxStartRootMedia()
{
    uint32_t active = 0;
    if (!PE_parse_boot_argn("nx769j-root", &active, sizeof(active)) || active != 1) return;
    uint32_t verifiedRoot = 0;
    if (!PE_parse_boot_argn("native-ufs-root", &verifiedRoot, sizeof(verifiedRoot)) || verifiedRoot != 1)
        panic("SourceStorage: verified NativeUfs requires native-ufs-root=1");
    printf("SourceStorage: startup storage-family\n");
    OSReturn status = OSKextLoadKextWithIdentifier("com.apple.iokit.IOStorageFamily");
    if (status != kOSReturnSuccess) panic("SourceStorage: IOStorageFamily load failed %x", status);
    const OSSymbol *name = OSSymbol::withCString("IOBlockStorageDevice");
    storageParent = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    OSSafeReleaseNULL(name);
    if (!storageParent || storageParent->getClassSize() != sizeof(IOBlockStorageDevice))
        panic("SourceStorage: original base layout %u differs from source %lu",
              storageParent ? storageParent->getClassSize() : 0, sizeof(IOBlockStorageDevice));
    printf("SourceStorage: startup root-policies\n");
    if (!native_source_root_policies_load()) panic("SourceStorage: root policy authentication failed");
    printf("SourceStorage: startup apfs-family\n");
    status = OSKextLoadKextWithIdentifier("com.apple.filesystems.apfs");
    if (status != kOSReturnSuccess) panic("SourceStorage: APFS load failed %x", status);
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
    if (!provider) panic("SourceStorage: platform root unavailable");
    nxStorageTraitsInstall();
    printf("SourceStorage: startup ufs-start\n");
    IOService *storageDriver = native_ufs_source_create();
    if (!storageDriver) panic("SourceStorage: cannot allocate UFS service");
    const char *step = !storageDriver->init() ? "init" : !storageDriver->attach(provider) ? "attach" :
                       !storageDriver->start(provider) ? "start" : nullptr;
    if (step)
        panic("SourceStorage: UFS %s failed (root step %u: %s)", step, native_ufs_root_step,
              native_ufs_root_failure ? native_ufs_root_failure : "no reason recorded");
    nxVerifyRootMedia();
    printf("SourceStorage: UFS started through public IOStorageFamily interface\n");
#ifdef NX769J_RAM_DATA
    printf("SourceStorage: startup data-start\n");
    IORegistryEntry *map = IORegistryEntry::fromPath("/chosen/memory-map", gIODTPlane);
    const bool packed = map && map->getProperty("PackedRAMDisk");
    const bool seed = packed || (map && map->getProperty("RAMDisk"));
    OSSafeReleaseNULL(map);
    uint32_t direct = 0;
    PE_parse_boot_argn("nx-data", &direct, sizeof(direct));
    if (direct && (direct != 1 || !packed))
        panic("SourceStorage: direct Data requires its packed identity seed");
    if (seed) {
        IOService *disk = OSDynamicCast(IOService, OSMetaClass::allocClassWithName("NativeRamBlock"));
        if (!disk) panic("SourceStorage: cannot allocate the Data disk");
        const char *ramStep = !disk->init() ? "init" : !disk->attach(provider) ? "attach" :
                              !disk->start(provider) ? "start" : nullptr;
        if (ramStep) panic("SourceStorage: Data disk %s failed", ramStep);
        if (!native_ram_block_sparse || !native_ram_block_bytes ||
            (native_ram_block_bytes > (2ULL << 30) && native_ram_block_bytes != (4ULL << 30)))
            panic("SourceStorage: invalid sparse Data size");
        if (direct) {
            printf("NX769J UFS Data started bytes=%llu internal=1 fua=1\n",
                   (unsigned long long)native_ram_block_bytes);
        } else {
            printf("NX769J RAM Data max_gib=4 internal=1 virtual=1\n");
            printf("NX769J RAM Data started bytes=%llu\n", (unsigned long long)native_ram_block_bytes);
        }
    }
    if (nxModemSurveyEnabled() || nx_mpss::requested()) {
        thread_t survey = nullptr;
        if (kernel_thread_start(nxModemSurveyThread, nullptr, &survey) == KERN_SUCCESS) thread_deallocate(survey);
        else printf("SourceStorage: modem survey thread start failed\n");
    }
#endif
}
