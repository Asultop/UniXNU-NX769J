// SPDX-License-Identifier: BSD-2-Clause-Patent
// Expose only the pinned HyperOS4 split files, with no physical UFS producer.
#include "NxAdspRam.h"
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/BlockIo.h>
#include <Protocol/DevicePath.h>
#include <Protocol/PartitionInfo.h>
#include <Library/DevicePathLib.h>
#include "LzmaDecompressLibInternal.h"

#define ARCHIVE_SIZE 10058456U
#define RAM_SIZE (24U * SIZE_1MB)
#define SECTOR 512U
#define SECTORS (RAM_SIZE / SECTOR)

// The launcher validates both hashes before binding any file system.
STATIC CONST UINT8 mPacked[32] = {
  0xb7,0x5b,0xc8,0xcc,0x09,0xe7,0x9b,0xfc,0xd8,0x4c,0xd2,0xe9,0xbe,0xb8,0x0f,0x49,
  0x16,0xf5,0x4d,0xf4,0x50,0xfd,0x7e,0xcb,0xc3,0x5c,0x34,0x86,0xb3,0x2f,0xb5,0x2e
};
STATIC CONST UINT8 mDecoded[32] = {
  0xe4,0x9f,0xfb,0x5c,0x4d,0xc1,0xea,0x14,0x24,0x6a,0xb0,0x66,0xeb,0xf5,0x53,0x78,
  0xdc,0x2b,0x62,0x5e,0x49,0x68,0xad,0x30,0x33,0x20,0x36,0x10,0xa5,0x47,0xfc,0x0b
};
STATIC EFI_GUID mType = {0xebd0a0a2,0xb9e5,0x4433,{0x87,0xc0,0x68,0xb6,0xb7,0x26,0x99,0xc7}};
STATIC EFI_GUID mPartition = {0xdfbb1dfc,0xdcd8,0x4a68,{0x98,0x7b,0x22,0xcd,0xa6,0x64,0x12,0x79}};
STATIC EFI_PARTITION_INFO_PROTOCOL mInfo;
STATIC EFI_HANDLE mHandle;
STATIC UINT8 *mBytes;
STATIC EFI_BLOCK_IO_MEDIA mMedia = {
  .MediaId = 1, .MediaPresent = TRUE, .LogicalPartition = TRUE,
  .ReadOnly = TRUE, .BlockSize = SECTOR, .IoAlign = 1, .LastBlock = SECTORS - 1
};
#pragma pack(1)
STATIC struct {
  VENDOR_DEVICE_PATH Vendor;
  HARDDRIVE_DEVICE_PATH Disk;
  EFI_DEVICE_PATH_PROTOCOL End;
} mPath = {
  {{ HARDWARE_DEVICE_PATH, HW_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } },
   {0x99c38ab1,0xd620,0x4ae4,{0xa9,0x73,0xcb,0xfe,0x2c,0xca,0xb8,0x96}}},
  {{ MEDIA_DEVICE_PATH, MEDIA_HARDDRIVE_DP, { sizeof (HARDDRIVE_DEVICE_PATH), 0 } },
   1, 0, SECTORS, {0}, MBR_TYPE_EFI_PARTITION_TABLE_HEADER, SIGNATURE_TYPE_GUID},
  {END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {sizeof (EFI_DEVICE_PATH_PROTOCOL), 0}}
};
#pragma pack()

STATIC EFI_STATUS EFIAPI
RamRead (EFI_BLOCK_IO_PROTOCOL *Io, UINT32 Id, EFI_LBA Lba, UINTN Size, VOID *Buffer)
{
  if (!mBytes) return EFI_NO_MEDIA;
  if (Id != mMedia.MediaId) return EFI_MEDIA_CHANGED;
  if (Size % SECTOR) return EFI_BAD_BUFFER_SIZE;
  if (!Buffer || Lba >= SECTORS || Size / SECTOR > SECTORS - Lba)
    return EFI_INVALID_PARAMETER;
  CopyMem (Buffer, mBytes + Lba * SECTOR, Size);
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
RamWrite (EFI_BLOCK_IO_PROTOCOL *Io, UINT32 Id, EFI_LBA Lba, UINTN Size, VOID *Buffer)
{
  return EFI_WRITE_PROTECTED;
}

STATIC EFI_STATUS EFIAPI RamReset (EFI_BLOCK_IO_PROTOCOL *Io, BOOLEAN Extended) { return EFI_SUCCESS; }
STATIC EFI_STATUS EFIAPI RamFlush (EFI_BLOCK_IO_PROTOCOL *Io) { return EFI_SUCCESS; }
STATIC EFI_BLOCK_IO_PROTOCOL mIo = { EFI_BLOCK_IO_PROTOCOL_REVISION, &mMedia,
                                     RamReset, RamRead, RamWrite, RamFlush };

// The normal FD has only the board's startup FAT and this transient disk.
// Check BlockIo before checking SFS: the vendor can connect an unmounted
// disk itself. A third handle is never a harmless alternative source.
BOOLEAN
NxAdspRamSource (EFI_HANDLE Startup, EFI_HANDLE Volume)
{
  STATIC CONST EFI_GUID Boot = {0xbe200aa3,0x80db,0x4fe2,{0xa2,0x51,0x10,0xd1,0xa1,0x45,0x27,0xa0}};
  EFI_HANDLE *Handles = NULL;
  UINTN Count = 0;
  if (!Startup || Startup == Volume || Volume != mHandle ||
      (Volume && (!mBytes || mIo.Media != &mMedia || mIo.ReadBlocks != RamRead ||
                  mIo.WriteBlocks != RamWrite || !mMedia.LogicalPartition ||
                  mMedia.LastBlock != SECTORS - 1))) return FALSE;
  if (gBS->LocateHandleBuffer (ByProtocol, &gEfiBlockIoProtocolGuid, NULL,
                               &Count, &Handles) != EFI_SUCCESS) return FALSE;
  BOOLEAN Ok = Count == (Volume ? 2u : 1u);
  UINTN Mask = 0;
  for (UINTN I = 0; Ok && I < Count; ++I) {
    EFI_HANDLE Handle = Handles[I];
    EFI_BLOCK_IO_PROTOCOL *Io;
    EFI_DEVICE_PATH_PROTOCOL *Path;
    VOID *Marker = NULL;
    if (gBS->HandleProtocol (Handle, &gEfiBlockIoProtocolGuid, (VOID **)&Io) != EFI_SUCCESS ||
        !Io || !Io->Media || !Io->Media->MediaPresent || !Io->Media->ReadOnly ||
        Io->Media->RemovableMedia || Io->Media->BlockSize != SECTOR ||
        gBS->HandleProtocol (Handle, &gEfiDevicePathProtocolGuid, (VOID **)&Path) != EFI_SUCCESS ||
        !Path || !IsDevicePathValid (Path, sizeof mPath)) {
      Ok = FALSE;
    } else if (Handle == Startup) {
      Ok = !Io->Media->LogicalPartition && Io->Media->LastBlock == SIZE_128MB / SECTOR - 1 &&
           Path->Type == HARDWARE_DEVICE_PATH && Path->SubType == HW_VENDOR_DP &&
           DevicePathNodeLength (Path) == sizeof (VENDOR_DEVICE_PATH) &&
           !CompareMem (&((VENDOR_DEVICE_PATH *)Path)->Guid, &Boot, sizeof Boot) &&
           IsDevicePathEnd (NextDevicePathNode (Path));
      Mask |= 1;
    } else if (Handle == Volume) {
      EFI_PARTITION_INFO_PROTOCOL *Part;
      Ok = Io == &mIo && Path == &mPath.Vendor.Header &&
           mPath.Disk.Header.Type == MEDIA_DEVICE_PATH && mPath.Disk.Header.SubType == MEDIA_HARDDRIVE_DP &&
           DevicePathNodeLength (&mPath.Disk.Header) == sizeof mPath.Disk &&
           mPath.Disk.PartitionNumber == 1 && !mPath.Disk.PartitionStart &&
           mPath.Disk.PartitionSize == SECTORS &&
           mPath.Disk.MBRType == MBR_TYPE_EFI_PARTITION_TABLE_HEADER &&
           mPath.Disk.SignatureType == SIGNATURE_TYPE_GUID &&
           !CompareMem (mPath.Disk.Signature, &mPartition, sizeof mPartition) &&
           IsDevicePathEnd (&mPath.End) &&
           gBS->HandleProtocol (Handle, &mType, &Marker) == EFI_SUCCESS &&
           gBS->HandleProtocol (Handle, &gEfiPartitionInfoProtocolGuid, (VOID **)&Part) == EFI_SUCCESS &&
           Part == &mInfo && Part->Type == PARTITION_TYPE_GPT && !Part->Info.Gpt.StartingLBA &&
           Part->Info.Gpt.EndingLBA == SECTORS - 1 && Part->Info.Gpt.Attributes == BIT60 &&
           !CompareMem (&Part->Info.Gpt.UniquePartitionGUID, &mPartition, sizeof mPartition) &&
           !CompareMem (&Part->Info.Gpt.PartitionTypeGUID, &mType, sizeof mType);
      Mask |= 2;
    } else Ok = FALSE;
  }
  FreePool (Handles);
  return Ok && Mask == (Volume ? 3u : 1u);
}

STATIC EFI_STATUS
Load (EFI_FILE_PROTOCOL *Root)
{
  EFI_FILE_PROTOCOL *File;
  UINT32 Size, Temp;
  UINT8 Digest[32], Extra;
  EFI_STATUS Status = Root->Open (Root, &File, L"\\EFI\\UniXNU\\Payloads\\adsp.lzm", EFI_FILE_MODE_READ, 0);
  if (Status != EFI_SUCCESS) return Status;
  UINT8 *Data = AllocatePool (ARCHIVE_SIZE);
  if (!Data) {
    File->Close (File);
    return EFI_OUT_OF_RESOURCES;
  }
  UINTN Got = ARCHIVE_SIZE, End = 1;
  BOOLEAN Ok = File->Read (File, &Got, Data) == EFI_SUCCESS && Got == ARCHIVE_SIZE &&
               File->Read (File, &End, &Extra) == EFI_SUCCESS && !End;
  Status = File->Close (File);
  if (Status != EFI_SUCCESS || !Ok || !Sha256HashAll (Data, Got, Digest) ||
      CompareMem (Digest, mPacked, sizeof Digest) ||
      LzmaUefiDecompressGetInfo (Data, ARCHIVE_SIZE, &Size, &Temp) != RETURN_SUCCESS ||
      Size != RAM_SIZE || Temp != SIZE_64KB) {
    FreePool (Data);
    return EFI_SECURITY_VIOLATION;
  }
  VOID *Scratch = AllocatePool (Temp);
  UINT8 *Disk = AllocateZeroPool (RAM_SIZE);
  Status = EFI_OUT_OF_RESOURCES;
  if (Disk && Scratch) {
    Status = EFI_SECURITY_VIOLATION;
    if (LzmaUefiDecompress (Data, ARCHIVE_SIZE, Disk, Scratch) == RETURN_SUCCESS &&
        Sha256HashAll (Disk, RAM_SIZE, Digest) && !CompareMem (Digest, mDecoded, sizeof Digest)) {
      mBytes = Disk;
      Status = EFI_SUCCESS;
    }
  }
  if (Scratch) FreePool (Scratch);
  if (Disk && Disk != mBytes) FreePool (Disk);
  FreePool (Data);
  return Status;
}

#define NX_RAM_PROTOCOLS  &gEfiDevicePathProtocolGuid, &mPath, \
                          &gEfiBlockIoProtocolGuid, &mIo, \
                          &gEfiPartitionInfoProtocolGuid, &mInfo, &mType, NULL, NULL

EFI_STATUS
NxAdspRamClose (EFI_HANDLE Volume)
{
  if (!Volume || Volume != mHandle) return EFI_INVALID_PARAMETER;
  EFI_STATUS Status = gBS->DisconnectController (Volume, NULL, NULL);
  if (Status != EFI_SUCCESS && Status != EFI_NOT_FOUND) return Status;
  Status = gBS->UninstallMultipleProtocolInterfaces (Volume, NX_RAM_PROTOCOLS);
  if (Status != EFI_SUCCESS) return Status;
  mHandle = NULL;
  FreePool (mBytes);
  mBytes = NULL;
  return EFI_SUCCESS;
}

EFI_STATUS
NxAdspRamOpen (EFI_FILE_PROTOCOL *Root, EFI_HANDLE *Volume)
{
  if (!Volume || !Root) return EFI_INVALID_PARAMETER;
  *Volume = NULL;
  if (mHandle || mBytes) return EFI_ALREADY_STARTED;
  EFI_STATUS Status = Load (Root);
  if (Status != EFI_SUCCESS) return Status;
  mInfo.Revision = EFI_PARTITION_INFO_PROTOCOL_REVISION;
  mInfo.Type = PARTITION_TYPE_GPT;
  CopyMem (&mInfo.Info.Gpt.PartitionTypeGUID, &mType, sizeof mType);
  CopyMem (&mInfo.Info.Gpt.UniquePartitionGUID, &mPartition, sizeof mPartition);
  CopyMem (mPath.Disk.Signature, &mPartition, sizeof mPartition);
  CopyMem (mInfo.Info.Gpt.PartitionName, L"nx_adsp_ram", sizeof L"nx_adsp_ram");
  mInfo.Info.Gpt.EndingLBA = SECTORS - 1;
  mInfo.Info.Gpt.Attributes = BIT60;
  Status = gBS->InstallMultipleProtocolInterfaces (&mHandle, NX_RAM_PROTOCOLS);
  if (Status != EFI_SUCCESS) {
    FreePool (mBytes);
    mBytes = NULL;
    mHandle = NULL;
    return Status;
  }
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *Fs;
  EFI_FILE_PROTOCOL *Dir;
  Status = gBS->ConnectController (mHandle, NULL, NULL, TRUE);
  if (Status == EFI_SUCCESS)
    Status = gBS->HandleProtocol (mHandle, &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs);
  if (Status == EFI_SUCCESS) Status = Fs->OpenVolume (Fs, &Dir);
  if (Status == EFI_SUCCESS) {
    BOOLEAN Ok = Nx769jCheckAdspFiles (Dir);
    Status = Dir->Close (Dir);
    if (!Ok) Status = EFI_SECURITY_VIOLATION;
  }
  if (Status != EFI_SUCCESS) {
    EFI_STATUS Cleanup = NxAdspRamClose (mHandle);
    return Cleanup == EFI_SUCCESS ? EFI_DEVICE_ERROR : Cleanup;
  }
  *Volume = mHandle;
  return EFI_SUCCESS;
}
