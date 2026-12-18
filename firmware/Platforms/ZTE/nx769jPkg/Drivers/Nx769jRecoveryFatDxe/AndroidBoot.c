/** Same-session Linux Image handoff for the normal NX769J boot image.
    SPDX-License-Identifier: BSD-2-Clause-Patent **/
#include <Uefi.h>
#include <Protocol/Cpu.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Library/FdtLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiRuntimeServicesTableLib.h>
#include "../../Include/Nx769jBootLayout.h"
#include "../../Include/Nx769jAndroidBoot.h"

extern UINT8 NxTrampoline[], NxTrampolineEnd[];
extern VOID EFIAPI NxAndroidExitMark(VOID);
STATIC EFI_GUID mBootGuid = NX_ANDROID_BOOT_GUID;
STATIC struct nx_boot_info *mInfo = (VOID *)(UINTN)(NX_BASE + NX_INFO);


typedef VOID (EFIAPI *LINUX_JUMP)(UINTN Fdt, UINTN Kernel, VOID *Header, UINT64 EntrySctlr);

STATIC BOOLEAN InTail(UINT64 Base, UINT64 Length, UINT64 End)
{
  return Base >= End && Base < NX_LIMIT && Length && Length <= NX_LIMIT - Base;
}

STATIC BOOLEAN OutsideKernelWindow(UINTN Base, UINTN Bytes)
{
  return Bytes && (Base >= NX_LIMIT || (Base <= NX_BASE && Bytes <= NX_BASE - Base));
}

STATIC UINTN CurrentEl(VOID)
{
  UINTN El;
  __asm__ volatile ("mrs %0, CurrentEL" : "=r" (El));
  return El;
}

STATIC BOOLEAN IdentityMapped(UINTN Address)
{
  UINTN Par;
  if (CurrentEl() == 8) {
    __asm__ volatile ("at s1e2r, %1\nisb\nmrs %0, par_el1" : "=r" (Par) : "r" (Address) : "memory");
  } else {
    __asm__ volatile ("at s1e1r, %1\nisb\nmrs %0, par_el1" : "=r" (Par) : "r" (Address) : "memory");
  }
  return !(Par & 1) && ((Par ^ Address) & 0x0000fffffffff000ULL) == 0;
}

STATIC BOOLEAN InputCrc(UINT32 *Kernel, UINT32 *Fdt, UINT32 *Initrd)
{
  return !EFI_ERROR(gBS->CalculateCrc32((VOID *)(UINTN)NX_BASE, mInfo->file_size, Kernel)) &&
    !EFI_ERROR(gBS->CalculateCrc32((VOID *)(UINTN)mInfo->fdt, mInfo->fdt_size, Fdt)) &&
    !EFI_ERROR(gBS->CalculateCrc32((VOID *)(UINTN)mInfo->initrd, mInfo->initrd_size, Initrd));
}

STATIC EFI_STATUS EFIAPI BootAndroid(EFI_HANDLE ImageHandle)
{
  EFI_STATUS Status;
  EFI_PHYSICAL_ADDRESS Page = 0;
  EFI_MEMORY_DESCRIPTOR *Map = NULL;
  UINTN Capacity = 0, Size = 0, Key, DescSize, Sp;
  UINTN CodeSize = (UINTN)NxTrampolineEnd - (UINTN)NxTrampoline;
  UINT32 Version, Kernel, Fdt, Initrd;
  if (!InputCrc(&Kernel, &Fdt, &Initrd) || Kernel != mInfo->kernel_crc || Fdt != mInfo->fdt_crc || Initrd != mInfo->initrd_crc)
    return EFI_CRC_ERROR;
  if (CurrentEl() != mInfo->entry_el || CodeSize == 0 || CodeSize > EFI_PAGE_SIZE) return EFI_UNSUPPORTED;
  Status = gBS->AllocatePages(AllocateAnyPages, EfiLoaderCode, 1, &Page);
  if (EFI_ERROR(Status)) return Status;
  __asm__ volatile ("mov %0, sp" : "=r" (Sp));
  if (!OutsideKernelWindow(Page, EFI_PAGE_SIZE) || !OutsideKernelWindow(Sp, 1) || !IdentityMapped(Page)) {
    Status = EFI_UNSUPPORTED;
    goto Failed;
  }
  // CpuDxe can source LoaderCode from the NX769J execute-never DXE heap.
  EFI_CPU_ARCH_PROTOCOL *Cpu;
  Status = gBS->LocateProtocol(&gEfiCpuArchProtocolGuid, NULL, (VOID **)&Cpu);
  if (EFI_ERROR(Status)) goto Failed;
  Status = Cpu->SetMemoryAttributes(Cpu, Page, EFI_PAGE_SIZE, EFI_MEMORY_WB);
  if (EFI_ERROR(Status)) goto Failed;
  CopyMem((VOID *)(UINTN)Page, NxTrampoline, CodeSize);
  InvalidateInstructionCacheRange((VOID *)(UINTN)Page, CodeSize);
  WriteBackDataCacheRange((VOID *)(UINTN)NX_BASE, mInfo->file_size);
  WriteBackDataCacheRange((VOID *)(UINTN)mInfo->fdt, mInfo->fdt_size);
  WriteBackDataCacheRange((VOID *)(UINTN)mInfo->initrd, mInfo->initrd_size);
  UINTN OriginalFdt = mInfo->fdt;
  UINT64 OriginalSctlr = mInfo->entry_sctlr;
  VOID *Header = mInfo->linux_header;
  Status = gBS->GetMemoryMap(&Size, NULL, &Key, &DescSize, &Version);
  if (Status != EFI_BUFFER_TOO_SMALL || !DescSize || Size > MAX_UINTN - 2*EFI_PAGE_SIZE) {
    Status = EFI_DEVICE_ERROR;
    goto Failed;
  }
  Capacity = Size + 2*EFI_PAGE_SIZE;
  Status = gBS->AllocatePool(EfiLoaderData, Capacity, (VOID **)&Map);
  if (EFI_ERROR(Status)) goto Failed;
  if (!OutsideKernelWindow((UINTN)Map, Capacity)) { Status = EFI_UNSUPPORTED; goto Failed; }
  Size = Capacity;
  Status = gBS->GetMemoryMap(&Size, Map, &Key, &DescSize, &Version);
  if (EFI_ERROR(Status)) goto Failed;
  for (UINTN Attempt = 0; Attempt < 3; ++Attempt) {
    Status = gBS->ExitBootServices(ImageHandle, Key);
    if (Status == EFI_SUCCESS) {
      NxAndroidExitMark();
      // Publish the saved header and detached instructions to physical memory
      // before the trampoline restores the cache state supplied by ABL.
      WriteBackDataCacheRange(Header, sizeof(mInfo->linux_header));
      WriteBackDataCacheRange((VOID *)(UINTN)Page, CodeSize);
      ((LINUX_JUMP)(UINTN)Page)(OriginalFdt, NX_BASE, Header, OriginalSctlr);
      break;
    }
    if (Status != EFI_INVALID_PARAMETER) break;
    Size = Capacity;
    Status = gBS->GetMemoryMap(&Size, Map, &Key, &DescSize, &Version);
    if (EFI_ERROR(Status)) break;
  }
  CpuDeadLoop();
  return EFI_ABORTED;
Failed:
  if (Map) gBS->FreePool(Map);
  gBS->FreePages(Page, 1);
  return Status;
}

#include "RecoveryInitrd.h"

STATIC BOOLEAN
NxBoardEl (VOID)
{
  UINT64 Midr;
  __asm__ volatile ("mrs %0, midr_el1" : "=r" (Midr));
  Midr &= 0xff00fff0ULL;
  return CurrentEl() == 4 &&
    (Midr == 0x4100d800 || Midr == 0x4100d810 || Midr == 0x4100d820);
}

STATIC EFI_STATUS EFIAPI RequestRecovery(EFI_HANDLE ImageHandle)
{
  if (!NxBoardEl()) return EFI_UNSUPPORTED;
  if (!NxRecoveryReason((volatile UINT32 *)(UINTN)0xc400000,
                        (volatile UINT32 *)(UINTN)0xc42d000,
                        (volatile UINT32 *)(UINTN)0xc440000,
                        (volatile UINT32 *)(UINTN)0xc500000)) return EFI_DEVICE_ERROR;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI RequestAndroid(EFI_HANDLE ImageHandle)
{
  if (!NxBoardEl()) return EFI_UNSUPPORTED;
  if (!NxAndroidReason((volatile UINT32 *)(UINTN)0xc400000,
                       (volatile UINT32 *)(UINTN)0xc42d000,
                       (volatile UINT32 *)(UINTN)0xc440000,
                       (volatile UINT32 *)(UINTN)0xc500000)) return EFI_DEVICE_ERROR;
  gRT->ResetSystem (EfiResetCold, EFI_SUCCESS, 0, NULL);
  return EFI_DEVICE_ERROR;
}

STATIC NX_ANDROID_BOOT_PROTOCOL mAndroid = { BootAndroid };
STATIC NX_ANDROID_BOOT_PROTOCOL mRequest = { RequestRecovery };
STATIC NX_ANDROID_BOOT_PROTOCOL mRestartAndroid = { RequestAndroid };
STATIC EFI_GUID mRecoveryGuid = NX_RECOVERY_BOOT_GUID;
STATIC EFI_GUID mRamdiskGuid = NX_RECOVERY_RAMDISK_GUID;

EFI_STATUS NxPublishNormalBoot(EFI_HANDLE *Handle, CONST VOID *Fdt, CONST UINT8 **Fat, UINTN *FatBytes)
{
  UINT64 Runtime = ReadUnaligned64((UINT64 *)(mInfo->linux_header + 16));
  UINT64 Packed = ReadUnaligned64((CONST UINT64 *)(UINTN)(NX_BASE + 16));
  CONST UINT8 *Volume = (CONST UINT8 *)(UINTN)(NX_BASE + NX_FAT);
  if (!nx_valid_fat(Volume, Packed - NX_FAT) ||
      (Packed - NX_FAT == NX_FAT_LARGE && CompareMem(mInfo->fat_tag, NX_FAT_TAG, sizeof(mInfo->fat_tag))))
    return EFI_COMPROMISED_DATA;
  if (mInfo->signature != NX_SIGNATURE || mInfo->fdt != (UINTN)Fdt ||
      !InTail(mInfo->fdt, mInfo->fdt_size, NX_BASE + Packed) || mInfo->fdt_size != FdtTotalSize(Fdt) ||
      !InTail(mInfo->initrd, mInfo->initrd_size, NX_BASE + Packed) || mInfo->file_size < 64 ||
      mInfo->file_size > Runtime || Runtime > NX_INFO ||
      CompareMem(mInfo->linux_header + 56, "ARM\x64", 4)) return EFI_COMPROMISED_DATA;
  *Fat = Volume;
  *FatBytes = Packed - NX_FAT;
  if (NxRecoveryPresent((CONST UINT8 *)(UINTN)mInfo->initrd, mInfo->initrd_size)) {
    // Android leaves TWRP by resetting. TWRP alone receives the live handoff.
    return gBS->InstallMultipleProtocolInterfaces(Handle, &mBootGuid, &mRestartAndroid,
              &mRamdiskGuid, &mAndroid, NULL);
  }
  return gBS->InstallMultipleProtocolInterfaces(Handle, &mBootGuid, &mAndroid,
            &mRecoveryGuid, &mRequest, NULL);
}
