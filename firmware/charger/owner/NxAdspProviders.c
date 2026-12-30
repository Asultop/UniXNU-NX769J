// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board-private HyperOS4 provider set. Keep it out of the DXE dispatcher.
#include "NxAdspProviders.h"
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Protocol/DevicePath.h>
#include <Protocol/LoadedImage.h>
#ifdef NX_PROVIDER_FV
#include <PiDxe.h>
#include <Library/DevicePathLib.h>
#include <Protocol/FirmwareVolume2.h>
#endif
#include "LzmaDecompressLibInternal.h"

#define PACKED_BYTES 234689U
#define RAW_BYTES 1515520U
#define INDEX_BYTES 4096U
#define COUNT 18U
#ifdef NX_PROVIDER_START_LIMIT
STATIC_ASSERT (NX_PROVIDER_START_LIMIT > 0 && NX_PROVIDER_START_LIMIT <= 16,
               "provider start limit must stop before PILDxe");
#endif

STATIC CONST UINT8 mPacked[32] = {
  0xe5,0x4e,0xcf,0x33,0x5f,0xc7,0xb0,0x77,0x0d,0xce,0x4d,0xac,0x34,0x68,0x78,0x9e,
  0xbd,0x20,0xb8,0x53,0xf9,0xe0,0x6d,0xf1,0x4d,0x74,0x2a,0xcd,0x48,0x5d,0xa2,0xa1
};
STATIC CONST UINT8 mDecoded[32] = {
  0xa3,0x76,0xd5,0x41,0xd9,0x23,0x21,0x85,0x69,0xe4,0x68,0xcc,0x40,0x0a,0x9e,0x94,
  0xd7,0x51,0x22,0xc4,0xe8,0xfa,0xb0,0xa1,0xe2,0x8b,0xf3,0xe6,0xa8,0xb0,0x29,0x02
};
STATIC CONST UINT8 mIndex[32] = {
  0xe2,0x72,0x3c,0x71,0xb6,0x40,0xdc,0x9e,0x75,0x7b,0xf6,0x6d,0x9f,0x86,0x5b,0xc3,
  0xf8,0xb8,0xa4,0x50,0x55,0xa1,0x26,0x6e,0x60,0x7d,0xec,0xde,0x07,0x32,0x6a,0x1b
};

// ram_providers.py NXPROV01. The index digest pins all header fields,
// stock identity, names, FFS GUIDs, PE hashes, DEPEX and padding.
typedef struct {
  CHAR8 Name[24];
  EFI_GUID File;
  UINT32 Offset;
  UINT32 Size;
  UINT8 Sha[32];
  UINT32 Length;
  UINT8 Depex[60];
} RECORD;
STATIC_ASSERT (sizeof (RECORD) == 144, "NXPROV01 record");

// Order matches both stock DXE APRIORI lists (zero-based positions below).
// Each offset is the GUID operand of Install[Multiple]ProtocolInterface[s]
// in the pinned PE. Its data section has identical raw and virtual offsets.
// Only the ADSP interface is used as the primary PILProxyDxe publication.
STATIC CONST UINT32 mProtocolOffset[COUNT] = {
  0x8058, 0x29068, 0x6058, 0xa068, 0x6058, // 9..13 Smem through PlatformInfo
  0x11098,                                 // 15 ULog
  0x6058, 0x6058, 0x11058, 0xe078, 0x9068, // 19..23 CmdDb through Vcs
  0x20068, 0xb068, 0x7068, 0xb098,         // 24..27 Clock, ICB, ShmBridge, SCM
  0x8088, 0x180d8, 0x7068                  // 46,47,86 PILProxy, PIL, Rsc
};
STATIC EFI_GUID mEnvDt = {0x0389b776,0x625f,0x11eb,{0x83,0xbe,0xc7,0x41,0xa9,0x13,0xde,0x34}};

typedef struct {
  EFI_GUID Protocol;
  EFI_HANDLE Handle;
  VOID *Interface;
} PUBLICATION;
STATIC PUBLICATION mOutputs[COUNT];
STATIC EFI_HANDLE mImages[COUNT];
STATIC UINTN mStarted;
STATIC UINTN mDeniedAt;
STATIC UINT8 *mRaw;
STATIC enum { Empty, Reading, Ready, Loading, Denied, Committed } mPhase;

STATIC BOOLEAN
Matches (CONST VOID *Buffer, UINTN Size, CONST UINT8 *Pin)
{
  UINT8 Digest[32];
  return Sha256HashAll (Buffer, Size, Digest) && !CompareMem (Digest, Pin, sizeof Digest);
}

// Accept only this release's TRUE, PUSH and conjunction forms. All PUSH
// operands must refer to earlier publications, checked live before each
// StartImage. The two drivers without DEPEX are stock APRIORI entries.
STATIC BOOLEAN
Dependencies (CONST RECORD *Row, UINTN Index)
{
  CONST UINT8 *Data = Row->Depex;
  UINTN Size = Row->Length, Pos = 0, Depth = 0;
  if (Size == 0) return Index == 13 || Index == 14;
  if (Size > sizeof Row->Depex || Data[Size - 1] != 8) return FALSE;
  if (Size == 2 && Data[0] == 6) return TRUE;
  while (Pos < Size - 1) {
    UINT8 Op = Data[Pos++];
    if (Op == 3 && Depth >= 2) {
      --Depth;
    } else if (Op == 2 && Size - 1 - Pos >= sizeof (EFI_GUID)) {
      UINTN J;
      for (J = 0; J < Index; ++J)
        if (!CompareMem (Data + Pos, &mOutputs[J].Protocol, sizeof (EFI_GUID))) break;
      if (J == Index) return FALSE;
      Pos += sizeof (EFI_GUID);
      ++Depth;
    } else {
      return FALSE;
    }
  }
  return Depth == 1;
}

STATIC BOOLEAN
Audit (UINT8 *Raw)
{
  RECORD *Rows = (RECORD *)(Raw + 64);
  UINTN Cursor = INDEX_BYTES;
  if (!Matches (Raw, INDEX_BYTES, mIndex) || !Matches (Raw, RAW_BYTES, mDecoded)) return FALSE;
  for (UINTN I = 0; I < COUNT; ++I) {
    RECORD *Row = &Rows[I];
    if (Row->Offset != Cursor || Row->Size < 4096 || Row->Size % 4096 ||
        Row->Size > RAW_BYTES - Cursor || mProtocolOffset[I] > Row->Size - sizeof (EFI_GUID) ||
        !Matches (Raw + Cursor, Row->Size, Row->Sha) || !Dependencies (Row, I)) return FALSE;
    CopyMem (&mOutputs[I].Protocol, Raw + Cursor + mProtocolOffset[I], sizeof (EFI_GUID));
    Cursor += Row->Size;
  }
  return Cursor == RAW_BYTES;
}

STATIC EFI_STATUS
ReadArchive (EFI_FILE_PROTOCOL *Root)
{
  EFI_FILE_PROTOCOL *File;
  UINT32 Size, Temp;
  UINTN Got = PACKED_BYTES, End = 1;
  UINT8 Extra, *Data, *Scratch = NULL, *Raw = NULL;
  EFI_STATUS Status = Root->Open (Root, &File, L"\\EFI\\UniXNU\\Payloads\\prov.lzm", EFI_FILE_MODE_READ, 0);
  if (Status != EFI_SUCCESS) return Status;
  Data = AllocatePool (PACKED_BYTES);
  if (!Data) {
    File->Close (File);
    return EFI_OUT_OF_RESOURCES;
  }
  BOOLEAN Ok = File->Read (File, &Got, Data) == EFI_SUCCESS && Got == PACKED_BYTES &&
               File->Read (File, &End, &Extra) == EFI_SUCCESS && End == 0;
  if (File->Close (File) != EFI_SUCCESS || !Ok || !Matches (Data, Got, mPacked) ||
      LzmaUefiDecompressGetInfo (Data, PACKED_BYTES, &Size, &Temp) != RETURN_SUCCESS ||
      Size != RAW_BYTES || Temp != SIZE_64KB) {
    FreePool (Data);
    return EFI_SECURITY_VIOLATION;
  }
  Scratch = AllocatePool (Temp);
  Raw = AllocateZeroPool (RAW_BYTES);
  Status = EFI_OUT_OF_RESOURCES;
  if (Scratch && Raw) {
    Status = EFI_SECURITY_VIOLATION;
    if (LzmaUefiDecompress (Data, Got, Raw, Scratch) == RETURN_SUCCESS && Audit (Raw)) {
      mRaw = Raw;
      Status = EFI_SUCCESS;
    }
  }
  if (Scratch) FreePool (Scratch);
  if (Raw && Raw != mRaw) FreePool (Raw);
  FreePool (Data);
  return Status;
}

EFI_STATUS
NxAdspProvidersLoad (EFI_FILE_PROTOCOL *Root)
{
  if (mPhase != Empty) return EFI_ALREADY_STARTED;
  if (!Root || EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_INVALID_PARAMETER;
  mPhase = Reading;
  EFI_STATUS Status = ReadArchive (Root);
  mPhase = Status == EFI_SUCCESS ? Ready : Empty;
  return Status;
}

EFI_STATUS
NxAdspProvidersDiscard (VOID)
{
  if (mPhase != Ready || EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_ACCESS_DENIED;
  mPhase = Reading;
  FreePool (mRaw);
  mRaw = NULL;
  mPhase = Empty;
  return EFI_SUCCESS;
}

BOOLEAN
NxAdspProvidersOwns (EFI_HANDLE Image)
{
  for (UINTN I = 0; I < mStarted; ++I)
    if (Image && Image == mImages[I]) return TRUE;
  return FALSE;
}

// Require a unique usable handle, then also reject disappearance or
// replacement. A one-handle buffer deliberately fails on duplicates.
STATIC EFI_STATUS
Check (PUBLICATION *Output, BOOLEAN Present)
{
  EFI_HANDLE Handle = NULL;
  UINTN Size = sizeof Handle;
  VOID *Interface = NULL;
  EFI_STATUS Status = gBS->LocateHandle (ByProtocol, &Output->Protocol, NULL, &Size, &Handle);
  if (!Present) return Status == EFI_NOT_FOUND ? EFI_SUCCESS : EFI_ACCESS_DENIED;
  if (Status != EFI_SUCCESS || Size != sizeof Handle || !Handle ||
      gBS->HandleProtocol (Handle, &Output->Protocol, &Interface) != EFI_SUCCESS || !Interface ||
      (Output->Handle && (Handle != Output->Handle || Interface != Output->Interface)))
    return EFI_PROTOCOL_ERROR;
  Output->Handle = Handle;
  Output->Interface = Interface;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS
CheckSet (PUBLICATION *Env, UINTN Started)
{
  EFI_STATUS Status = Check (Env, TRUE);
  if (Status != EFI_SUCCESS) {
    Print (L"NX769J ADSP EnvDxeEnhanced DT %r\n", Status);
    return Status;
  }
  for (UINTN I = 0; I < COUNT; ++I) {
    Status = Check (&mOutputs[I], I < Started);
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP protocol %g count=%u %r\n", &mOutputs[I].Protocol, (UINT32)Started, Status);
      return Status;
    }
  }
  return EFI_SUCCESS;
}

UINTN
NxAdspProvidersDeniedAt (VOID)
{
  return mDeniedAt;
}

UINTN
NxAdspProvidersStarted (VOID)
{
  return mStarted;
}

BOOLEAN
NxAdspDiscardDenied (VOID)
{
  if (mPhase != Denied || mStarted || mDeniedAt > COUNT || !mRaw ||
      EfiGetCurrentTpl () != TPL_APPLICATION) return FALSE;
  // LoadImage must have returned a unique handle for every accepted prefix
  // image and no handle for the denied image or its suffix.
  for (UINTN I = 0; I < mDeniedAt; ++I)
    if (!mImages[I]) return FALSE;
  for (UINTN I = mDeniedAt; I < COUNT; ++I)
    if (mImages[I]) return FALSE;
  // No StartImage ran, so the accepted prefix is inert and can be retired.
  for (UINTN I = 0; I < mDeniedAt; ++I) {
    if (gBS->UnloadImage (mImages[I]) != EFI_SUCCESS) return FALSE;
    mImages[I] = NULL;
  }
  // Keep the one-shot latch. Never retry a load the firmware rejected.
  mPhase = Loading;
  // Keep the prefix count until the caller publishes the rail report.
  FreePool (mRaw);
  mRaw = NULL;
  return TRUE;
}

#ifdef NX_PROVIDER_FV
STATIC EFI_STATUS
LoadProvider (RECORD *Row, EFI_HANDLE *Image)
{
  EFI_LOADED_IMAGE_PROTOCOL *Self = NULL;
  EFI_FIRMWARE_VOLUME2_PROTOCOL *Fv = NULL;
  if (gBS->HandleProtocol (gImageHandle, &gEfiLoadedImageProtocolGuid,
                          (VOID **)&Self) != EFI_SUCCESS || !Self || !Self->DeviceHandle ||
      gBS->HandleProtocol (Self->DeviceHandle, &gEfiFirmwareVolume2ProtocolGuid,
                          (VOID **)&Fv) != EFI_SUCCESS || !Fv) return EFI_NOT_FOUND;
  EFI_DEVICE_PATH_PROTOCOL *Base = DevicePathFromHandle (Self->DeviceHandle);
  if (!Base) return EFI_NOT_FOUND;
  // The immutable FV and the separately authenticated RAM index must agree.
  VOID *Bytes = NULL;
  UINTN Size = 0;
  UINT32 Auth = 0;
  EFI_STATUS Status = Fv->ReadSection (Fv, &Row->File, EFI_SECTION_PE32, 0, &Bytes, &Size, &Auth);
  BOOLEAN Ok = Status == EFI_SUCCESS && Bytes && !(Auth & EFI_AUTH_STATUS_TEST_FAILED) &&
               Size == Row->Size && Matches (Bytes, Size, Row->Sha);
  if (Bytes) FreePool (Bytes);
  if (!Ok) return Status == EFI_SUCCESS ? EFI_SECURITY_VIOLATION : Status;
  MEDIA_FW_VOL_FILEPATH_DEVICE_PATH Node;
  EfiInitializeFwVolDevicepathNode (&Node, &Row->File);
  EFI_DEVICE_PATH_PROTOCOL *Path = AppendDevicePathNode (Base, &Node.Header);
  if (!Path) return EFI_OUT_OF_RESOURCES;
  Status = gBS->LoadImage (FALSE, gImageHandle, Path, NULL, 0, Image);
  FreePool (Path);
  return Status;
}
#else
STATIC EFI_STATUS
ProviderFilePath (EFI_DEVICE_PATH_PROTOCOL **Path)
{
  EFI_LOADED_IMAGE_PROTOCOL *Self = NULL;
  if (!Path || gBS->HandleProtocol (gImageHandle, &gEfiLoadedImageProtocolGuid,
                                    (VOID **)&Self) != EFI_SUCCESS ||
      !Self || !Self->FilePath) return EFI_SECURITY_VIOLATION;
  *Path = Self->FilePath;
  return EFI_SUCCESS;
}
#endif

EFI_STATUS
NxAdspProvidersStart (VOID)
{
  if (mPhase == Committed || mPhase == Loading || mPhase == Denied) return EFI_ALREADY_STARTED;
  if (mPhase != Ready) return EFI_NOT_READY;
  mPhase = Loading;
  if (!gImageHandle || EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_ACCESS_DENIED;
  if (!Audit (mRaw)) return EFI_SECURITY_VIOLATION;

  PUBLICATION Env = { .Protocol = mEnvDt };
  EFI_STATUS Status = CheckSet (&Env, 0);
  if (Status != EFI_SUCCESS) return Status;
  RECORD *Rows = (RECORD *)(mRaw + 64);
#ifndef NX_PROVIDER_FV
  // Use this driver's own FV-backed path. A vendor path is deferred as a third
  // party image, while a NULL path is rejected by image-required Security2
  // handlers. R91 still hit the generic source-buffer policy, so keeping the
  // archive at runtime is not sufficient for the production charger path.
  EFI_DEVICE_PATH_PROTOCOL *ProviderPath = NULL;
  Status = ProviderFilePath (&ProviderPath);
  if (Status != EFI_SUCCESS) return Status;
#endif
  // Let firmware relocate every image before starting any of them.
  for (UINTN I = 0; I < COUNT; ++I) {
    RECORD *Row = &Rows[I];
    if (!Matches (mRaw, INDEX_BYTES, mIndex) || !Matches (mRaw + Row->Offset, Row->Size, Row->Sha))
      return EFI_SECURITY_VIOLATION;
#ifdef NX_PROVIDER_FV
    Status = LoadProvider (Row, &mImages[I]);
#else
    Status = gBS->LoadImage (FALSE, gImageHandle, ProviderPath, mRaw + Row->Offset,
                             Row->Size, &mImages[I]);
#endif
    if (Status == EFI_SUCCESS) {
      if (!mImages[I] || mImages[I] == gImageHandle) Status = EFI_LOAD_ERROR;
      for (UINTN J = 0; J < I; ++J)
        if (mImages[I] == mImages[J]) Status = EFI_LOAD_ERROR;
    }
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP load %a %r\n", Row->Name, Status);
      if (!mImages[I] && !mStarted && (Status == EFI_ACCESS_DENIED
#ifdef NX_PROVIDER_FV
          || Status == EFI_NOT_FOUND || Status == EFI_UNSUPPORTED || Status == EFI_SECURITY_VIOLATION
#endif
          )) {
        mDeniedAt = I;
        mPhase = Denied;
      }
      return Status;
    }
  }
#ifdef NX_PROVIDER_LOAD_ONLY
  mDeniedAt = COUNT;
  mPhase = Denied;
  return EFI_NOT_STARTED;
#endif
  // Recheck the whole prefix, including non-DEPEX dependencies such as
  // ShmBridge before SCM and NPA, Clock and ICB before the ADSP proxy.
  for (;;) {
    Print (L"NX769J ADSP check begin completed=%u\n", (UINT32)mStarted);
    Status = CheckSet (&Env, mStarted);
    if (Status != EFI_SUCCESS || mStarted == COUNT) return Status;
    if (EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_ACCESS_DENIED;
    mPhase = Committed;
    Print (L"NX769J ADSP start %u %a begin\n", (UINT32)mStarted, Rows[mStarted].Name);
    Status = gBS->StartImage (mImages[mStarted], NULL, NULL);
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP start %u %a failed %r\n", (UINT32)mStarted, Rows[mStarted].Name, Status);
      return Status;
    }
    ++mStarted;
    Print (L"NX769J ADSP start %u %a returned completed=%u\n",
           (UINT32)(mStarted - 1), Rows[mStarted - 1].Name, (UINT32)mStarted);
#ifdef NX_PROVIDER_START_LIMIT
    if (mStarted == NX_PROVIDER_START_LIMIT) {
      // StartImage returning success is not proof of a unique publication.
      Print (L"NX769J ADSP check final completed=%u\n", (UINT32)mStarted);
      Status = CheckSet (&Env, mStarted);
      if (Status != EFI_SUCCESS) return Status;
      // Started images cannot be safely unloaded. CommitAdsp requests EDL
      // while the watchdog remains armed and before ADSP/PIL submission.
      mDeniedAt = mStarted;
      mPhase = Denied;
      return EFI_NOT_STARTED;
    }
#endif
  }
}

#ifdef NX_RAIL_DIAGNOSTIC
#include "NxRailSnapshot.h"

// After FULL_ADSP and before the final memory map. The RPMh image may
// have no cached AP votes at all. Never interpret absence as a zero vote.
VOID
NxRailCapture (NX_RAIL_REPORT *Box, UINT64 Generation)
{
  if (!Generation || !NxRailVacant (Box)) return;
  Box->Epoch = Generation;
  Box->Result = NxRailProviderMissing;
  Box->Status = EFI_NOT_READY;
  if (mPhase != Committed || mStarted != COUNT || !mRaw ||
      EfiGetCurrentTpl () != TPL_APPLICATION || !Matches (mRaw, INDEX_BYTES, mIndex)) return;
  CONST RECORD *Row = (CONST RECORD *)(mRaw + 64) + 9;
  EFI_LOADED_IMAGE_PROTOCOL *Image = NULL;
  if (Check (&mOutputs[9], TRUE) != EFI_SUCCESS ||
      gBS->HandleProtocol (mImages[9], &gEfiLoadedImageProtocolGuid, (VOID **)&Image) != EFI_SUCCESS ||
      !Image || Image->ParentHandle != gImageHandle) return;
  UINT32 Addresses[NX_RAIL_WORDS];
  Box->Result = NxRailDbMissing;
  if (!NxRailAddresses (Addresses, NX_RAIL_WORDS)) return;
  Box->Result = NxRailCacheInvalid;
  Box->Status = NxRailSnapshot (Image, mOutputs[9].Interface, mRaw + Row->Offset, Row->Size,
                                Addresses, NX_RAIL_WORDS, Box->Samples);
  if (Box->Status == EFI_SUCCESS) {
    Box->Count = NX_RAIL_WORDS;
    Box->Result = NxRailCaptured;
  }
}
#endif
