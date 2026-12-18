// SPDX-License-Identifier: BSD-2-Clause-Patent
// Runtime checks for the NX769J normal FD with no UFS or AP GLINK driver.
#include "NxAdspRuntime.h"
#include "NxAdspProviders.h"
#include "NxAdspEdge.h"
#include <PiDxe.h>
#include <Guid/MemoryAllocationHob.h>
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/HobLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/FirmwareVolume2.h>
#include <Protocol/LoadedImage.h>

// Generated from the hash-pinned R24 executable records. The only changed
// module is DarwinBoot itself. No executable is added to the FV.
STATIC CONST UINT8 mImages[][16] = {
#include "NxAdspFv.inc"
};
STATIC_ASSERT (ARRAY_SIZE (mImages) == 40, "normal FD record count");

STATIC BOOLEAN
CoreMatches (EFI_LOADED_IMAGE_PROTOCOL *Image)
{
  for (EFI_HOB_GENERIC_HEADER *H = GetFirstHob (EFI_HOB_TYPE_MEMORY_ALLOCATION);
       H; H = GetNextHob (EFI_HOB_TYPE_MEMORY_ALLOCATION, GET_NEXT_HOB (H))) {
    if (H->HobLength < sizeof (EFI_HOB_MEMORY_ALLOCATION_MODULE)) continue;
    EFI_HOB_MEMORY_ALLOCATION_MODULE *M = (VOID *)H;
    if (CompareGuid (&M->MemoryAllocationHeader.Name, &gEfiHobMemoryAllocModuleGuid) &&
        !CompareMem (&M->ModuleName, mImages[0], sizeof (EFI_GUID)) &&
        M->MemoryAllocationHeader.MemoryBaseAddress == (UINTN)Image->ImageBase &&
        M->MemoryAllocationHeader.MemoryLength == Image->ImageSize) return TRUE;
  }
  return FALSE;
}

STATIC UINTN
BaseIndex (EFI_LOADED_IMAGE_PROTOCOL *Image)
{
  if (!Image || !Image->ImageBase || !Image->ImageSize) return MAX_UINTN;
  if (!Image->FilePath && !Image->ParentHandle && CoreMatches (Image)) return 0;
  EFI_DEVICE_PATH_PROTOCOL *Path = Image->FilePath;
  if (!Path || !IsDevicePathValid (Path, 1024)) return MAX_UINTN;
  while (!IsDevicePathEnd (Path)) {
    if (Path->Type == MEDIA_DEVICE_PATH && Path->SubType == MEDIA_PIWG_FW_FILE_DP &&
        DevicePathNodeLength (Path) == sizeof (MEDIA_FW_VOL_FILEPATH_DEVICE_PATH) &&
        IsDevicePathEnd (NextDevicePathNode (Path))) {
      MEDIA_FW_VOL_FILEPATH_DEVICE_PATH *File = (VOID *)Path;
      // Mu's DXE dispatcher fills in a single FV-file node for its own
      // loaded image once the matching firmware volume is enumerated.
      // Only accept that path with the original core allocation HOB.
      if (!CompareMem (&File->FvFileName, mImages[0], sizeof (EFI_GUID)))
        return Path == Image->FilePath && Image->DeviceHandle && !Image->ParentHandle &&
               CoreMatches (Image) ? 0 : MAX_UINTN;
      for (UINTN I = 1; I < ARRAY_SIZE (mImages); ++I)
        if (!CompareMem (&File->FvFileName, mImages[I], sizeof (EFI_GUID))) return I;
      return MAX_UINTN;
    }
    Path = NextDevicePathNode (Path);
  }
  return MAX_UINTN;
}

BOOLEAN
NxAdspInventory (BOOLEAN Started)
{
  STATIC CONST EFI_GUID Loader = {0x1b64af87,0x8415,0x4b57,{0x9b,0x16,0x68,0x0d,0x70,0x91,0x3b,0x9f}};
  EFI_HANDLE *Handles = NULL;
  UINTN Count = 0, Providers = 0;
  UINT64 Seen = 0;
  BOOLEAN Self = FALSE;
  if (gBS->LocateHandleBuffer (ByProtocol, &gEfiLoadedImageProtocolGuid, NULL,
                               &Count, &Handles) != EFI_SUCCESS) return FALSE;
  BOOLEAN Ok = Count && Count <= ARRAY_SIZE (mImages) + 18;
  for (UINTN I = 0; Ok && I < Count; ++I) {
    for (UINTN J = 0; J < I; ++J) {
      if (Handles[I] == Handles[J]) { Ok = FALSE; break; }
    }
    if (!Ok) break;
    EFI_LOADED_IMAGE_PROTOCOL *Image;
    if (!Handles[I] || gBS->HandleProtocol (Handles[I], &gEfiLoadedImageProtocolGuid,
                                             (VOID **)&Image) != EFI_SUCCESS || !Image) {
      Ok = FALSE;
    } else if (NxAdspProvidersOwns (Handles[I])) {
      if (!Started || Image->ParentHandle != gImageHandle) Ok = FALSE;
      ++Providers;
    } else {
      UINTN Index = BaseIndex (Image);
      if (Index == MAX_UINTN || (Seen & (1ULL << Index))) Ok = FALSE;
      else Seen |= 1ULL << Index;
      if (Handles[I] == gImageHandle && Index != 0 && Index != MAX_UINTN &&
          !CompareMem (mImages[Index], &Loader, sizeof Loader)) Self = TRUE;
    }
  }
  FreePool (Handles);
  return Ok && Self && (Seen & BIT0) && Providers == (Started ? 18u : 0u);
}

// Confirm the exact stock raw section through the same FV2 interface
// PILDxe will use, before dispatching the provider package.
BOOLEAN
NxAdspConfiguration (VOID)
{
  STATIC EFI_GUID Name = {0x21e9bdd9,0x6c3f,0x4f10,{0x84,0xa5,0xbb,0xec,0x32,0x27,0x41,0xf1}};
  STATIC CONST UINT8 Expected[32] = {
    0xa2,0x50,0xca,0xc9,0xf9,0x1b,0xaa,0x34,0x9d,0xfe,0x21,0xb3,0x60,0x2d,0x94,0xd7,
    0x8b,0xd4,0x06,0xa0,0xa9,0xd9,0xa0,0x51,0x13,0x00,0x67,0x93,0x18,0xe1,0xc5,0x53
  };
  EFI_HANDLE *Handles = NULL;
  UINTN Count = 0, Matches = 0;
  if (gBS->LocateHandleBuffer (ByProtocol, &gEfiFirmwareVolume2ProtocolGuid, NULL,
                               &Count, &Handles) != EFI_SUCCESS) return FALSE;
  BOOLEAN Ok = TRUE;
  for (UINTN I = 0; Ok && I < Count; ++I) {
    EFI_FIRMWARE_VOLUME2_PROTOCOL *Fv;
    if (gBS->HandleProtocol (Handles[I], &gEfiFirmwareVolume2ProtocolGuid, (VOID **)&Fv) != EFI_SUCCESS ||
        !Fv || !Fv->ReadSection) { Ok = FALSE; break; }
    VOID *Data = NULL;
    UINTN Bytes = 0;
    UINT32 Auth = 0;
    UINT8 Hash[32];
    EFI_STATUS Status = Fv->ReadSection (Fv, &Name, EFI_SECTION_RAW, 0, &Data, &Bytes, &Auth);
    if (Status == EFI_NOT_FOUND) continue;
    Ok = Status == EFI_SUCCESS && ++Matches == 1 && Data && Bytes == 6856 &&
         !(Auth & EFI_AUTH_STATUS_TEST_FAILED) && Sha256HashAll (Data, Bytes, Hash) &&
         !CompareMem (Hash, Expected, sizeof Hash);
    if (Data) FreePool (Data);
  }
  FreePool (Handles);
  return Ok && Matches == 1;
}

STATIC BOOLEAN
Readable (UINTN Address)
{
  UINT64 Par;
  __asm__ volatile ("at s1e1r, %1\nisb\nmrs %0, par_el1" : "=r" (Par) : "r" (Address) : "memory");
  return !(Par & 1) && !((Par ^ Address) & 0x0000fffffffff000ULL);
}

BOOLEAN
NxAdspEdgeRead (NX769J_CHARGER_BASELINE *Cold)
{
  // The page is pinned by the board memory map. Never call EFI from this
  // function. The last observation occurs after ExitBootServices returns.
  volatile UINT32 *Lock = (VOID *)(UINTN)0x01f43000;
  CONST volatile UINT32 *Smem = (VOID *)(UINTN)NX_EDGE_BASE;
  if (!Readable ((UINTN)Lock)) return FALSE;
  for (UINTN At = NX_EDGE_OFFSET; At < NX_EDGE_BYTES; At += SIZE_4KB)
    if (!Readable (NX_EDGE_BASE + At)) return FALSE;
  UINT64 Start, Hz, Now;
  __asm__ volatile ("mrs %0, cntfrq_el0\nmrs %1, cntvct_el0" : "=r" (Hz), "=r" (Start));
  if (Hz < 1000) return FALSE;
  for (UINTN I = 0; I < 65536; ++I) {
    UINT32 Owner = *Lock;
    if (Owner == 1 || Owner == MAX_UINT32) return FALSE;
    if (!Owner) {
      *Lock = 1;
      __asm__ volatile ("dsb sy" ::: "memory");
      if (*Lock == 1) {
        BOOLEAN Ok = Cold ? NxCaptureColdEdge (Smem, NX_EDGE_BYTES, Cold) :
                            NxEdgeSnapshot (Smem, NX_EDGE_BYTES, 0);
        __asm__ volatile ("dsb sy" ::: "memory");
        if (*Lock != 1) return FALSE;
        *Lock = 0;
        __asm__ volatile ("dsb sy" ::: "memory");
        UINT32 Released = *Lock;
        return Released != 1 && Released != MAX_UINT32 && Ok;
      }
    }
    __asm__ volatile ("mrs %0, cntvct_el0" : "=r" (Now));
    if (Now - Start > Hz / 500) return FALSE;
  }
  return FALSE;
}

#ifdef NX_RAIL_DIAGNOSTIC
#include "NxRailRead.h"
#endif
