/** Publish the normal boot RAM volume or the framed recovery FAT.
    SPDX-License-Identifier: BSD-2-Clause-Patent
**/
#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DebugLib.h>
#include <Library/FdtLib.h>
#include <Library/HobLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/BlockIo.h>
#include <Protocol/DevicePath.h>

#define SECTOR_SIZE  512U
#ifndef NX_NORMAL_BOOT
#define FAT_SIZE     (64U * 1024U * 1024U)
#define FRAME_SIZE   32U
#endif

STATIC CONST EFI_GUID mEntryArg = { 0xdaee82e6, 0x8090, 0x4e72, { 0xbf, 0xb9, 0x78, 0xc1, 0x3c, 0xd4, 0xe3, 0x59 } };
STATIC CONST UINT8 *mFat;
STATIC EFI_BLOCK_IO_MEDIA mMedia = {
  .MediaId = 1, .MediaPresent = TRUE, .ReadOnly = TRUE, .BlockSize = SECTOR_SIZE,
  .IoAlign = 1
};
#pragma pack(1)
STATIC struct {
  VENDOR_DEVICE_PATH Vendor;
  EFI_DEVICE_PATH_PROTOCOL End;
} mPath = {
  {{ HARDWARE_DEVICE_PATH, HW_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } },
   { 0xbe200aa3, 0x80db, 0x4fe2, { 0xa2, 0x51, 0x10, 0xd1, 0xa1, 0x45, 0x27, 0xa0 } }},
  { END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, { sizeof (EFI_DEVICE_PATH_PROTOCOL), 0 } }
};
#pragma pack()

STATIC EFI_STATUS EFIAPI
Reset (EFI_BLOCK_IO_PROTOCOL *This, BOOLEAN ExtendedVerification)
{
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Read (EFI_BLOCK_IO_PROTOCOL *This, UINT32 MediaId, EFI_LBA Lba, UINTN Size, VOID *Buffer)
{
  if (MediaId != mMedia.MediaId) { return EFI_MEDIA_CHANGED; }
  if (Size % SECTOR_SIZE != 0) { return EFI_BAD_BUFFER_SIZE; }
  if (Buffer == NULL || Lba > mMedia.LastBlock || Size / SECTOR_SIZE > mMedia.LastBlock - Lba + 1) {
    return EFI_INVALID_PARAMETER;
  }
  CopyMem (Buffer, mFat + Lba * SECTOR_SIZE, Size);
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Write (EFI_BLOCK_IO_PROTOCOL *This, UINT32 MediaId, EFI_LBA Lba, UINTN Size, VOID *Buffer)
{
  return EFI_WRITE_PROTECTED;
}

STATIC EFI_STATUS EFIAPI
Flush (EFI_BLOCK_IO_PROTOCOL *This)
{
  return EFI_SUCCESS;
}

STATIC EFI_BLOCK_IO_PROTOCOL mBlockIo = { EFI_BLOCK_IO_PROTOCOL_REVISION, &mMedia, Reset, Read, Write, Flush };

#ifdef NX_NORMAL_BOOT
EFI_STATUS NxPublishNormalBoot(EFI_HANDLE *Handle, CONST VOID *Fdt, CONST UINT8 **Fat, UINTN *FatBytes);
#else
STATIC UINT64
InitrdAddress (CONST VOID *Fdt, INT32 Chosen, CONST CHAR8 *Name)
{
  INT32 Len;
  CONST VOID *Prop = FdtGetProp (Fdt, Chosen, Name, &Len);
  if (Prop == NULL) { return 0; }
  if (Len == 8) { return Fdt64ToCpu (ReadUnaligned64 (Prop)); }
  if (Len == 4) { return Fdt32ToCpu (ReadUnaligned32 (Prop)); }
  return 0;
}

#endif

EFI_STATUS EFIAPI
RecoveryFatEntry (EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable)
{
  EFI_HOB_GUID_TYPE *Hob = GetFirstGuidHob (&mEntryArg);
  CONST VOID *Fdt;
  EFI_HANDLE Handle = NULL;
#ifndef NX_NORMAL_BOOT
  CONST UINT8 *Cursor, *Last;
  UINT64 Start, End;
  INT32 Chosen;
  STATIC CONST CHAR8 Magic[] = "NX769J-REC-FAT01";
#endif

  if (Hob == NULL || GET_GUID_HOB_DATA_SIZE (Hob) < sizeof (UINT64)) { return EFI_NOT_FOUND; }
  Fdt = (VOID *)(UINTN)ReadUnaligned64 (GET_GUID_HOB_DATA (Hob));
  if (Fdt == NULL || ((UINTN)Fdt & 3) != 0 || FdtCheckHeader (Fdt) != 0) { return EFI_NOT_FOUND; }
#ifdef NX_NORMAL_BOOT
  UINTN FatBytes;
  EFI_STATUS Status = NxPublishNormalBoot(&Handle, Fdt, &mFat, &FatBytes);
  if (EFI_ERROR(Status)) return Status;
  mMedia.LastBlock = FatBytes / SECTOR_SIZE - 1;
  return gBS->InstallMultipleProtocolInterfaces (&Handle, &gEfiBlockIoProtocolGuid, &mBlockIo,
               &gEfiDevicePathProtocolGuid, &mPath, NULL);
#else
  Chosen = FdtPathOffset (Fdt, "/chosen");
  if (Chosen < 0) { return EFI_NOT_FOUND; }
  Start = InitrdAddress (Fdt, Chosen, "linux,initrd-start");
  End = InitrdAddress (Fdt, Chosen, "linux,initrd-end");
  if (Start == 0 || End <= Start || End - Start < FRAME_SIZE + FAT_SIZE || End - Start > SIZE_256MB) {
    return EFI_NOT_FOUND;
  }
  // Vendor and generic ramdisks can precede or follow the recovery member.
  Cursor = (CONST UINT8 *)(UINTN)Start;
  Last = (CONST UINT8 *)(UINTN)(End - FRAME_SIZE - FAT_SIZE);
  while (Cursor <= Last) {
    Cursor = ScanMem8 (Cursor, (UINTN)(Last - Cursor) + 1, Magic[0]);
    if (Cursor == NULL) { break; }
    if (CompareMem (Cursor, Magic, sizeof (Magic) - 1) == 0 &&
        ReadUnaligned64 ((CONST UINT64 *)(Cursor + 16)) == FAT_SIZE &&
        ReadUnaligned64 ((CONST UINT64 *)(Cursor + 24)) == 0 &&
        ReadUnaligned16 ((CONST UINT16 *)(Cursor + FRAME_SIZE + 11)) == SECTOR_SIZE &&
        Cursor[FRAME_SIZE + 510] == 0x55 && Cursor[FRAME_SIZE + 511] == 0xaa) {
      mFat = Cursor + FRAME_SIZE;
      mMedia.LastBlock = FAT_SIZE / SECTOR_SIZE - 1;
      DEBUG ((DEBUG_INFO, "NX769J recovery FAT at %p\n", mFat));
      return gBS->InstallMultipleProtocolInterfaces (&Handle, &gEfiBlockIoProtocolGuid, &mBlockIo,
                   &gEfiDevicePathProtocolGuid, &mPath, NULL);
    }
    Cursor++;
  }
  DEBUG ((DEBUG_ERROR, "NX769J recovery FAT absent from initrd\n"));
  return EFI_NOT_FOUND;
#endif
}
