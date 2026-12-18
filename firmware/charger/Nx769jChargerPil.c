#include "Nx769jChargerPil.h"
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Protocol/BlockIo.h>
#include <Protocol/PartitionInfo.h>
#include <Protocol/SimpleFileSystem.h>

typedef struct {
  UINT64 Revision;
  EFI_STATUS (EFIAPI *ProcessPilImageExt)(CONST CHAR16 *Name);
} NX_PIL;

STATIC EFI_GUID mPilGuid = {0x1f4f1da3, 0x4d8d, 0x4894, {0xba,0x2a,0x13,0xd3,0x20,0x7f,0x97,0x39}};
STATIC EFI_GUID mModemGuid = {0xbdb80cf2, 0x0338, 0xd720, {0x00,0xb9,0x6b,0xd3,0xe7,0x84,0x6a,0xb4}};
STATIC EFI_GUID mModemType = {0xebd0a0a2, 0xb9e5, 0x4433, {0x87,0xc0,0x68,0xb6,0xb7,0x26,0x99,0xc7}};
STATIC CONST CHAR16 mName[36] = L"modem_a";
STATIC BOOLEAN mSubmitted;

// HyperOS4 prepare_pil.py package() and check_split(), in file index order.
// Zero-length program segments have no corresponding FAT file.
STATIC CONST UINT8 mUefi[32] = {0x86, 0x2c, 0x3c, 0x1a, 0xf2, 0xa1, 0x93, 0x64, 0x21, 0x3d, 0x11, 0x07, 0x0e, 0xe7, 0x2b, 0x37, 0x1e, 0x55, 0xd2, 0xf2, 0xd5, 0xc0, 0x73, 0x85, 0x95, 0x99, 0x27, 0x3a, 0x19, 0x00, 0xe8, 0x04};
STATIC CONST UINT8 mXbl[32] = {0x77, 0x72, 0x70, 0xa7, 0xd6, 0xf4, 0xbb, 0x3f, 0x22, 0xab, 0xf1, 0x39, 0xba, 0x6e, 0x8d, 0xdb, 0xb2, 0x62, 0x9e, 0x76, 0xf7, 0xa2, 0x27, 0xbf, 0x4e, 0xd7, 0xcd, 0xf7, 0xa1, 0x50, 0xa9, 0xa4};
STATIC CONST UINT32 mDtbSizes[] = {148, 56464, 3896};
STATIC CONST UINT32 mImageSizes[] = {
  1876, 21032, 65996, 86952, 28116, 51280, 811008, 240, 9700, 2782372,
  302292, 2144, 32124, 6392, 234056, 145184, 167936, 2702948, 40284, 272,
  400765, 82, 32768, 2489912, 2686980, 0, 2896, 43232, 36296, 382684,
  147245, 160732, 8412, 106073, 17740, 12000, 14320, 54032, 8648, 54092,
  53248, 6618404, 286728, 20, 112472, 30108, 29224, 354004, 11036, 23648,
  356352, 80855, 966656, 53248, 1105824, 0, 6488
};
STATIC CONST UINT8 mDtbMdt[32] = {0x29, 0x14, 0x6f, 0xc0, 0xea, 0xcb, 0xa1, 0xb5, 0x98, 0x54, 0x61, 0xa2, 0xe9, 0xde, 0xb5, 0x5a, 0x89, 0xe1, 0x7c, 0xbf, 0xbe, 0xe7, 0xd7, 0x57, 0x71, 0x9f, 0xca, 0x4e, 0x9b, 0xbf, 0xdd, 0x99};
STATIC CONST UINT8 mDtbSplit[32] = {0xe6, 0xdd, 0x71, 0xeb, 0xff, 0x52, 0x63, 0x7d, 0xc5, 0x54, 0xd9, 0xbc, 0x96, 0x68, 0xa7, 0x37, 0x09, 0x27, 0xe5, 0x14, 0x62, 0x00, 0x4f, 0xaf, 0x50, 0x85, 0x46, 0x72, 0xa2, 0x4b, 0xee, 0x29};
STATIC CONST UINT8 mImageMdt[32] = {0xf6, 0x10, 0x02, 0x69, 0xd8, 0x99, 0xd4, 0x2e, 0x18, 0x68, 0xd4, 0x26, 0x32, 0x80, 0x03, 0xde, 0x87, 0x8c, 0x0d, 0x87, 0x04, 0x74, 0x7f, 0xe3, 0xd6, 0xf4, 0x46, 0xdd, 0x1e, 0xb2, 0xf9, 0x44};
STATIC CONST UINT8 mImageSplit[32] = {0xb8, 0x40, 0x1f, 0xff, 0x55, 0x82, 0xd8, 0xa3, 0xa6, 0x61, 0x45, 0xd7, 0x72, 0x69, 0x52, 0x20, 0xab, 0xca, 0x89, 0x7d, 0xdf, 0xb0, 0x0d, 0x04, 0xfb, 0x66, 0x0d, 0xb4, 0x40, 0x54, 0x8e, 0x2d};

#define CHUNK 65536

STATIC BOOLEAN
HashFile (EFI_FILE_PROTOCOL *Root, CHAR16 *Name, UINTN Size, VOID *Hash, VOID *Buffer)
{
  EFI_FILE_PROTOCOL *File;
  BOOLEAN Ok = TRUE;
  if (Root->Open (Root, &File, Name, EFI_FILE_MODE_READ, 0) != EFI_SUCCESS) {
    return FALSE;
  }
  while (Size != 0) {
    UINTN Want = MIN (CHUNK, Size);
    UINTN Got = Want;
    if (File->Read (File, &Got, Buffer) != EFI_SUCCESS || Got != Want ||
        !Sha256Update (Hash, Buffer, Got)) {
      Ok = FALSE;
      break;
    }
    Size -= Got;
  }
  UINTN Extra = 1;
  Ok = Ok && File->Read (File, &Extra, Buffer) == EFI_SUCCESS && Extra == 0;
  return File->Close (File) == EFI_SUCCESS && Ok;
}

STATIC BOOLEAN
CheckSet (EFI_FILE_PROTOCOL *Root, CHAR16 *Name, UINTN Dot, CONST UINT32 *Sizes,
          UINTN Count, CONST UINT8 *Mdt, CONST UINT8 *Split, VOID *Hash, VOID *Buffer)
{
  UINT8 Digest[32];
  if (!Sha256Init (Hash) ||
      !HashFile (Root, Name, Sizes[0] + Sizes[Count - 1], Hash, Buffer) ||
      !Sha256Final (Hash, Digest) || CompareMem (Digest, Mdt, sizeof Digest) ||
      !Sha256Init (Hash)) {
    return FALSE;
  }
  Name[Dot + 1] = L'b';
  for (UINTN I = 0; I < Count; ++I) {
    Name[Dot + 2] = (CHAR16)(L'0' + I / 10);
    Name[Dot + 3] = (CHAR16)(L'0' + I % 10);
    if (Sizes[I] && !HashFile (Root, Name, Sizes[I], Hash, Buffer)) {
      return FALSE;
    }
  }
  return Sha256Final (Hash, Digest) && !CompareMem (Digest, Split, sizeof Digest);
}

BOOLEAN
Nx769jCheckAdspFiles (EFI_FILE_PROTOCOL *Root)
{
  CHAR16 Dtb[] = L"\\image\\adsp_dtb.mdt";
  CHAR16 Image[] = L"\\image\\adsp.mdt";
  UINTN Size = Sha256GetContextSize ();
  if (!Size || Size > CHUNK) {
    return FALSE;
  }
  UINT8 *Buffer = AllocatePool (CHUNK + Size);
  if (!Buffer) {
    return FALSE;
  }
  VOID *Hash = Buffer + CHUNK;
  BOOLEAN Ok = CheckSet (Root, Dtb, 15, mDtbSizes, ARRAY_SIZE (mDtbSizes),
                         mDtbMdt, mDtbSplit, Hash, Buffer) &&
               CheckSet (Root, Image, 11, mImageSizes, ARRAY_SIZE (mImageSizes),
                         mImageMdt, mImageSplit, Hash, Buffer);
  FreePool (Buffer);
  return Ok;
}

STATIC BOOLEAN
ModemA (EFI_HANDLE Handle)
{
  EFI_PARTITION_INFO_PROTOCOL *Part;
  EFI_BLOCK_IO_PROTOCOL *Io;
  if (gBS->HandleProtocol (Handle, &gEfiPartitionInfoProtocolGuid, (VOID **)&Part) != EFI_SUCCESS ||
      Part->Type != PARTITION_TYPE_GPT ||
      gBS->HandleProtocol (Handle, &gEfiBlockIoProtocolGuid, (VOID **)&Io) != EFI_SUCCESS ||
      !Io->Media) {
    return FALSE;
  }
  EFI_PARTITION_ENTRY *Gpt = &Part->Info.Gpt;
  EFI_BLOCK_IO_MEDIA *Media = Io->Media;
  return !CompareMem (Gpt->PartitionName, mName, sizeof mName) &&
         !CompareMem (&Gpt->UniquePartitionGUID, &mModemGuid, sizeof mModemGuid) &&
         !CompareMem (&Gpt->PartitionTypeGUID, &mModemType, sizeof mModemType) &&
         Gpt->StartingLBA == 4614 && Gpt->EndingLBA == 4614 + 89599 &&
         Media->MediaPresent && Media->LogicalPartition && !Media->RemovableMedia &&
         Media->ReadOnly && Media->BlockSize == 4096 && Media->LastBlock == 89599;
}

// PIL resolves paths internally. Fail closed even on an unreadable second volume.
STATIC BOOLEAN
UniqueSource (EFI_HANDLE Expected, BOOLEAN Ram)
{
  EFI_HANDLE *Handles;
  UINTN Count;
  BOOLEAN Found = FALSE;
  BOOLEAN Ok = TRUE;
  if (gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid,
                               NULL, &Count, &Handles) != EFI_SUCCESS) {
    return FALSE;
  }
  for (UINTN I = 0; Ok && I < Count; ++I) {
    EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *Fs;
    EFI_FILE_PROTOCOL *Root;
    EFI_FILE_PROTOCOL *Other;
    if (gBS->HandleProtocol (Handles[I], &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs) != EFI_SUCCESS ||
        Fs->OpenVolume (Fs, &Root) != EFI_SUCCESS) {
      Ok = FALSE;
      break;
    }
    if (Ram ? Handles[I] == Expected : ModemA (Handles[I])) {
      Ok = !Found && Handles[I] == Expected && Nx769jCheckAdspFiles (Root);
      Found = TRUE;
    } else {
      EFI_STATUS Status = Root->Open (Root, &Other, L"\\image", EFI_FILE_MODE_READ, 0);
      if (Status == EFI_SUCCESS) {
        Other->Close (Other);
      }
      Ok = Status == EFI_NOT_FOUND;
    }
    Ok = Root->Close (Root) == EFI_SUCCESS && Ok;
  }
  FreePool (Handles);
  return Ok && Found;
}

BOOLEAN
NxAdspReserved (VOID)
{
  STATIC CONST UINT64 Areas[][2] = {
    {0x81C60000, 0x20000}, {0x81D00000, 0x200000},
    {0x9DE80000, 0x80000}, {0x9DF00000, 0x4080000}
  };
  UINTN Bytes = 0, Key, Step;
  UINT32 Version;
  if (gBS->GetMemoryMap (&Bytes, NULL, &Key, &Step, &Version) != EFI_BUFFER_TOO_SMALL ||
      Bytes > SIZE_1MB) {
    return FALSE;
  }
  Bytes += SIZE_4KB;
  UINT8 *Map = AllocatePool (Bytes);
  if (!Map) {
    return FALSE;
  }
  BOOLEAN Ok = gBS->GetMemoryMap (&Bytes, (EFI_MEMORY_DESCRIPTOR *)Map, &Key, &Step,
                                  &Version) == EFI_SUCCESS &&
               Step >= sizeof (EFI_MEMORY_DESCRIPTOR) && Bytes % Step == 0;
  for (UINTN I = 0; Ok && I < ARRAY_SIZE (Areas); ++I) {
    Ok = FALSE;
    for (UINTN J = 0; J < Bytes; J += Step) {
      EFI_MEMORY_DESCRIPTOR *D = (EFI_MEMORY_DESCRIPTOR *)(Map + J);
      if (D->Type == EfiReservedMemoryType && D->PhysicalStart <= Areas[I][0] &&
          D->NumberOfPages >= EFI_SIZE_TO_PAGES (Areas[I][0] + Areas[I][1] - D->PhysicalStart)) {
        Ok = TRUE;
        break;
      }
    }
  }
  FreePool (Map);
  return Ok;
}

BOOLEAN
Nx769jChargerReleaseMatches (CONST UINT8 *Uefi, CONST UINT8 *Xbl)
{
  return !CompareMem (Uefi, mUefi, 32) && !CompareMem (Xbl, mXbl, 32);
}

#ifdef NX_ADSP_LATE
#include "NxAdspRuntime.h"
#include "NxAdspRam.h"

// The RAM route has no physical modem, LUN handles or UFS transfer.
// Use its authenticated disk and cold allocation receipt independently.
EFI_STATUS
NxAdspSubmitRam (EFI_HANDLE Startup, EFI_HANDLE Volume, UINT64 Generation,
                 NX769J_CHARGER_PROOF *Pending)
{
  NX_PIL *Pil = NULL;
  if (mSubmitted || !Pending || !Generation || !Volume || EfiGetCurrentTpl () != TPL_APPLICATION)
    return EFI_ACCESS_DENIED;
  ZeroMem (Pending, sizeof *Pending);
  if (gBS->LocateProtocol (&mPilGuid, NULL, (VOID **)&Pil) != EFI_SUCCESS ||
      !Pil || !Pil->Revision || !Pil->ProcessPilImageExt) return EFI_UNSUPPORTED;
  if (!NxAdspRamSource (Startup, Volume) || !UniqueSource (Volume, TRUE) ||
      !NxAdspReserved () || !NxAdspEdgeRead (&Pending->Baseline)) return EFI_SECURITY_VIOLATION;
  UINT64 Revision = Pil->Revision;
  mSubmitted = TRUE;
  EFI_STATUS Status = Pil->ProcessPilImageExt (L"FULL_ADSP");
  if (Status != EFI_SUCCESS) return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  if (!NxAdspReserved () || !NxAdspRamSource (Startup, Volume)) return EFI_SECURITY_VIOLATION;
  Pending->Generation = Generation;
  Pending->Revision = Revision;
  Pending->Slot = 'a';
  Pending->Magic = NX769J_CHARGER_MAGIC;
  return EFI_SUCCESS;
}
#endif

EFI_STATUS
Nx769jStartChargerPil (CONST NX769J_CHARGER_BOOT *Boot, NX769J_CHARGER_PROOF *Proof)
{
  NX_PIL *Pil = NULL;
  NX769J_CHARGER_BASELINE Baseline = {0};
  if (!Proof) {
    return EFI_INVALID_PARAMETER;
  }
  ZeroMem (Proof, sizeof *Proof);
  if (!Boot || !Boot->Generation || !Boot->XnuAfterBds || !Boot->AuditedPilDrivers ||
      !Boot->XnuReservationsProtected || !Boot->ExclusiveUfsHandoff ||
      CompareMem (Boot->AblSlotSuffix, "_a", 3) ||
      !Boot->Modem || !Nx769jChargerReleaseMatches (Boot->StockUefiSha256, Boot->XblConfigSha256) ||
      EfiGetCurrentTpl () != TPL_APPLICATION) {
    return EFI_ACCESS_DENIED;
  }
  if (mSubmitted) {
    return EFI_ALREADY_STARTED;
  }
  EFI_STATUS Status = gBS->LocateProtocol (&mPilGuid, NULL, (VOID **)&Pil);
  if (Status != EFI_SUCCESS || !Pil || !Pil->Revision || !Pil->ProcessPilImageExt) {
    return EFI_UNSUPPORTED;
  }
  if (!UniqueSource (Boot->Modem, FALSE) || !NxAdspReserved ()) {
    return EFI_SECURITY_VIOLATION;
  }
  mSubmitted = TRUE;
  if (Boot->CaptureLow) {
    Boot->CaptureLow (Boot->Context, &Baseline);
  }
  UINT64 Revision = Pil->Revision;
  Status = Pil->ProcessPilImageExt (L"FULL_ADSP");
  if (Status != EFI_SUCCESS) {
    return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  }
  if (!NxAdspReserved ()) {
    return EFI_SECURITY_VIOLATION;
  }
  Proof->Generation = Boot->Generation;
  Proof->Revision = Revision;
  Proof->Slot = 'a';
  Proof->Baseline = Baseline;
  Proof->Magic = NX769J_CHARGER_MAGIC;
  return EFI_SUCCESS;
}
