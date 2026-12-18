// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jChargerEvidence.h"
#include "../Platforms/ZTE/nx769jPkg/Include/Nx769jBootLayout.h"
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/FdtLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Protocol/BlockIo.h>
#include <Protocol/PartitionInfo.h>

STATIC BOOLEAN
ValidCrc (VOID *Data, UINTN Size, UINT32 Expected)
{
  UINT32 Crc;
  return gBS->CalculateCrc32 (Data, Size, &Crc) == EFI_SUCCESS && Crc == Expected;
}

STATIC BOOLEAN
Space (UINT8 C)
{
  return C == ' ' || C == '\t' || C == '\r';
}

STATIC BOOLEAN
Match (CONST UINT8 *P, UINTN N, CONST CHAR8 *Key, UINTN Size)
{
  return N == Size && !CompareMem (P, Key, N);
}

#define MATCH(P, N, S) Match (P, N, S, sizeof (S) - 1)

// Accept only flat, newline-delimited Android assignments. Reject compound
// syntax, hidden data after NUL and duplicate identities even when identical.
STATIC BOOLEAN
AndroidIdentity (CONST UINT8 *P, UINTN N)
{
  UINT32 Seen = 0;
  while (N && !P[N - 1]) {
    --N;
  }
  while (N) {
    UINTN Len = 0;
    while (Len < N && P[Len] != '\n') {
      if ((!Space (P[Len]) && (P[Len] < 32 || P[Len] > 126)) ||
          P[Len] == ';' || P[Len] == '{' || P[Len] == '}' || P[Len] == '#') {
        return FALSE;
      }
      ++Len;
    }
    CONST UINT8 *Line = P;
    UINTN Used = Len + (Len < N);
    P += Used;
    N -= Used;
    while (Len && Space (*Line)) {
      ++Line;
      --Len;
    }
    if (!Len) {
      continue;
    }
    UINTN K = 0;
    while (K < Len && !Space (Line[K]) && Line[K] != '=') {
      ++K;
    }
    UINTN Pos = K;
    while (Pos < Len && Space (Line[Pos])) {
      ++Pos;
    }
    if (!K || Pos == Len || Line[Pos++] != '=') {
      return FALSE;
    }
    while (Pos < Len && Space (Line[Pos])) {
      ++Pos;
    }
    while (Len > Pos && Space (Line[Len - 1])) {
      --Len;
    }
    UINT32 Bit;
    if (MATCH (Line, K, "androidboot.slot_suffix")) {
      Bit = 1;
    } else if (MATCH (Line, K, "androidboot.bootdevice")) {
      Bit = 2;
    } else if (MATCH (Line, K, "androidboot.slot")) {
      Bit = 4;
    } else {
      continue;
    }
    if (Len - Pos >= 2 && Line[Pos] == '"' && Line[Len - 1] == '"') {
      ++Pos;
      --Len;
    }
    if ((Seen & Bit) || (Bit == 1 && !MATCH (Line + Pos, Len - Pos, "_a")) ||
        (Bit == 2 && !MATCH (Line + Pos, Len - Pos, "1d84000.ufshc")) ||
        (Bit == 4 && !MATCH (Line + Pos, Len - Pos, "a"))) {
      return FALSE;
    }
    Seen |= Bit;
  }
  return (Seen & 3) == 3;
}

STATIC BOOLEAN
Trailer (CONST UINT8 *Data, UINTN Bytes)
{
  if (Bytes < 20 || Bytes > SIZE_256MB) {
    return FALSE;
  }
  // Linux permits up to three bytes of alignment padding after the magic.
  for (UINTN Pad = 0; Pad <= 3 && Bytes >= 20; ++Pad, --Bytes) {
    CONST UINT8 *Tail = Data + Bytes - 20;
    if (!CompareMem (Tail + 8, "#BOOTCONFIG\n", 12)) {
      UINT32 Length, Expected;
      CopyMem (&Length, Tail, 4);
      CopyMem (&Expected, Tail + 4, 4);
      if (!Length || Length >= SIZE_32KB || Length > Bytes - 20) {
        return FALSE;
      }
      UINT32 Sum = 0;
      for (UINTN I = 1; I <= Length; ++I) {
        Sum += *(Tail - I);
      }
      return Sum == Expected && AndroidIdentity (Tail - Length, Length);
    }
    if (Data[Bytes - 1]) {
      break;
    }
  }
  return FALSE;
}

STATIC UINT64
ChosenAddress (CONST VOID *Fdt, INT32 Chosen, CONST CHAR8 *Name)
{
  INT32 Length;
  CONST UINT8 *P = FdtGetProp (Fdt, Chosen, Name, &Length);
  UINT64 Result = 0;
  if (P && (Length == 4 || Length == 8)) {
    for (INT32 I = 0; I < Length; ++I) {
      Result = (Result << 8) | P[I];
    }
  }
  return Result;
}

// Only the normal power-on layout has the entry shim's live ABL checksums.
BOOLEAN
NxAdspNormalBoot (VOID)
{
  CONST struct nx_boot_info *Info = (VOID *)(UINTN)(NX_BASE + NX_INFO);
  UINT64 Packed;
  CopyMem (&Packed, (VOID *)(UINTN)(NX_BASE + 16), sizeof Packed);
  if (Info->signature != NX_SIGNATURE ||
      (Packed != NX_FAT + NX_FAT_LARGE && Packed != NX_FAT + NX_FAT_LEGACY) ||
      Info->fdt < NX_BASE + Packed || Info->fdt >= NX_LIMIT || (Info->fdt & 7) ||
      Info->fdt_size < 40 || Info->fdt_size > SIZE_2MB || Info->fdt_size > NX_LIMIT - Info->fdt ||
      Info->initrd < NX_BASE + Packed || Info->initrd >= NX_LIMIT || (Info->initrd & 7) ||
      Info->initrd_size < 20 || Info->initrd_size > NX_LIMIT - Info->initrd ||
      (Info->initrd < Info->fdt + Info->fdt_size && Info->fdt < Info->initrd + Info->initrd_size)) {
    return FALSE;
  }
  VOID *Fdt = (VOID *)(UINTN)Info->fdt;
  VOID *Ramdisk = (VOID *)(UINTN)Info->initrd;
  if (!ValidCrc (Fdt, Info->fdt_size, Info->fdt_crc) || FdtCheckHeader (Fdt) ||
      FdtTotalSize (Fdt) != Info->fdt_size) {
    return FALSE;
  }
  INT32 Chosen = FdtPathOffset (Fdt, "/chosen");
  if (Chosen < 0 || ChosenAddress (Fdt, Chosen, "linux,initrd-start") != Info->initrd ||
      ChosenAddress (Fdt, Chosen, "linux,initrd-end") != Info->initrd + Info->initrd_size) {
    return FALSE;
  }
  // A command-line override must never change the identity seen by Android.
  INT32 Length;
  CONST UINT8 *Args = FdtGetProp (Fdt, Chosen, "bootargs", &Length);
  if (Args) {
    if (Length < 1 || Args[Length - 1]) {
      return FALSE;
    }
    for (INT32 I = 0; I < Length - 1; ++I) {
      if (!Args[I] || (Length - I >= 16 && !CompareMem (Args + I, "androidboot.slot", 16)) ||
          (Length - I >= 23 && !CompareMem (Args + I, "androidboot.bootdevice=", 23))) {
        return FALSE;
      }
    }
  }
  return ValidCrc (Ramdisk, Info->initrd_size, Info->initrd_crc) &&
         Trailer (Ramdisk, Info->initrd_size);
}

typedef struct {
  UINTN Index;
  EFI_LBA Start;
  UINTN Blocks;
  CHAR16 Name[36];
  EFI_GUID Type;
  EFI_GUID Id;
} NX_EXTENT;

STATIC CONST EFI_GUID mDisk4 = {0x16c2cd6b,0x44d5,0xb2f6,{0x0a,0xcb,0xfc,0x93,0xde,0xb0,0x7a,0x74}};
STATIC CONST EFI_GUID mDisk1 = {0x106682ef,0xe6ee,0xd242,{0xe7,0xdb,0x1c,0x61,0xef,0xd7,0xa6,0x26}};
STATIC CONST NX_EXTENT mStock = {
  0, 6, 1280, L"uefi_a",
  {0x400ffdcd,0x22e0,0x47e7,{0x9a,0x23,0xf1,0x6e,0xd9,0x38,0x23,0x88}},
  {0xabc4dbd7,0xa962,0xb99a,{0x1f,0xf2,0x14,0x05,0x76,0x39,0xb4,0xf9}}
};
STATIC CONST NX_EXTENT mModem = {
  5, 4614, 89600, L"modem_a",
  {0xebd0a0a2,0xb9e5,0x4433,{0x87,0xc0,0x68,0xb6,0xb7,0x26,0x99,0xc7}},
  {0xbdb80cf2,0x0338,0xd720,{0x00,0xb9,0x6b,0xd3,0xe7,0x84,0x6a,0xb4}}
};
STATIC CONST NX_EXTENT mConfig = {
  1, 902, 60, L"xbl_config_a",
  {0x5a325ae4,0x4276,0xb66d,{0x0a,0xdd,0x34,0x94,0xdf,0x27,0x70,0x6a}},
  {0x49607c60,0xc28b,0x1bb3,{0xaa,0xa7,0xc9,0x38,0x7b,0xf4,0xcb,0x29}}
};

STATIC BOOLEAN
CheckExtent (EFI_PARTITION_ENTRY *Table, UINTN Count, CONST NX_EXTENT *Want)
{
  EFI_GUID Unused = {0};
  for (UINTN I = 0; I < Count; ++I) {
    EFI_PARTITION_ENTRY *E = Table + I;
    BOOLEAN Name = !CompareMem (E->PartitionName, Want->Name, sizeof Want->Name);
    BOOLEAN Id = !CompareMem (&E->UniquePartitionGUID, &Want->Id, sizeof Want->Id);
    if (I == Want->Index) {
      if (!Name || !Id || CompareMem (&E->PartitionTypeGUID, &Want->Type, sizeof Want->Type) ||
          E->StartingLBA != Want->Start || E->EndingLBA != Want->Start + Want->Blocks - 1) {
        return FALSE;
      }
    } else if (Name || Id || (CompareMem (&E->PartitionTypeGUID, &Unused, sizeof Unused) &&
               (E->StartingLBA > E->EndingLBA ||
                (E->StartingLBA < Want->Start + Want->Blocks && E->EndingLBA >= Want->Start)))) {
      return FALSE;
    }
  }
  return TRUE;
}

STATIC BOOLEAN
CheckTable (EFI_PARTITION_TABLE_HEADER *H, VOID *Entries, EFI_LBA Last, BOOLEAN Backup,
            CONST EFI_GUID *Disk, UINT32 Count)
{
  UINT32 Expected = H->Header.CRC32;
  H->Header.CRC32 = 0;
  return H->Header.Signature == EFI_PTAB_HEADER_ID && H->Header.Revision == 0x10000 &&
         H->Header.HeaderSize == 92 && !H->Header.Reserved && ValidCrc (H, 92, Expected) &&
         H->MyLBA == (Backup ? Last : 1) && H->AlternateLBA == (Backup ? 1 : Last) &&
         H->PartitionEntryLBA == (Backup ? Last - 4 : 2) &&
         H->FirstUsableLBA == 6 && H->LastUsableLBA == Last - 5 &&
         !CompareMem (&H->DiskGUID, Disk, sizeof *Disk) && H->NumberOfPartitionEntries == Count &&
         H->SizeOfPartitionEntry == sizeof (EFI_PARTITION_ENTRY) &&
         ValidCrc (Entries, Count * sizeof (EFI_PARTITION_ENTRY), H->PartitionEntryArrayCRC32);
}

STATIC BOOLEAN
ChildPath (EFI_HANDLE Parent, EFI_HANDLE Child)
{
  EFI_DEVICE_PATH_PROTOCOL *P, *C;
  if (gBS->HandleProtocol (Parent, &gEfiDevicePathProtocolGuid, (VOID **)&P) != EFI_SUCCESS ||
      gBS->HandleProtocol (Child, &gEfiDevicePathProtocolGuid, (VOID **)&C) != EFI_SUCCESS) {
    return FALSE;
  }
  UINTN Length = GetDevicePathSize (P);
  if (Length <= END_DEVICE_PATH_LENGTH || Length > SIZE_4KB ||
      GetDevicePathSize (C) != Length + sizeof (HARDDRIVE_DEVICE_PATH) ||
      CompareMem (P, C, Length - END_DEVICE_PATH_LENGTH)) {
    return FALSE;
  }
  HARDDRIVE_DEVICE_PATH *Hd = (VOID *)((UINT8 *)C + Length - END_DEVICE_PATH_LENGTH);
  return Hd->Header.Type == MEDIA_DEVICE_PATH && Hd->Header.SubType == MEDIA_HARDDRIVE_DP &&
         Hd->Header.Length[0] == sizeof *Hd && Hd->Header.Length[1] == 0 &&
         Hd->PartitionNumber == mModem.Index + 1 && Hd->PartitionStart == mModem.Start &&
         Hd->PartitionSize == mModem.Blocks && Hd->MBRType == MBR_TYPE_EFI_PARTITION_TABLE_HEADER &&
         Hd->SignatureType == SIGNATURE_TYPE_GUID &&
         !CompareMem (Hd->Signature, &mModem.Id, sizeof mModem.Id);
}

STATIC BOOLEAN
ReadRelease (EFI_HANDLE Parent, EFI_HANDLE Modem, UINT8 *Buffer, UINT8 *Digest)
{
  EFI_BLOCK_IO_PROTOCOL *Io;
  if (gBS->HandleProtocol (Parent, &gEfiBlockIoProtocolGuid, (VOID **)&Io) != EFI_SUCCESS ||
      !Io || !Io->ReadBlocks || !Io->Media) {
    return FALSE;
  }
  EFI_BLOCK_IO_MEDIA *M = Io->Media;
  EFI_LBA Last = M->LastBlock;
  UINT32 Id = M->MediaId;
  UINT32 Count = Modem ? 96 : 32;
  CONST EFI_GUID *Disk = Modem ? &mDisk4 : &mDisk1;
  CONST NX_EXTENT *Image = Modem ? &mStock : &mConfig;
  EFI_PARTITION_ENTRY *Entries = (VOID *)(Buffer + SIZE_4KB);
  UINT8 *Copy = Buffer + 5 * SIZE_4KB;
  if (!M->MediaPresent || M->LogicalPartition || M->RemovableMedia || M->BlockSize != SIZE_4KB ||
      M->IoAlign > SIZE_4KB || (M->IoAlign && (M->IoAlign & (M->IoAlign - 1))) ||
      Last < (Modem ? mModem.Start + mModem.Blocks : Image->Start + Image->Blocks) + 4 ||
      Last >= MAX_UINT64 / SIZE_4KB ||
      Io->ReadBlocks (Io, Id, 1, 5 * SIZE_4KB, Buffer) != EFI_SUCCESS ||
      Io->ReadBlocks (Io, Id, Last - 4, 5 * SIZE_4KB, Copy) != EFI_SUCCESS ||
      !CheckTable ((VOID *)Buffer, Entries, Last, FALSE, Disk, Count) ||
      !CheckTable ((VOID *)(Copy + 4 * SIZE_4KB), Copy, Last, TRUE, Disk, Count) ||
      CompareMem (Entries, Copy, Count * sizeof *Entries) ||
      !CheckExtent (Entries, Count, Image)) {
    return FALSE;
  }
  if (Modem) {
    EFI_PARTITION_INFO_PROTOCOL *Part;
    if (!CheckExtent (Entries, Count, &mModem) || !ChildPath (Parent, Modem) ||
        gBS->HandleProtocol (Modem, &gEfiPartitionInfoProtocolGuid, (VOID **)&Part) != EFI_SUCCESS ||
        Part->Type != PARTITION_TYPE_GPT ||
        CompareMem (&Part->Info.Gpt, Entries + mModem.Index, sizeof *Entries)) {
      return FALSE;
    }
  }
  VOID *Hash = Buffer + SIZE_64KB;
  if (!Sha256Init (Hash)) {
    return FALSE;
  }
  for (UINTN At = 0; At < Image->Blocks; At += 16) {
    UINTN Bytes = MIN (Image->Blocks - At, 16) * SIZE_4KB;
    if (Io->ReadBlocks (Io, Id, Image->Start + At, Bytes, Buffer) != EFI_SUCCESS ||
        !Sha256Update (Hash, Buffer, Bytes)) {
      return FALSE;
    }
  }
  return Io->Media == M && M->MediaId == Id && M->MediaPresent && Sha256Final (Hash, Digest);
}

EFI_STATUS
Nx769jCollectChargerEvidence (CONST NX769J_CHARGER_MEDIA *Media, NX769J_CHARGER_BOOT *Boot)
{
  if (!Boot) {
    return EFI_INVALID_PARAMETER;
  }
  Boot->Modem = NULL;
  ZeroMem (Boot->AblSlotSuffix, sizeof Boot->AblSlotSuffix);
  ZeroMem (Boot->StockUefiSha256, 32);
  ZeroMem (Boot->XblConfigSha256, 32);
  if (!Media || !Media->Lun1 || !Media->Lun4 || !Media->Modem ||
      Media->Lun1 == Media->Lun4 || Media->Modem == Media->Lun1 || Media->Modem == Media->Lun4 ||
      !Boot->XnuAfterBds || !Boot->ExclusiveUfsHandoff || !Boot->AuditedPilDrivers ||
      EfiGetCurrentTpl () != TPL_APPLICATION || !NxAdspNormalBoot ()) {
    return EFI_ACCESS_DENIED;
  }
  UINTN Size = Sha256GetContextSize ();
  if (!Size || Size > SIZE_4KB) {
    return EFI_UNSUPPORTED;
  }
  UINT8 *Buffer = AllocatePages (17);
  if (!Buffer) {
    return EFI_OUT_OF_RESOURCES;
  }
  UINT8 Uefi[32], Xbl[32];
  BOOLEAN Ok = ReadRelease (Media->Lun4, Media->Modem, Buffer, Uefi) &&
               ReadRelease (Media->Lun1, NULL, Buffer, Xbl);
  FreePages (Buffer, 17);
  if (!Ok || !Nx769jChargerReleaseMatches (Uefi, Xbl)) {
    return EFI_SECURITY_VIOLATION;
  }
  Boot->Modem = Media->Modem;
  CopyMem (Boot->AblSlotSuffix, "_a", 3);
  CopyMem (Boot->StockUefiSha256, Uefi, 32);
  CopyMem (Boot->XblConfigSha256, Xbl, 32);
  return EFI_SUCCESS;
}
