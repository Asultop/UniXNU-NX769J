// SPDX-License-Identifier: BSD-2-Clause-Patent
// Diagnostic view of the late HyperOS4 RpmhDxe cache. Never a grant or a
// hardware readback. A missing entry says nothing about an earlier AP vote.
#ifndef NX_RAIL_SNAPSHOT_H
#define NX_RAIL_SNAPSHOT_H
#include <Uefi.h>
#include <Protocol/LoadedImage.h>
#include <Library/BaseCryptLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include "NxRailReport.h"

#define NX_RAIL_MAX 32U

typedef struct {
  UINT8 *Map;
  UINTN Bytes, Step;
} NX_RAIL_MAP;

// DALSys 0x3f70 uses AllocatePool(EfiBootServicesData). RpmhDxe 0xa768
// prepends a UINT32 length. Check Mu Dxe/Mem/Pool.c's AArch64 head and tail,
// including the size rounded to UINTN. Reject guard layouts without a tail.
STATIC BOOLEAN
NxRailBlock (CONST NX_RAIL_MAP *Map, UINTN Payload, UINTN Bytes)
{
  if (Payload < EFI_PAGE_SIZE + 28 || (Payload & 7) != 4) return FALSE;
  UINTN Start = Payload - 28, Size = 40 + ALIGN_VARIABLE (Bytes + 4);
  if (Start > MAX_UINTN - Size) return FALSE;
  for (UINTN I = 0; I < Map->Bytes; I += Map->Step) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)(Map->Map + I);
    if (D->Type != EfiBootServicesData || D->PhysicalStart > Start ||
        (D->PhysicalStart & EFI_PAGE_MASK) || (D->Attribute & (EFI_MEMORY_RP | EFI_MEMORY_RUNTIME)) ||
        D->NumberOfPages > (MAX_UINTN - D->PhysicalStart) / EFI_PAGE_SIZE ||
        Start + Size > D->PhysicalStart + D->NumberOfPages * EFI_PAGE_SIZE) continue;
    CONST volatile UINT32 *Head = (CONST volatile UINT32 *)Start;
    CONST volatile UINT32 *Tail = (CONST volatile UINT32 *)(Start + Size - 16);
    UINT32 Signature = Head[0];
    return (Signature == SIGNATURE_32 ('p','h','d','0') ||
            Signature == SIGNATURE_32 ('p','h','d','1')) &&
           Head[2] == EfiBootServicesData && Head[4] == Size && !Head[5] &&
           Head[6] == Bytes && Tail[0] == SIGNATURE_32 ('p','t','a','l') &&
           Tail[2] == Size && !Tail[3];
  }
  return FALSE;
}

// The four-byte prefix makes both pointer fields unaligned for UINT64.
STATIC UINTN
NxRailPointer (CONST volatile UINT32 *Words)
{
  return (UINTN)Words[0] | ((UINTN)Words[1] << 32);
}

// Repeat the 0x2a3c lookup locally. Never call 0x3044 (reallocation)
// or 0x4a94 (driver creation). No vendor function is called.
STATIC BOOLEAN
NxRailRead (CONST NX_RAIL_MAP *Map, CONST UINT8 *Base, CONST UINT32 *Addresses,
            UINTN Count, NX_RAIL_SAMPLE *Samples)
{
  CONST volatile UINT32 *Root = (CONST volatile UINT32 *)(Base + 0xe3c8);
  UINT32 Rows = Root[1];
  UINTN Table = NxRailPointer (Root + 2);
  if (Root[0] != 1 || Rows > 512 ||
      (Rows ? !NxRailBlock (Map, Table, Rows * 24) : Table != 0)) return FALSE;
  CONST volatile UINT32 *Words = (CONST volatile UINT32 *)Table;
  for (UINTN J = 1; J < Rows; ++J)
    if (Words[6 * J] <= Words[6 * (J - 1)]) return FALSE;

  UINTN Seen[NX_RAIL_MAX], Used = 0;
  for (UINTN I = 0; I < Count; ++I) {
    NX_RAIL_SAMPLE *S = &Samples[I];
    S->Address = Addresses[I];
    UINTN J = 0;
    while (J < Rows && Words[6 * J] < Addresses[I]) ++J;
    if (J == Rows || Words[6 * J] != Addresses[I]) continue;
    S->State = NxRailNoDrv;
    UINTN Node = NxRailPointer (Words + 6 * J + 2);
    // This pinned configuration has a single DRV2 mapping at 0xe268.
    // Refuse extra, unknown or cyclic nodes instead of chasing the list.
    if (!Node) continue;
    if (!NxRailBlock (Map, Node, 0x48) ||
        (Node < Table + Rows * 24 + 48 && Table < Node + 0x48 + 48)) return FALSE;
    for (UINTN K = 0; K < Used; ++K)
      if (Node < Seen[K] + 0x48 + 48 && Seen[K] < Node + 0x48 + 48) return FALSE;
    Seen[Used++] = Node;
    CONST volatile UINT32 *Drv = (CONST volatile UINT32 *)Node;
    if (Drv[0] != 2 || NxRailPointer (Drv + 16)) return FALSE;
    S->InFlight = Drv[1];        // 0x4f0c, 0x4f60
    S->Cached = Drv[3];          // 0x4f00 is before completion
    S->CachedPresent = Drv[4] & 255;
    S->Active = Drv[6];          // 0x4d34, set index zero
    S->ActivePresent = Drv[7] & 255;
    S->Dirty = Drv[8];           // 0x4bfc..0x4c2c
    if (S->InFlight > 1 || S->CachedPresent > 1 || S->ActivePresent > 1 ||
        (S->Dirty != 0 && S->Dirty != 2)) return FALSE;
    S->State = NxRailObserved;
  }
  return Root[0] == 1 && Root[1] == Rows && NxRailPointer (Root + 2) == Table;
}

// Caller supplies the live loaded-image protocol from mImages[9] and the
// unique interface checked by CheckSet. Only consume samples on EFI_SUCCESS.
STATIC EFI_STATUS
NxRailSnapshot (EFI_LOADED_IMAGE_PROTOCOL *Image, CONST VOID *Interface,
                CONST UINT8 *PinnedPe, UINTN PeBytes, CONST UINT32 *Addresses,
                UINTN Count, NX_RAIL_SAMPLE *Samples)
{
  STATIC CONST UINT8 Pin[32] = {
    0xb9,0xad,0x6b,0x95,0x0f,0xc2,0x0b,0xa2,0xa4,0xee,0xba,0x78,0x3b,0x75,0xd5,0x16,
    0x22,0x45,0xe1,0x3d,0xb3,0x21,0x6a,0x20,0x78,0xce,0x57,0x65,0x00,0x96,0xb5,0x73
  };
  if (!Samples || !Count || Count > NX_RAIL_MAX) return EFI_INVALID_PARAMETER;
  ZeroMem (Samples, Count * sizeof (*Samples));
  if (!Addresses || !Image || !Interface || !PinnedPe) return EFI_INVALID_PARAMETER;
  for (UINTN I = 0; I < Count; ++I) {
    if (!Addresses[I] || (Addresses[I] & 3)) return EFI_INVALID_PARAMETER;
    for (UINTN J = 0; J < I; ++J)
      if (Addresses[I] == Addresses[J]) return EFI_INVALID_PARAMETER;
  }
  if (EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_ACCESS_DENIED;
  UINT8 Digest[32];
  CONST UINT8 *Base = Image->ImageBase;
  if (!Base || ((UINTN)Base & EFI_PAGE_MASK) || (UINTN)Base > MAX_UINTN - SIZE_64KB ||
      Image->ImageSize != SIZE_64KB || Image->ImageCodeType != EfiBootServicesCode ||
      Image->ImageDataType != EfiBootServicesData || Image->ParentHandle != gImageHandle ||
      Interface != Base + 0xe108 || PeBytes != SIZE_64KB ||
      !Sha256HashAll (PinnedPe, PeBytes, Digest) || CompareMem (Digest, Pin, 32) ||
      CompareMem (Base + 0xe078, PinnedPe + 0xe078, 16) ||
      *(CONST UINT64 *)Interface != 0x10001 ||
      *(CONST UINTN *)(Base + 0xe158) != (UINTN)(Base + 0x188c) ||
      CompareMem (Base + 0x188c, PinnedPe + 0x188c, 0x3c) ||
      CompareMem (Base + 0x2a3c, PinnedPe + 0x2a3c, 0x6c)) return EFI_SECURITY_VIOLATION;

  NX_RAIL_MAP Map = { AllocatePool (SIZE_64KB), SIZE_64KB, 0 };
  if (!Map.Map) return EFI_OUT_OF_RESOURCES;
  UINTN Key;
  UINT32 Version;
  NX_RAIL_SAMPLE Second[NX_RAIL_MAX] = {0};
  EFI_TPL Old = gBS->RaiseTPL (TPL_NOTIFY);
  EFI_STATUS Status = gBS->GetMemoryMap (&Map.Bytes, (EFI_MEMORY_DESCRIPTOR *)Map.Map,
                                         &Key, &Map.Step, &Version);
  if (Status == EFI_SUCCESS &&
      (Version != EFI_MEMORY_DESCRIPTOR_VERSION || Map.Step < sizeof (EFI_MEMORY_DESCRIPTOR) ||
       Map.Step % 8 || !Map.Bytes || Map.Bytes > SIZE_64KB || Map.Bytes % Map.Step ||
       !NxRailRead (&Map, Base, Addresses, Count, Samples) ||
       !NxRailRead (&Map, Base, Addresses, Count, Second) ||
       CompareMem (Samples, Second, Count * sizeof (*Samples)))) Status = EFI_COMPROMISED_DATA;
  gBS->RestoreTPL (Old);
  FreePool (Map.Map);
  if (Status != EFI_SUCCESS) ZeroMem (Samples, Count * sizeof (*Samples));
  return Status;
}
#endif
