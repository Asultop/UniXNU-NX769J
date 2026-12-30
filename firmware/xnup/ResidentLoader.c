// SPDX-License-Identifier: BSD-2-Clause-Patent
// CPU0 remains in EFI for the resident profile. The separate entry-only build
// enters XNU on the current CPU and cannot resume EFI.
#include <Uefi.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/GraphicsOutput.h>
#ifdef NX_LOADER_FV
#include <Protocol/UniXNULoader.h>
#endif
#include <Guid/FileInfo.h>
#if defined(NX_LOADER_FV) && defined(NX_LOADER_RESIDENT) && defined(NX_LOADER_VENDOR_XNUP) && \
    defined(NX_LOADER_RELEASE_CPU0) && !defined(NX_LOADER_QEMU_TEST) && !defined(NX_LOADER_DIAGNOSTIC)
#define NX_LOADER_FAST_RESIDENT 1
#endif
#include "Nx769jMachO.h"
#include "Nx769jBootArgs.h"
#include "Nx769jAdt.h"
#include "Nx769jMemoryPlan.h"
#include "Nx769jRemoteMap.h"
#include "Nx769jPayloadMap.h"
#include "Nx769jDriverPack.h"
#include "Nx769jClock.h"
#ifdef NX_LOADER_RESIDENT
#include "Nx769jLoaderCrc.h"
#endif

void *memcpy(void *destination, const void *source, size_t bytes) {
#ifdef NX_LOADER_FAST_RESIDENT
    nx_loader_copy(destination, source, bytes);
#else
    volatile uint8_t *out = destination;
    const volatile uint8_t *in = source;
    size_t i; for (i = 0; i < bytes; ++i) out[i] = in[i];
#endif
    return destination;
}
void *memset(void *destination, int value, size_t bytes) {
#ifdef NX_LOADER_FAST_RESIDENT
    nx_loader_fill(destination, value, bytes);
#else
    volatile uint8_t *out = destination;
    size_t i; for (i = 0; i < bytes; ++i) out[i] = (uint8_t)value;
#endif
    return destination;
}
static EFI_SYSTEM_TABLE *System;
#ifdef NX_LOADER_FV
static void fv_step(const char *stage);
static int fv_message(const char *text);
#else
#define fv_step(stage) ((void)0)
#endif
static void message(const char *text) {
#ifdef NX_LOADER_FV
    if (fv_message(text)) return;
#endif
    CHAR16 buffer[128];
    UINTN used = 0;
    if (!System || !System->ConOut) return;
    while (*text) {
        if (*text == '\n') buffer[used++] = '\r';
        buffer[used++] = (uint8_t)*text++;
        if (used >= 125) {
            buffer[used] = 0; System->ConOut->OutputString(System->ConOut, buffer); used = 0;
        }
    }
    buffer[used] = 0; System->ConOut->OutputString(System->ConOut, buffer);
}
static void status_line(EFI_STATUS status) {
    static const char digits[] = "0123456789abcdef";
    char text[19] = "0x0000000000000000";
    unsigned i;
    for (i = 0; i < 16; ++i) text[2 + i] = digits[(status >> ((15 - i) * 4)) & 15];
    message("NX769J EFI loader status="); message(text); message("\n");
}
#ifdef NX_LOADER_XNU_ENTRY
static void address_line(const char *name, uint64_t address) {
    static const char digits[] = "0123456789abcdef";
    char text[19] = "0x0000000000000000";
    unsigned i;
    for (i = 0; i < 16; ++i) text[2 + i] = digits[(address >> ((15 - i) * 4)) & 15];
    message(name); message(text); message("\n");
}
#endif
#ifdef NX_LOADER_VENDOR_XNUP
#include "../Platforms/ZTE/nx769jPkg/Include/Nx769jBootLayout.h"
// validate_abl() recorded the live /chosen initrd before the entry shim
// relocated the bundle. The RAM FAT driver checked this record again.
static EFI_STATUS read_payload(EFI_HANDLE image, VOID **data, UINTN *bytes) {
    (void)image;
    const struct nx_boot_info *info=(const void *)(UINTN)(NX_BASE+NX_INFO);
    EFI_BOOT_SERVICES *bs=System->BootServices;
    const UINTN packed=NX_FAT+NX_FAT_LEGACY;
    UINT32 crc;
    *data=NULL;
    *bytes=0;
    fv_step("02 CHECK ABL INITRD RANGE");
    if (info->signature!=NX_SIGNATURE ||
        *(const UINT64 *)(UINTN)(NX_BASE+16)!=packed ||
        info->fdt<NX_BASE+packed || info->fdt>=NX_LIMIT ||
        info->fdt_size<40 || info->fdt_size>0x200000 ||
        info->fdt_size>NX_LIMIT-info->fdt || info->xnup<info->fdt+info->fdt_size ||
        (info->xnup&7) || info->xnup>=NX_LIMIT || info->xnup_size<8 ||
        info->xnup_size>NX_LIMIT-info->xnup || info->initrd!=info->xnup+info->xnup_size ||
        (info->initrd&7) || info->initrd>=NX_LIMIT ||
        info->initrd_size<8 || info->initrd_size>NX_LIMIT-info->initrd)
        return EFI_COMPROMISED_DATA;
    const UINT8 *base=(const void *)(UINTN)info->xnup;
    fv_step("03 CHECK VENDOR RAMDISK CRC");
    if (EFI_ERROR(nx_loader_crc32(bs,base,info->xnup_size,&crc)) ||
        crc!=info->xnup_crc) return EFI_CRC_ERROR;
    // The first platform ramdisk is the raw XNUP. Never consume the
    // following generic ramdisk, recovery payload or bootconfig as members.
    fv_step("04 READ VENDOR XNUP");
    if (nx_xnup_u32(base)!=0x50554e58u) return EFI_NOT_FOUND;
    UINTN size=8ULL+nx_xnup_u32(base+4);
    if (size>95900000 || size!=info->xnup_size) return EFI_BAD_BUFFER_SIZE;
    // Reserved and execute-never does not exclude concurrent writers.
    // Keep an independent snapshot through member validation and staging.
    EFI_STATUS status=bs->AllocatePool(EfiLoaderData,size,data);
    if (EFI_ERROR(status)) return status;
    memcpy(*data,base,size);
    *bytes=size;
    return EFI_SUCCESS;
}
#else
static EFI_STATUS read_payload(EFI_HANDLE image, VOID **data, UINTN *bytes) {
#ifndef NX_LOADER_FV
    EFI_GUID loaded_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
    EFI_LOADED_IMAGE_PROTOCOL *loaded = NULL;
#endif
    EFI_GUID fs_guid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
    EFI_GUID info_guid = EFI_FILE_INFO_ID;
    EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs = NULL;
    EFI_FILE_PROTOCOL *root = NULL, *file = NULL;
    EFI_FILE_INFO *info = NULL;
    EFI_BOOT_SERVICES *bs = System->BootServices;
    EFI_STATUS status;
    UINTN info_bytes = 0, request;
    *data = NULL; *bytes = 0;
#ifndef NX_LOADER_FV
    status = bs->HandleProtocol(image, &loaded_guid, (VOID **)&loaded);
    if (EFI_ERROR(status)) return status;
    image=loaded->DeviceHandle;
#endif
    status = bs->HandleProtocol(image, &fs_guid, (VOID **)&fs);
    if (EFI_ERROR(status)) return status;
    status = fs->OpenVolume(fs, &root);
    if (EFI_ERROR(status)) return status;
    fv_step("02 OPEN XNUP");
    status = root->Open(root, &file, L"\\NX769J.XNUP", EFI_FILE_MODE_READ, 0);
    if (EFI_ERROR(status)) goto done;
    status = file->GetInfo(file, &info_guid, &info_bytes, NULL);
    if (status != EFI_BUFFER_TOO_SMALL || info_bytes < SIZE_OF_EFI_FILE_INFO || info_bytes > 4096) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    status = bs->AllocatePool(EfiLoaderData, info_bytes, (VOID **)&info);
    if (EFI_ERROR(status)) goto done;
    status = file->GetInfo(file, &info_guid, &info_bytes, info);
    if (EFI_ERROR(status)) goto done;
    if ((info->Attribute & EFI_FILE_DIRECTORY) || info->FileSize < 8 || info->FileSize > 95900000) {
        status = EFI_BAD_BUFFER_SIZE; goto done;
    }
    *bytes = (UINTN)info->FileSize;
    fv_step("03 ALLOCATE PAYLOAD");
    status = bs->AllocatePool(EfiLoaderData, *bytes, data);
    if (EFI_ERROR(status)) goto done;
    request = *bytes;
    fv_step("04 READ XNUP");
    status = file->Read(file, &request, *data);
    if (!EFI_ERROR(status) && request != *bytes) status = EFI_DEVICE_ERROR;
done:
    if (info) bs->FreePool(info);
    if (file) file->Close(file);
    root->Close(root);
    if (EFI_ERROR(status) && *data) { bs->FreePool(*data); *data = NULL; *bytes = 0; }
    return status;
}
#endif

#if defined(NX_LOADER_DIAGNOSTIC) || defined(NX_LOADER_XNU_ENTRY)
#ifndef NX_LOADER_RESIDENT
static EFI_STATUS update_memory_tree(uint8_t *tree, UINTN bytes,
    struct nx_boot_span window, struct nx_boot_span donation, uint64_t *usable) {
    EFI_BOOT_SERVICES *bs = System->BootServices;
    UINTN required = 0, capacity = 0, stride = 0, key = 0, size, i, attempt;
    UINT32 version = 0;
    VOID *map = NULL;
    struct nx_boot_span ranges[64];
    struct nx_memory_plan plan;
    UINTN count = 0;
    EFI_STATUS status = bs->GetMemoryMap(&required, NULL, &key, &stride, &version);
    if (status != EFI_BUFFER_TOO_SMALL || stride < 40 || required > 1024 * 1024) return EFI_COMPROMISED_DATA;
    for (attempt = 0; attempt < 3; ++attempt) {
        if (required > 1024 * 1024 || stride > 4096) return EFI_BAD_BUFFER_SIZE;
        capacity = required + 8 * stride;
        status = bs->AllocatePool(EfiLoaderData, capacity, &map);
        if (EFI_ERROR(status)) return status;
        size = capacity;
        status = bs->GetMemoryMap(&size, map, &key, &stride, &version);
        if (status != EFI_BUFFER_TOO_SMALL) break;
        bs->FreePool(map); map = NULL; required = size;
    }
    if (EFI_ERROR(status)) goto done;
    if (stride < 40 || size > capacity || size % stride || version != EFI_MEMORY_DESCRIPTOR_VERSION) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    for (i = 0; i < size; i += stride) {
        const uint8_t *descriptor = (const uint8_t *)map + i;
        const uint64_t base = nx_memory_read64(descriptor + 8);
        const uint64_t pages = nx_memory_read64(descriptor + 24);
        uint64_t end, start;
        if (!pages || pages > (UINT64_MAX - base) / 4096) { status = EFI_COMPROMISED_DATA; goto done; }
        end = base + pages * 4096;
        if (end <= donation.base || base >= donation.base + donation.bytes) continue;
        if (nx_xnup_u32(descriptor) != EfiLoaderCode ||
            (nx_memory_read64(descriptor + 32) & EFI_MEMORY_RUNTIME) || count == 64) {
            status = EFI_ACCESS_DENIED; goto done;
        }
        start = base > donation.base ? base : donation.base;
        if (end > donation.base + donation.bytes) end = donation.base + donation.bytes;
        ranges[count++] = (struct nx_boot_span){start, end - start};
    }
    if (!nx_memory_plan_build(window, ranges, count, &plan) || plan.usable != donation.bytes ||
        (donation.bytes==window.bytes ? plan.count!=0 :
         (plan.count!=1 || plan.excluded[0].base!=donation.base+donation.bytes ||
          plan.excluded[0].bytes!=4096)) ||
        !nx_memory_apply(tree, bytes, window, ranges, count, &plan)) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    *usable = plan.usable;
    if (plan.count) message("NX769J EFI loader stage=memory-map verified=1 excluded=1 kept_bytes=4096 outside=0\n");
    else message("NX769J EFI loader stage=memory-map verified=1 contiguous=1 outside=0\n");
    status = EFI_SUCCESS;
done:
    if (map) bs->FreePool(map);
    return status;
}
#endif
#ifdef NX_LOADER_RESIDENT
static struct nx_boot_span nx_outside_claim;
static const struct nx_boot_span nx_high_banks[4] = {
    {0x880000000ULL, 0x02F700000ULL},
    {0x8B0000000ULL, 0x008F00000ULL},
    {0x8C0000000ULL, 0x140000000ULL},
    {0xA00000000ULL, 0x200000000ULL},
};
static int clip_span(struct nx_boot_span window, struct nx_boot_span bank, struct nx_boot_span *out) {
    uint64_t start, end, bank_end, window_end;
    if (!out || !nx_boot_span_valid(window) || !nx_boot_span_valid(bank)) return 0;
    start = bank.base > window.base ? bank.base : window.base;
    bank_end = bank.base + bank.bytes;
    window_end = window.base + window.bytes;
    end = bank_end < window_end ? bank_end : window_end;
    if (end <= start) return 0;
    *out = (struct nx_boot_span){start, end - start};
    return 1;
}
static EFI_STATUS update_resident_memory(uint8_t *tree, UINTN bytes, struct nx_boot_span window,
    const struct nx_boot_span *owned, UINTN owned_count, uint64_t *usable) {
    EFI_BOOT_SERVICES *bs = System->BootServices;
    UINTN required = 0, capacity = 0, stride = 0, key = 0, size, i, j, attempt;
    UINT32 version = 0;
    VOID *map = NULL;
    struct nx_boot_span ranges[64];
    struct nx_memory_plan plan;
    UINTN count = 0;
    uint64_t covered, tail;
    EFI_STATUS status = bs->GetMemoryMap(&required, NULL, &key, &stride, &version);
    if (status != EFI_BUFFER_TOO_SMALL || stride < 40 || required > 1024 * 1024) return EFI_COMPROMISED_DATA;
    for (attempt = 0; attempt < 3; ++attempt) {
        if (required > 1024 * 1024 || stride > 4096) return EFI_BAD_BUFFER_SIZE;
        capacity = required + 8 * stride;
        status = bs->AllocatePool(EfiLoaderData, capacity, &map);
        if (EFI_ERROR(status)) return status;
        size = capacity;
        status = bs->GetMemoryMap(&size, map, &key, &stride, &version);
        if (status != EFI_BUFFER_TOO_SMALL) break;
        bs->FreePool(map); map = NULL; required = size;
    }
    if (EFI_ERROR(status)) goto done;
    if (stride < 40 || size > capacity || size % stride || version != EFI_MEMORY_DESCRIPTOR_VERSION) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    for (j = 0; j < owned_count; ++j) {
        covered = 0;
        for (i = 0; i < size; i += stride) {
            const uint8_t *descriptor = (const uint8_t *)map + i;
            const uint64_t base = nx_memory_read64(descriptor + 8);
            const uint64_t pages = nx_memory_read64(descriptor + 24);
            uint64_t end, start;
            if (!pages || pages > (UINT64_MAX - base) / 4096) { status = EFI_COMPROMISED_DATA; goto done; }
            end = base + pages * 4096;
            if (end <= owned[j].base || base >= owned[j].base + owned[j].bytes) continue;
            if (nx_xnup_u32(descriptor) != EfiLoaderCode ||
                (nx_memory_read64(descriptor + 32) & EFI_MEMORY_RUNTIME) || count == 64) {
                status = EFI_ACCESS_DENIED; goto done;
            }
            start = base > owned[j].base ? base : owned[j].base;
            if (end > owned[j].base + owned[j].bytes) end = owned[j].base + owned[j].bytes;
            ranges[count++] = (struct nx_boot_span){start, end - start};
            covered += end - start;
        }
        if (covered != owned[j].bytes) { status = EFI_COMPROMISED_DATA; goto done; }
    }
    tail = window.base + window.bytes > 0xC00000000ULL ? window.base + window.bytes - 0xC00000000ULL : 0;
    if (!nx_memory_plan_build(window, ranges, count, &plan) ||
        plan.usable + 0x900000ULL + 0x7100000ULL + tail != window.bytes ||
        plan.count != (tail ? 3u : 2u) ||
        plan.excluded[0].base != 0x8AF700000ULL || plan.excluded[0].bytes != 0x900000ULL ||
        plan.excluded[1].base != 0x8B8F00000ULL || plan.excluded[1].bytes != 0x7100000ULL ||
        (tail && (plan.excluded[2].base != 0xC00000000ULL || plan.excluded[2].bytes != tail)) ||
        !nx_memory_apply(tree, bytes, window, ranges, count, &plan)) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    *usable = plan.usable;
    // Claim only current Conventional pages in the measured DXE heap. CPU0
    // and the observer retain all allocations they already own. Cap this
    // first adoption experiment at 64 MiB, leaving EFI free to allocate.
    for (i = 0; i < size && !nx_outside_claim.bytes; i += stride) {
        const uint8_t *d = (const uint8_t *)map + i;
        if (nx_xnup_u32(d) != EfiConventionalMemory ||
            (nx_memory_read64(d + 32) & EFI_MEMORY_RUNTIME)) continue;
        uint64_t base = nx_memory_read64(d + 8), pages = nx_memory_read64(d + 24);
        if (!pages || pages > (UINT64_MAX-base)/4096) continue;
        uint64_t end = base + pages*4096;
        if (base < 0xb8000000ULL) base = 0xb8000000ULL;
        if (end > 0xd7cc0000ULL) end = 0xd7cc0000ULL;
        if (end <= base || end-base < (64ULL<<20)) continue;
        EFI_PHYSICAL_ADDRESS at = base;
        status = bs->AllocatePages(AllocateAddress,EfiLoaderData,16384,&at);
        if (EFI_ERROR(status)) continue;
        if (at != base) { bs->FreePages(at,16384); continue; }
        nx_outside_claim = (struct nx_boot_span){base,64ULL<<20};
    }
    if (!nx_outside_claim.bytes) {status=EFI_OUT_OF_RESOURCES;goto done;}
    struct nx_adt_view outside_view;
    if (!nx_adt_inspect(tree,bytes,&outside_view)) {status=EFI_COMPROMISED_DATA;goto done;}
    if (outside_view.remote_map.value) {
        _Static_assert(sizeof(struct nx_remote_record)==64,"remote map ABI");
        struct nx_remote_record summary={0};
        const struct nx_adt_property prop=outside_view.remote_map;
        if (prop.bytes!=sizeof(summary) || !outside_view.adsp.value) {
            status=EFI_COMPROMISED_DATA;goto done;
        }
        for (UINTN n=0;n<prop.bytes;++n) if (prop.value[n]) {status=EFI_COMPROMISED_DATA;goto done;}
        // The current map predates the outside claim. Check the actual
        // allocation separately from every low reservation in that map.
        int scanned=nx_remote_scan(map,size,stride,window.base,window.bytes,
            nx_outside_claim.base,nx_outside_claim.bytes,&summary);
        if (scanned) memcpy(tree+(prop.value-tree),&summary,sizeof(summary));
        message("NX769J EFI remote reservations observed\n");
    }
    uint8_t *wire=tree+(outside_view.outside.value-tree);
    nx_memory_u64(wire,nx_outside_claim.base);
    nx_memory_u64(wire+8,nx_outside_claim.bytes);
    address_line("NX769J EFI outside base=",nx_outside_claim.base);
    address_line("NX769J EFI outside bytes=",nx_outside_claim.bytes);
    address_line("NX769J EFI high donated bytes=",plan.usable);
    message("NX769J EFI loader stage=memory-map verified=1 banks=4 span=14GiB outside=64MiB\n");
    status = EFI_SUCCESS;
done:
    if (map) bs->FreePool(map);
    return status;
}
#endif
static void synchronize_code(uint64_t start, uint64_t bytes) {
    uint64_t ctr, at;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    const uint64_t data_line = 4ULL << ((ctr >> 16) & 15);
    const uint64_t instruction_line = 4ULL << (ctr & 15);
    for (at = start & ~(data_line - 1); at < start + bytes; at += data_line)
        __asm__ volatile("dc cvau, %0" :: "r"(at) : "memory");
    __asm__ volatile("dsb ish" ::: "memory");
    for (at = start & ~(instruction_line - 1); at < start + bytes; at += instruction_line)
        __asm__ volatile("ic ivau, %0" :: "r"(at) : "memory");
    __asm__ volatile("dsb ish\nisb" ::: "memory");
}
#endif
#ifdef NX_LOADER_DIAGNOSTIC
static EFI_STATUS diagnostic(const struct nx_xnup_directory *directory,
                             const struct nx_xnup_entry *kernel, struct nx_macho_image *image) {
    const struct nx_xnup_entry *tag = nx_xnup_find(directory, "diagnostic");
    const struct nx_xnup_entry *command = nx_xnup_find(directory, "cmdline");
    const struct nx_xnup_entry *tree = nx_xnup_find(directory, "devicetree");
    static const uint8_t expected[] = "NX769J-UEFI-PROBE-1";
    EFI_PHYSICAL_ADDRESS allocation = 0;
    EFI_BOOT_SERVICES *bs = System->BootServices;
    struct nx_boot_span available;
    struct nx_boot_input input = {0};
    struct nx_boot_args *args;
    UINTN i, kernel_bytes, tree_bytes, total, pages;
    struct nx_adt_view adt;
    EFI_STATUS status;
    if (!tag || tag->size != sizeof(expected) || !command || !tree || !tree->size || tree->size > 1048576)
        return EFI_UNSUPPORTED;
    for (i = 0; i < sizeof(expected); ++i) if (tag->data[i] != expected[i]) return EFI_UNSUPPORTED;
    if (!nx_adt_inspect(tree->data, tree->size, &adt) || !nx_adt_nx769j(&adt)) {
        message("NX769J EFI loader ADT_REJECTED\n");
        return EFI_COMPROMISED_DATA;
    }
    message("NX769J EFI loader stage=adt board=nx769j identity=D94AP\n");
    if (image->high - image->low > 128 * 1024 * 1024) return EFI_BAD_BUFFER_SIZE;
    kernel_bytes = (UINTN)((image->high - image->low + 4095) & ~(uint64_t)4095);
    tree_bytes = (tree->size + 4095u) & ~(UINTN)4095;
    // Keep one allocated page outside the donation and publish its exclusion.
    total = kernel_bytes + tree_bytes + 8192; pages = total / 4096;
    status = bs->AllocatePages(AllocateAnyPages, EfiLoaderCode, pages, &allocation);
    if (EFI_ERROR(status)) return status;
    if (nx_macho_stage(kernel->data, kernel->size, (uint8_t *)(UINTN)allocation,
                       kernel_bytes, image) != NX_MACHO_OK) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    available = (struct nx_boot_span){allocation, total - 4096};
    input.virtual_base = image->low; input.physical_base = allocation;
    input.memory_size = total;
    input.kernel = (struct nx_boot_span){allocation, image->high - image->low};
    input.tree = (struct nx_boot_span){allocation + kernel_bytes, tree->size};
    input.arguments = (struct nx_boot_span){allocation + kernel_bytes + tree_bytes, 4096};
    input.command_line = command->data; input.command_bytes = command->size;
    input.available = &available; input.available_count = 1;
    args = (struct nx_boot_args *)(UINTN)input.arguments.base;
    memcpy((VOID *)(UINTN)input.tree.base, tree->data, tree->size);
    status = update_memory_tree((uint8_t *)(UINTN)input.tree.base, tree->size,
        (struct nx_boot_span){allocation, total}, available, &input.memory_size_actual);
    if (EFI_ERROR(status)) goto done;
    if (nx_boot_args_build(&input, args) != NX_BOOT_OK) { status = EFI_COMPROMISED_DATA; goto done; }
    synchronize_code(allocation, kernel_bytes);
    message("NX769J EFI loader stage=entry diagnostic=1\n");
    uint64_t (*entry)(const struct nx_boot_args *) =
        (uint64_t (*)(const struct nx_boot_args *))(UINTN)(allocation + image->entry - image->low);
    const uint64_t result = entry(args);
    if (result != total) { status = EFI_DEVICE_ERROR; goto done; }
    message("NX769J EFI loader ENTRY_RETURNED\n");
    status = EFI_SUCCESS;
done:
    bs->FreePages(allocation, pages);
    return status;
}
#endif

#ifdef NX_LOADER_XNU_ENTRY
extern void nx769j_enter(uint64_t, uint64_t, uint64_t, uint64_t) __attribute__((noreturn));
extern const uint8_t nx769j_entry_start[], nx769j_entry_end[];

#ifndef NX_LOADER_RESIDENT
static int entry_command(const struct nx_xnup_entry *command) {
    static const char profile[] = "nx769j-bringup=platform";
    static const char mask[] = "cpumask=1";
    unsigned profiles = 0, masks = 0;
    size_t at = 0;
    if (!command || !command->size || command->size > NX_BOOT_LINE_BYTES ||
        command->data[command->size - 1]) return 0;
    while (at + 1 < command->size) {
        size_t first, count, i;
        while (at + 1 < command->size && command->data[at] == ' ') ++at;
        first = at;
        while (at + 1 < command->size && command->data[at] != ' ') {
            if (!command->data[at] || command->data[at] == '\r' || command->data[at] == '\n') return 0;
            ++at;
        }
        count = at - first;
        if (count >= 14) {
            for (i = 0; i < 14 && command->data[first+i] == (uint8_t)profile[i]; ++i) {}
            if (i == 14 && (count == 14 || command->data[first+14] == '=')) {
                if (count != sizeof(profile)-1 || ++profiles != 1) return 0;
                for (i = 0; i < count; ++i) if (command->data[first+i] != (uint8_t)profile[i]) return 0;
            }
        }
        if (count >= 7) {
            for (i = 0; i < 7 && command->data[first+i] == (uint8_t)mask[i]; ++i) {}
            if (i == 7 && (count == 7 || command->data[first+7] == '=')) {
                if (count != sizeof(mask)-1 || ++masks != 1 || command->data[first+8] != '1') return 0;
            }
        }
    }
    return profiles == 1 && masks == 1;
}

#endif
// Translation must remain numerically identical after disabling the MMU.
// Check every page, including the separately reserved entry trampoline.
static int identity_range(uint64_t address, uint64_t bytes) {
    uint64_t at, par;
    if (!bytes || bytes > UINT64_MAX - address) return 0;
    for (at = address & ~4095ULL; at < address + bytes; at += 4096) {
        __asm__ volatile("at s1e1r, %1\nisb\nmrs %0, par_el1" : "=r"(par) : "r"(at) : "memory");
        if ((par & 1) || (par & 0x000ffffffffff000ULL) != at) return 0;
    }
    return 1;
}

#ifdef NX_LOADER_RESIDENT
#include "Nx769jResidentService.h"
#endif
#ifdef NX_LOADER_FV
static struct nx_boot_video fv_video;
static const char *fv_stage;
#ifdef NX_LOADER_FAST_RESIDENT
// Keep driver entry separate from each later boot request issued by the menu.
static uint64_t nx_dxe_ticks, nx_dxe_hz;
#endif
static void fv_step(const char *stage) {
    fv_stage=stage;
    if (stage[0]>='0' && stage[0]<='9' && stage[1]>='0' && stage[1]<='9')
        boot_stage=10u*(stage[0]-'0')+(stage[1]-'0');
#ifdef NX_LOADER_FAST_RESIDENT
    if (boot_stage>0 && boot_stage<16)
        nx_progress.work[boot_stage]=ticks()-nx_progress.first-nx_progress.paint_ticks;
#endif
    if (fv_video.base) paint(&fv_video,stage);
}
static int fv_message(const char *text) {
    if (!fv_video.base) return 0;
    while (*text) nx_log_byte(&logbook,(uint8_t)*text++);
    if (!logbook.length && drawn!=logbook.serial) paint(&fv_video,fv_stage);
    return 1;
}
static void fv_begin(void) {
#ifdef NX_LOADER_FAST_RESIDENT
    nx_progress=(struct nx_loader_progress){.first=ticks(),.dxe_ticks=nx_dxe_ticks,.dxe_hz=nx_dxe_hz};
#endif
    logbook=(struct nx_boot_log){0};
    boot_fault=boot_stage=drawn=0;
    EFI_GUID guid=EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;
    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop=NULL;
    fv_video=(struct nx_boot_video){0};
    if (!EFI_ERROR(System->BootServices->LocateProtocol(&guid,NULL,(VOID **)&gop)) &&
        gop && gop->Mode && gop->Mode->Info && gop->Mode->FrameBufferBase==0xe3940000ULL &&
        gop->Mode->FrameBufferSize>=4464u*2480 && gop->Mode->Info->HorizontalResolution==1116 &&
        gop->Mode->Info->VerticalResolution==2480 && gop->Mode->Info->PixelsPerScanLine==1116) {
        fv_video=(struct nx_boot_video){0xe3940000ULL,1,4464,1116,2480,32};
    }
    fv_step("01 NX769J FV LOADER - OPEN VOLUME");
}
static void fv_error(EFI_STATUS status) {
    if (!fv_video.base) return;
    char line[65]="EFI 0000000000000000  ";
    for (unsigned i=0;i<16;++i) line[4+i]="0123456789ABCDEF"[(status>>((15-i)*4))&15];
    unsigned i=0;
    while (i<42 && fv_stage[i]) { line[22+i]=fv_stage[i];++i; }
    line[22+i]=0;
    boot_fault=1;
    paint(&fv_video,line);
    System->BootServices->Stall(8000000);
}
#endif
_Static_assert(sizeof(struct nx_boot_clock) == 40, "NX769J clock ABI");

static EFI_STATUS
stamp_clock(uint8_t *copy, const struct nx_xnup_entry *tree, struct nx_adt_property property)
{
    if (!property.value) return EFI_SUCCESS;
    if (property.bytes != sizeof(struct nx_boot_clock)) return EFI_COMPROMISED_DATA;
    struct nx_boot_clock stamp;
    memcpy(&stamp, property.value, sizeof(stamp));
    if (stamp.version != 1 || stamp.seconds || stamp.ticks || stamp.hz || stamp.zone || stamp.status)
        return EFI_COMPROMISED_DATA;
    EFI_TIME time = {0};
    if (!System->RuntimeServices || !System->RuntimeServices->GetTime) {
        stamp.status = NX_TIME_NO_SERVICE;
    } else if (EFI_ERROR(System->RuntimeServices->GetTime(&time, NULL))) {
        stamp.status = NX_TIME_READ_FAILED;
    } else {
        uint64_t hz = 0;
        __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(stamp.ticks) :: "memory");
        __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
        stamp.hz = (uint32_t)hz;
        stamp.zone = time.TimeZone;
        stamp.seconds = nx_boot_epoch(time.Year, time.Month, time.Day, time.Hour,
            time.Minute, time.Second, time.TimeZone);
        stamp.status = stamp.seconds && hz && hz <= UINT32_MAX ? NX_TIME_OK : NX_TIME_INVALID;
    }
    memcpy(copy + (property.value - tree->data), &stamp, sizeof(stamp));
    return EFI_SUCCESS;
}

static EFI_STATUS xnu_entry(const struct nx_xnup_directory *directory,
                           const struct nx_xnup_entry *kernel, struct nx_macho_image *image) {
    EFI_BOOT_SERVICES *bs = System->BootServices;
    const struct nx_xnup_entry *command = nx_xnup_find(directory, "cmdline");
    const struct nx_xnup_entry *tree = nx_xnup_find(directory, "devicetree");
    const struct nx_xnup_entry *driver_pack = nx_xnup_find(directory, "driver-pack");
    const struct nx_xnup_entry *members[3] = {
        nx_xnup_find(directory,"trustcache"), nx_xnup_find(directory,"ramdisk"),
        nx_xnup_find(directory,"gpuaddon")};
    const struct nx_xnup_entry *adsp = nx_xnup_find(directory, "adsp-pair");
    struct nx_boot_span payload_spans[5], extras[4];
    unsigned full_boot = members[0] || members[1] || members[2];
    struct nx_adt_view adt;
    struct nx_boot_input input = {0};
    struct nx_boot_span owned;
#ifdef NX_LOADER_RESIDENT
    struct nx_boot_span donated[4];
    EFI_PHYSICAL_ADDRESS claimed[4] = {0};
    UINTN claimed_pages[4] = {0};
    unsigned claimed_count = 0;
#endif
    struct nx_boot_args *args;
    EFI_PHYSICAL_ADDRESS allocation = 0;
    EFI_PHYSICAL_ADDRESS backing = 0;
    const UINTN alignment = 2u * 1024 * 1024;
#ifdef NX_LOADER_RESIDENT
    const UINTN total = 0x2F000000;
    const UINTN span = 0x380000000ULL;
#else
    const UINTN total = 256u * 1024 * 1024;
#endif
#ifndef NX_LOADER_RESIDENT
    const UINTN pages = (total + alignment) / 4096;
#endif
    UINTN kernel_bytes, tree_bytes, cursor;
    uint64_t el;
    EFI_STATUS status;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el != 4) { message("NX769J EFI loader XNU_REQUIRES_EL1\n"); return EFI_UNSUPPORTED; }
    if (!image->threaded_bytes || image->fixups_bytes || nx_xnup_find(directory, "diagnostic"))
        return EFI_UNSUPPORTED;
    if (full_boot && (!members[0] || !members[1] || !members[2] ||
        members[0]->size < 16 || members[0]->size > (16u<<20) ||
        members[1]->size < 32 || members[1]->size > (128u<<20) ||
        members[2]->size < 24 || members[2]->size > (64u<<20))) return EFI_COMPROMISED_DATA;
    if (!command || !tree || !nx_adt_inspect(tree->data, tree->size, &adt) || !nx_adt_nx769j(&adt))
        return EFI_COMPROMISED_DATA;
#ifdef NX_LOADER_VENDOR_XNUP
    if (!driver_pack) return EFI_NOT_FOUND;
#endif
    if (adsp && (!full_boot || adsp->size <= 20480 || adsp->size > (22u << 20) ||
        nx_xnup_u32(adsp->data) != 0x4441584eu || nx_xnup_u32(adsp->data+4) != 0x31305053u ||
        nx_xnup_u32(adsp->data+8) != 2 || nx_xnup_u32(adsp->data+12) != adsp->size))
        return EFI_COMPROMISED_DATA;
    if (!!adsp != !!adt.adsp.value) return EFI_COMPROMISED_DATA;
    struct nx_driver_pack_view driver_view = {0};
    if (driver_pack && !nx_driver_pack_view_init(driver_pack->data, driver_pack->size, &driver_view))
        return EFI_COMPROMISED_DATA;
    if (driver_pack) {
        UINT32 crc = 0;
        if (EFI_ERROR(bs->CalculateCrc32((VOID *)driver_view.payload,
                                         driver_view.header->payload_bytes, &crc)) ||
            crc != driver_view.header->payload_crc32) return EFI_CRC_ERROR;
        message("NX769J EFI loader driver-pack abi=1 validated=1\n");
    }
#ifdef NX_LOADER_RESIDENT
    fv_step("06 CHECK KERNEL AND MEMBERS");
    if (!full_boot || !resident_members(directory) || image->low!=NX_KERNEL_BASE ||
        image->high-image->low!=NX_KERNEL_SPAN) return EFI_COMPROMISED_DATA;
#else
    if (!entry_command(command)) return EFI_UNSUPPORTED;
    if (!full_boot && adt.trust_cache.value) return EFI_COMPROMISED_DATA;
#endif
    if (image->high - image->low > 128u * 1024 * 1024) return EFI_BAD_BUFFER_SIZE;
    kernel_bytes = (UINTN)((image->high - image->low + 4095) & ~4095ULL);
    tree_bytes = (tree->size + 4095u) & ~(UINTN)4095;
    // Match PlaceImage: boot_args on a 16 KiB boundary, ADT one page
    // later, packed Data followed by trust caches and a 16 KiB aligned addon.
    UINTN args_offset=(kernel_bytes+16383)&~(UINTN)16383;
    cursor=args_offset+4096+tree_bytes;
    if (full_boot) {
        const unsigned order[3]={1,0,2};
        for (unsigned j=0;j<3;++j) {
            unsigned i=order[j];
            if (i==2) cursor=(cursor+16383)&~(UINTN)16383;
            UINTN padded=(members[i]->size+4095u)&~(UINTN)4095;
            if (padded>total || cursor>total-padded) return EFI_BAD_BUFFER_SIZE;
            payload_spans[i]=(struct nx_boot_span){cursor,members[i]->size};
            cursor+=padded;
        }
    }
    if (driver_pack) {
        cursor=(cursor+4095u)&~(UINTN)4095;
        UINTN padded=(driver_pack->size+4095u)&~(UINTN)4095;
        if (padded>total || cursor>total-padded) return EFI_BAD_BUFFER_SIZE;
        payload_spans[3]=(struct nx_boot_span){cursor,driver_pack->size};
        cursor+=padded;
    }
    if (adsp) {
        const UINTN padded = (adsp->size + 4095u) & ~(UINTN)4095;
        if ((cursor & 4095) || padded > total || cursor > total - padded) return EFI_BAD_BUFFER_SIZE;
        payload_spans[driver_pack ? 4 : 3] = (struct nx_boot_span){cursor, adsp->size};
        cursor += padded;
    }
    if (cursor + (32u<<20) > total) return EFI_BAD_BUFFER_SIZE;
#ifdef NX_LOADER_RESIDENT
    // Claim every verified high bank. The 14 GiB span keeps the two firmware
    // holes and any tail past 0xc00000000 as exclusions.
    fv_step("07 ALLOCATE HIGH MEMORY");
    for (claimed_count = 0; claimed_count < 4; ++claimed_count) {
        EFI_PHYSICAL_ADDRESS at = nx_high_banks[claimed_count].base;
        claimed_pages[claimed_count] = (UINTN)(nx_high_banks[claimed_count].bytes / 4096);
        status = bs->AllocatePages(AllocateAddress, EfiLoaderCode, claimed_pages[claimed_count], &at);
        if (EFI_ERROR(status)) goto done;
        if (at != nx_high_banks[claimed_count].base) {
            bs->FreePages(at, claimed_pages[claimed_count]);
            status = EFI_NO_MAPPING; goto done;
        }
        claimed[claimed_count] = at;
    }
    backing = claimed[0];
#else
    status = bs->AllocatePages(AllocateAnyPages, EfiLoaderCode, pages, &backing);
    if (EFI_ERROR(status)) return status;
#endif
    // Match DarwinBoot's V=P block-offset contract. start.s builds 2 MiB
    // bootstrap mappings; a mismatched phase introduces a virtual slide while
    // the standalone Mach-O load commands still contain unslid addresses.
    allocation = backing + ((image->low - backing) & (alignment - 1));
#ifdef NX_LOADER_RESIDENT
    if (allocation < nx_high_banks[0].base ||
        cursor + (32u<<20) > nx_high_banks[0].base + nx_high_banks[0].bytes - allocation) {
        status = EFI_BAD_BUFFER_SIZE; goto done;
    }
#endif
    fv_step("08 CHECK IDENTITY MAPPING");
    if (!identity_range(allocation, total) ||
        !identity_range((uint64_t)(UINTN)nx769j_entry_start,
                        (UINTN)nx769j_entry_end - (UINTN)nx769j_entry_start)
#ifdef NX_LOADER_RESIDENT
        || !identity_range(nx_high_banks[1].base, nx_high_banks[1].bytes)
        || !identity_range(nx_high_banks[2].base, nx_high_banks[2].bytes)
        || !identity_range(nx_high_banks[3].base, nx_high_banks[3].bytes)
#endif
        ) {
        status = EFI_UNSUPPORTED; goto done;
    }
    fv_step("09 STAGE KERNEL AND ADT");
    if (nx_macho_stage(kernel->data, kernel->size, (uint8_t *)(UINTN)allocation,
                       kernel_bytes, image) != NX_MACHO_OK) { status = EFI_COMPROMISED_DATA; goto done; }
    if (driver_pack) {
#ifdef NX_LOADER_RESIDENT
        struct nx_driver_bundle_view bundle;
        const UINT64 text_slot=(UINT64)image->low+NX_PACK_TEXT_OFFSET;
        const UINT64 data_slot=(UINT64)image->low+NX_PACK_DATA_OFFSET;
        if (!nx_driver_bundle_view_init(driver_view.payload,driver_view.header->payload_bytes,&bundle)) {
            message("NX769J EFI loader driver-bundle invalid=1\n");
            status = EFI_COMPROMISED_DATA; goto done;
        }
        for (unsigned i=0;i<bundle.header->module_count;++i) {
            const struct nx_driver_bundle_entry *entry=&bundle.entries[i];
            struct nx_driver_image_view driver_image;
            UINTN text_offset, data_offset;
            if (!nx_driver_image_view_init(bundle.data+entry->image_offset,entry->image_bytes,&driver_image)) {
                message("NX769J EFI loader driver-image invalid=1\n");
                status = EFI_COMPROMISED_DATA; goto done;
            }
            if (driver_image.header->text_va<text_slot ||
                driver_image.header->text_va-text_slot>NX_PACK_TEXT_BYTES ||
                driver_image.header->text_bytes>NX_PACK_TEXT_BYTES-(driver_image.header->text_va-text_slot) ||
                driver_image.header->data_va<data_slot ||
                driver_image.header->data_va-data_slot>NX_PACK_DATA_BYTES ||
                (UINT64)driver_image.header->data_bytes+driver_image.header->bss_bytes>
                    NX_PACK_DATA_BYTES-(driver_image.header->data_va-data_slot)) {
                message("NX769J EFI loader driver-image range=invalid\n");
                status = EFI_COMPROMISED_DATA; goto done;
            }
            for (unsigned j=0;j<i;++j) {
                const struct nx_driver_bundle_entry *other=&bundle.entries[j];
                struct nx_driver_image_view previous;
                UINT64 text_end=driver_image.header->text_va+driver_image.header->text_bytes;
                UINT64 data_end=driver_image.header->data_va+driver_image.header->data_bytes+driver_image.header->bss_bytes;
                UINT64 other_text_end, other_data_end;
                if (!nx_driver_image_view_init(bundle.data+other->image_offset,other->image_bytes,&previous)) {
                    message("NX769J EFI loader driver-image invalid=1\n");
                    status = EFI_COMPROMISED_DATA; goto done;
                }
                other_text_end=previous.header->text_va+previous.header->text_bytes;
                other_data_end=previous.header->data_va+previous.header->data_bytes+previous.header->bss_bytes;
                if ((driver_image.header->text_va<other_text_end && previous.header->text_va<text_end) ||
                    (driver_image.header->data_va<other_data_end && previous.header->data_va<data_end)) {
                    message("NX769J EFI loader driver-image overlap=invalid\n");
                    status = EFI_COMPROMISED_DATA; goto done;
                }
            }
            text_offset=(UINTN)(driver_image.header->text_va-image->low);
            if (text_offset>kernel_bytes || driver_image.header->text_bytes>kernel_bytes-text_offset) {
                status = EFI_COMPROMISED_DATA; goto done;
            }
            memcpy((VOID *)(UINTN)(allocation+text_offset),driver_image.text,
                   driver_image.header->text_bytes);
            if (driver_image.header->data_bytes) {
                data_offset=(UINTN)(driver_image.header->data_va-image->low);
                if (data_offset>kernel_bytes || driver_image.header->data_bytes>kernel_bytes-data_offset) {
                    status = EFI_COMPROMISED_DATA; goto done;
                }
                memcpy((VOID *)(UINTN)(allocation+data_offset),driver_image.data,
                       driver_image.header->data_bytes);
            }
        }
        address_line("NX769J EFI loader driver-bundle modules=",bundle.header->module_count);
#else
        message("NX769J EFI loader driver-bundle requires resident binding\n");
        return EFI_UNSUPPORTED;
#endif
    }
#ifdef NX_LOADER_RESIDENT
    if (!clip_span((struct nx_boot_span){allocation, span}, nx_high_banks[0], &owned)) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    for (unsigned bank = 0; bank < 4; ++bank) {
        if (!clip_span((struct nx_boot_span){allocation, span}, nx_high_banks[bank], &donated[bank])) {
            status = EFI_COMPROMISED_DATA; goto done;
        }
    }
#else
    owned = (struct nx_boot_span){allocation,total-4096};
#endif
    input.virtual_base = image->low; input.physical_base = allocation;
#ifdef NX_LOADER_RESIDENT
    input.memory_size = span;
    input.available = donated; input.available_count = 4;
#else
    input.memory_size = total;
    input.available = &owned; input.available_count = 1;
#endif
    input.kernel = (struct nx_boot_span){allocation, image->high - image->low};
    input.tree = (struct nx_boot_span){allocation + args_offset + 4096, tree->size};
    input.arguments = (struct nx_boot_span){allocation + args_offset, 4096};
    input.command_line = command->data; input.command_bytes = command->size;
    args = (struct nx_boot_args *)(UINTN)input.arguments.base;
    memcpy((VOID *)(UINTN)input.tree.base, tree->data, tree->size);
    if (full_boot) {
        status = stamp_clock((uint8_t *)(UINTN)input.tree.base, tree, adt.clock);
        if (EFI_ERROR(status)) goto done;
        for (unsigned i=0;i<3;++i) {
            payload_spans[i].base+=allocation;
            memcpy((VOID *)(UINTN)payload_spans[i].base,members[i]->data,members[i]->size);
        }
        if (driver_pack) {
            payload_spans[3].base+=allocation;
            memcpy((VOID *)(UINTN)payload_spans[3].base,driver_pack->data,driver_pack->size);
        }
        if (adsp) {
            struct nx_boot_span *region = &payload_spans[driver_pack ? 4 : 3];
            region->base += allocation;
            memcpy((VOID *)(UINTN)region->base, adsp->data, adsp->size);
            memset((VOID *)(UINTN)(region->base + adsp->size), 0, (4096 - (adsp->size & 4095)) & 4095);
        }
        if (!nx_payload_map_full((uint8_t *)(UINTN)input.tree.base,tree->size,owned,payload_spans,
                                 driver_pack ? 4u : 3u, adsp != NULL)) {
            status=EFI_COMPROMISED_DATA;goto done;
        }
        input.ramdisk=payload_spans[1];extras[0]=payload_spans[0];extras[1]=payload_spans[2];
        input.extra_count=2;
        if (driver_pack) { extras[2]=payload_spans[3]; input.extra_count=3; }
        if (adsp) {
            extras[input.extra_count++] = payload_spans[driver_pack ? 4 : 3];
            message("NX769J EFI loader stage=adsp private=1 submitted=0\n");
        }
        input.extras=extras;
        message("NX769J EFI loader stage=payload-map TrustCache=1 PackedRAMDisk=1 GpuAddon=1\n");
        if (driver_pack) message("NX769J EFI loader stage=driver-pack handoff=vendor_boot_a map=DriverPack\n");
    }
    {
        EFI_GUID guid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;
        EFI_GRAPHICS_OUTPUT_PROTOCOL *gop=NULL;
        if (!EFI_ERROR(bs->LocateProtocol(&guid,NULL,(VOID **)&gop)) && gop && gop->Mode && gop->Mode->Info &&
            gop->Mode->Info->PixelFormat == PixelBlueGreenRedReserved8BitPerColor) {
            input.video.base=gop->Mode->FrameBufferBase;input.video.display=1;
            input.video.width=gop->Mode->Info->HorizontalResolution;
            input.video.height=gop->Mode->Info->VerticalResolution;
            input.video.rowbytes=(uint64_t)gop->Mode->Info->PixelsPerScanLine*4;input.video.depth=32;
            if (!input.video.height || input.video.rowbytes > gop->Mode->FrameBufferSize/input.video.height) {
                status=EFI_COMPROMISED_DATA;goto done;
            }
        }
    }
    fv_step("10 CHECK EFI MEMORY OWNERSHIP");
#ifdef NX_LOADER_RESIDENT
    status = update_resident_memory((uint8_t *)(UINTN)input.tree.base, tree->size,
        (struct nx_boot_span){allocation, span}, donated, 4, &input.memory_size_actual);
#else
    status = update_memory_tree((uint8_t *)(UINTN)input.tree.base, tree->size,
        (struct nx_boot_span){allocation, total}, owned, &input.memory_size_actual);
#endif
    if (EFI_ERROR(status)) goto done;
    if (nx_boot_args_build(&input, args) != NX_BOOT_OK) { status = EFI_COMPROMISED_DATA; goto done; }
    synchronize_code(allocation, kernel_bytes);
#ifdef NX_LOADER_RESIDENT
    args->top_of_kernel_data=(args->top_of_kernel_data+16383)&~16383ULL;
    address_line("NX769J resident entry_pa=",allocation+image->entry-image->low);
    address_line("NX769J resident args_pa=",input.arguments.base);
    fv_step("11 GOP AND SERVICE ABI");
    status=resident_start(args,allocation+image->entry-image->low);
#else
    message("NX769J EFI loader stage=xnu-entry el=1 relocation=kernel-owned mode=one-way\n");
    address_line("NX769J EFI loader entry_pa=", allocation + image->entry - image->low);
    address_line("NX769J EFI loader args_pa=", input.arguments.base);
    // All EFI state, payload and trampoline remain outside XNU's donation.
    // No ExitBootServices and no UFS/controller ownership changes occur here.
    nx769j_enter(input.arguments.base, allocation + image->entry - image->low, allocation, total);
#endif
done:
#ifdef NX_LOADER_RESIDENT
    if (nx_outside_claim.bytes) {bs->FreePages(nx_outside_claim.base,nx_outside_claim.bytes/4096); nx_outside_claim=(struct nx_boot_span){0};}
    while (claimed_count) {
        --claimed_count;
        if (claimed[claimed_count]) bs->FreePages(claimed[claimed_count], claimed_pages[claimed_count]);
    }
#else
    if (backing) bs->FreePages(backing, pages);
#endif
    return status;
}
#endif

static EFI_STATUS launch(EFI_HANDLE image, EFI_SYSTEM_TABLE *system) {
    VOID *payload = NULL;
    UINTN bytes = 0;
    struct nx_xnup_directory directory;
    struct nx_macho_image native;
    const struct nx_xnup_entry *kernel;
    EFI_STATUS status;
    System = system;
    message("NX769J EFI loader stage=start target=24A446\n");
    status = read_payload(image, &payload, &bytes);
    if (EFI_ERROR(status)) goto done;
#ifdef NX_LOADER_FAST_RESIDENT
    // The vendor header and bounded ABL window have already been checked.
    nx_loader_entry_time(&nx_progress,
        (const volatile struct nx_entry_time *)(UINTN)(NX_BASE + NX_INFO + NX_ENTRY_TIME_OFFSET),
        *(const volatile UINT64 *)(UINTN)(NX_BASE + NX_ENTRY + NX_ENTRY_TIME_TAG_OFFSET),
        *(const volatile UINT64 *)(UINTN)(NX_BASE + 16));
#endif
    fv_step("05 CHECK XNUP AND MACH-O");
    if (!nx_xnup_parse(payload, bytes, 95900000, &directory)) { status = EFI_COMPROMISED_DATA; goto done; }
    message("NX769J EFI loader stage=xnup valid=1\n");
    kernel = nx_xnup_find(&directory, "kernel");
    if (!kernel || nx_macho_inspect(kernel->data, kernel->size, &native) != NX_MACHO_OK) {
        status = EFI_COMPROMISED_DATA; goto done;
    }
    message("NX769J EFI loader stage=macho valid=1\n");
    if (native.fixups_bytes) {
        message("NX769J EFI loader FIXUPS_PENDING\n"); status = EFI_UNSUPPORTED; goto done;
    }
    if (native.threaded_bytes) {
#ifndef NX_LOADER_XNU_ENTRY
        message("NX769J EFI loader KERNEL_SELF_RELOCATION_PENDING\n");
        status = EFI_UNSUPPORTED; goto done;
#endif
    }
#ifdef NX_LOADER_XNU_ENTRY
    status = xnu_entry(&directory, kernel, &native);
#elif defined(NX_LOADER_DIAGNOSTIC)
    status = diagnostic(&directory, kernel, &native);
#else
    status = EFI_UNSUPPORTED;
#endif
done:
    if (payload) system->BootServices->FreePool(payload);
    // Verify that returning from the staged entry retained EFI boot services.
    UINTN size = 0, key = 0, stride = 0;
    UINT32 version = 0;
    if (system->BootServices->GetMemoryMap(&size, NULL, &key, &stride, &version) == EFI_BUFFER_TOO_SMALL)
        message("NX769J EFI loader BS_RESIDENT=1\n");
    else { status = EFI_DEVICE_ERROR; message("NX769J EFI loader BS_RESIDENT=0\n"); }
    status_line(status);
#ifdef NX_LOADER_QEMU_TEST
    message("NX769J EFI loader QEMU_DONE\n");
    system->RuntimeServices->ResetSystem(EfiResetShutdown, EFI_SUCCESS, 0, NULL);
#endif
    return status;
}

#ifdef NX_LOADER_FV
static EFI_STATUS EFIAPI resident_boot(UNIXNU_LOADER_PROTOCOL *self,
                                     CONST UNIXNU_LOADER_BOOT_REQUEST *request) {
    (void)self;
    fv_begin();
    if (!request || !request->Volume || !request->KernelPath ||
        request->KextCount || request->RamdiskSize || request->DeviceTreeSize)
        return EFI_INVALID_PARAMETER;
    EFI_STATUS status=launch(request->Volume,System);
    if (EFI_ERROR(status)) fv_error(status);
    return status;
}
static UNIXNU_LOADER_PROTOCOL protocol={UNIXNU_LOADER_REVISION,resident_boot};
static EFI_GUID loader_guid=UNIXNU_LOADER_PROTOCOL_GUID;
EFI_STATUS EFIAPI efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *system) {
#ifdef NX_LOADER_FAST_RESIDENT
    const uint64_t arrival=ticks();
    uint64_t hz;
    __asm__ volatile("mrs %0,cntfrq_el0":"=r"(hz));
#endif
    VOID *existing=NULL;
    System=system;
    if (!EFI_ERROR(system->BootServices->LocateProtocol(&loader_guid,NULL,&existing)))
        return EFI_ALREADY_STARTED;
#ifdef NX_LOADER_FAST_RESIDENT
    nx_dxe_ticks=arrival;
    nx_dxe_hz=hz;
#endif
    return system->BootServices->InstallProtocolInterface(&image,&loader_guid,
        EFI_NATIVE_INTERFACE,&protocol);
}
#else
EFI_STATUS EFIAPI efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *system) {
    return launch(image,system);
}
#endif
