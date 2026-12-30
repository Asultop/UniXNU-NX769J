// SPDX-License-Identifier: BSD-2-Clause-Patent
// The EFI handoff carries the pinned split pair inside its owned window.
// Build the private staging image before considering any remote operation.
#include <IOKit/IOLib.h>
#include <libkern/crypto/sha2.h>
#include <libkern/libkern.h>
#include <sys/param.h>
#include <kern/task.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include <pexpert/arm64/boot.h>
#include <machine/machine_routines.h>
#include <vm/vm_kern.h>
#if __has_include(<vm/vm_kern_xnu.h>)
#include <vm/vm_kern_xnu.h>
#endif
#include <vm/vm_map.h>
#include <mach/mach_vm.h>
#include "../storage/Nx769jAdspPayload.h"
#include "../../firmware/xnup/Nx769jRemoteMap.h"
#include "../battery/adsp/AdspBoot.h"

extern "C" size_t lz4raw_decode_buffer(uint8_t *, size_t, const uint8_t *, size_t, void *);

namespace {
using nx_modem::AdspPayload;
using nx_modem::AdspStage;

struct Codec {
    bool metadata(const uint8_t *src, unsigned size, bool dtb) const {
        static const uint8_t config[32] = {
            0x29,0x14,0x6f,0xc0,0xea,0xcb,0xa1,0xb5,0x98,0x54,0x61,0xa2,0xe9,0xde,0xb5,0x5a,
            0x89,0xe1,0x7c,0xbf,0xbe,0xe7,0xd7,0x57,0x71,0x9f,0xca,0x4e,0x9b,0xbf,0xdd,0x99};
        static const uint8_t firmware[32] = {
            0xf6,0x10,0x02,0x69,0xd8,0x99,0xd4,0x2e,0x18,0x68,0xd4,0x26,0x32,0x80,0x03,0xde,
            0x87,0x8c,0x0d,0x87,0x04,0x74,0x7f,0xe3,0xd6,0xf4,0x46,0xdd,0x1e,0xb2,0xf9,0x44};
        uint8_t actual[32];
        SHA256_CTX ctx;
        SHA256_Init(&ctx);
        SHA256_Update(&ctx, src, size);
        SHA256_Final(actual, &ctx);
        return !memcmp(actual, dtb ? config : firmware, sizeof(actual));
    }
    bool digest(const uint8_t *src, unsigned size, const uint8_t *expected) const {
        uint8_t actual[48];
        SHA384_CTX ctx;
        SHA384_Init(&ctx);
        SHA384_Update(&ctx, src, size);
        SHA384_Final(actual, &ctx);
        return !memcmp(actual, expected, sizeof(actual));
    }
    size_t decode(uint8_t *out, size_t space, const uint8_t *src, size_t size) const {
        return lz4raw_decode_buffer(out, space, src, size, nullptr);
    }
};

bool span(DTEntry map, const char *name, uint64_t (&range)[2])
{
    const void *value = nullptr;
    unsigned bytes = 0;
    if (SecureDTGetProperty(map, name, &value, &bytes) != kSuccess || !value ||
        bytes != sizeof(range)) return false;
    memcpy(range, value, bytes);
    return !(range[0] & 4095) && range[1] && range[1] <= UINT64_MAX - range[0];
}

struct Workspace {
    AdspPayload reader;
    nx769j_power::AdspBoot phases;
    uint8_t block[AdspPayload::Block + 1];
};

static void reportReservations(const boot_args *boot)
{
    static_assert(sizeof(nx_remote_record)==64);
    DTEntry chosen = nullptr;
    const void *data = nullptr;
    unsigned size = 0;
    nx_remote_record r{};
    if (boot && SecureDTLookupEntry(nullptr,"/chosen",&chosen)==kSuccess &&
        SecureDTGetProperty(chosen,NX_REMOTE_PROPERTY,&data,&size)==kSuccess &&
        data && size==sizeof(r)) memcpy(&r,data,sizeof(r));
    const bool high = boot && r.high==boot->physBase && r.span==boot->memSize;
    const bool outside = chosen &&
        SecureDTGetProperty(chosen,"darwinboot-memory-outside",&data,&size)==kSuccess &&
        data && size>=16 && !memcmp(data,&r.outside,16);
    IOLog("NX769J REMOTE map descriptors=%u present=%x complete=%x reserved=%x uc=%x conflict=%x overlap=%x\n",
        r.descriptors,r.present,r.complete,r.reserved,r.uncached,r.conflict,r.overlap);
    IOLog("NX769J REMOTE high=%u outside=%u verified=%u ownership=0\n",
        unsigned(high),unsigned(outside),unsigned(high && outside && nx_remote_valid(&r)));
}

static const uint8_t *mapped(const boot_args *boot, uint64_t (&range)[2])
{
    DTEntry map = nullptr;
    if (!boot || SecureDTLookupEntry(nullptr, "/chosen/memory-map", &map) != kSuccess ||
        !span(map, "AdspFirmware", range) || range[1] <= AdspPayload::Data ||
        range[1] > AdspPayload::Limit || range[0] < boot->physBase ||
        range[0] >= boot->topOfKernelData || range[1] > boot->topOfKernelData - range[0] ||
        boot->physBase < NX_ADSP_BASE + NX_ADSP_SIZE ||
        boot->topOfKernelData - boot->physBase > boot->memSize) return nullptr;
    // Firmware immediately follows the page-padded driver pack. No property
    // may borrow the low ADSP reservation, a sibling's pages or the next bank.
    const char *names[] = {"PackedRAMDisk", "TrustCache", "GpuAddon", "DriverPack"};
    uint64_t previous = boot->physBase;
    for (auto name : names) {
        uint64_t other[2];
        if (!span(map, name, other) || other[0] < previous ||
            other[0] + other[1] > range[0]) return nullptr;
        previous = other[0] + other[1];
    }
    if (range[0] - previous >= 4096 || boot->topOfKernelData - (range[0] + range[1]) >= 16384)
        return nullptr;
    const auto *p = reinterpret_cast<const uint8_t *>(ml_static_ptovirt(range[0]));
    if (!p || reinterpret_cast<uintptr_t>(p) > UINTPTR_MAX - range[1] ||
        ml_static_ptovirt(range[0] + range[1] - 1) != reinterpret_cast<uintptr_t>(p + range[1] - 1))
        return nullptr;
    return p;
}
}

extern "C" bool nx769j_resident_adsp_prepare(void);
extern "C" bool nx769j_resident_adsp_prepare(void)
{
    static uint32_t started;
    if (__atomic_exchange_n(&started, 1u, __ATOMIC_ACQ_REL)) return false;
    const auto *boot = static_cast<const boot_args *>(PE_state.bootArgs);
    reportReservations(boot);
    uint64_t range[2]{};
    const uint8_t *src = mapped(boot, range);
    if (!src) {
        IOLog("NX769J ADSP resident mapping refused submitted=0\n");
        return false;
    }
    auto *work = static_cast<Workspace *>(IOMallocData(sizeof(Workspace)));
    constexpr size_t bytes = AdspStage::Capacity;
    vm_offset_t memory = 0;
    if (!work || kmem_alloc(kernel_map, &memory, bytes,
        static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA | KMA_NOPAGEWAIT), VM_KERN_MEMORY_IOKIT) != KERN_SUCCESS) {
        if (work) IOFreeData(work, sizeof(Workspace));
        IOLog("NX769J ADSP resident allocation failed submitted=0\n");
        return false;
    }
    bzero(work, sizeof(*work));
    Codec codec{};
    AdspStage stage{reinterpret_cast<uint8_t *>(memory), bytes, 0, 0, 0, false};
    const auto rc = work->reader.load(src, range[1], stage, codec, work->block, sizeof(work->block));
    const bool sealed = rc == AdspPayload::Ok && stage.ready &&
        mach_vm_protect(kernel_map, memory, bytes, TRUE, VM_PROT_READ) == KERN_SUCCESS;
    const nx769j_power::FirmwarePair pair{
        {src + AdspPayload::Dtb, range[0] + AdspPayload::Dtb, 4096},
        {src + AdspPayload::Dsp, range[0] + AdspPayload::Dsp, 12288},
        stage.memory, bytes, AdspPayload::Family};
    const bool ready = sealed && work->phases.inspect(pair, boot->physBase, boot->memSize);
    IOLog("NX769J ADSP resident rc=%u blocks=%u loads=%u bytes=%u bss=%u sealed=%u pair=%u submitted=0\n",
        unsigned(rc), work->reader.pieces, stage.loads, stage.copied, stage.zeroed,
        unsigned(sealed), unsigned(ready));
    // The cold owner must attest HLOS ownership, proxy and bus reservations
    // before PAS. No remote pointer can outlive these private buffers.
    kmem_free(kernel_map, memory, bytes);
    IOFreeData(work, sizeof(Workspace));
    return ready;
}
