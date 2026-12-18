// SPDX-License-Identifier: BSD-2-Clause-Patent
// Include after NxAdspBoard.c's Readable(). Boot Services diagnostics only.
#ifndef NX_RAIL_READ_H
#define NX_RAIL_READ_H
#include "NxRailCommandDb.h"
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>

#define NX_RAIL_DB_BASE  0x81c60000U
#define NX_RAIL_DB_BYTES 0x20000U

// Accept split or merged descriptors, with unique coverage of all 32 pages.
STATIC BOOLEAN
NxRailReserved (UINT8 *Map)
{
  UINTN Bytes = SIZE_64KB, Step, Key;
  UINT32 Version, Covered = 0;
  if (gBS->GetMemoryMap (&Bytes, (EFI_MEMORY_DESCRIPTOR *)Map, &Key, &Step, &Version) != EFI_SUCCESS ||
      Version != EFI_MEMORY_DESCRIPTOR_VERSION || Step < sizeof (EFI_MEMORY_DESCRIPTOR) ||
      Step % 8 || !Bytes || Bytes > SIZE_64KB || Bytes % Step) return FALSE;

  for (UINTN I = 0; I < Bytes; I += Step) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)(Map + I);
    UINT64 Start = D->PhysicalStart;
    if ((Start & EFI_PAGE_MASK) || !D->NumberOfPages ||
        D->NumberOfPages > (MAX_UINT64 - Start) / EFI_PAGE_SIZE) return FALSE;
    UINT64 End = Start + D->NumberOfPages * EFI_PAGE_SIZE;
    if (Start >= NX_RAIL_DB_BASE + NX_RAIL_DB_BYTES || End <= NX_RAIL_DB_BASE) continue;
    if (D->Type != EfiReservedMemoryType || (D->Attribute & (EFI_MEMORY_RP | EFI_MEMORY_RUNTIME)))
      return FALSE;
    for (UINTN Page = MAX (Start, NX_RAIL_DB_BASE);
         Page < MIN (End, NX_RAIL_DB_BASE + NX_RAIL_DB_BYTES); Page += EFI_PAGE_SIZE) {
      UINT32 Bit = 1U << ((Page - NX_RAIL_DB_BASE) / EFI_PAGE_SIZE);
      if (Covered & Bit) return FALSE;
      Covered |= Bit;
    }
  }
  return Covered == MAX_UINT32;
}

// No CmdDB access before every page passes AT S1E1R. Use aligned acquire
// loads for the uncached mapping, never wide library copies from the source.
STATIC BOOLEAN
NxRailCopy (UINT32 *Copy)
{
  CONST volatile UINT32 *Source = (CONST volatile UINT32 *)(UINTN)NX_RAIL_DB_BASE;
  for (UINTN At = 0; At < NX_RAIL_DB_BYTES; At += EFI_PAGE_SIZE)
    if (!Readable (NX_RAIL_DB_BASE + At)) return FALSE;
  for (UINTN I = 0; I < NX_RAIL_DB_BYTES / sizeof (*Copy); ++I)
    Copy[I] = __atomic_load_n (&Source[I], __ATOMIC_ACQUIRE);
  return TRUE;
}

BOOLEAN
NxRailAddresses (UINT32 *Addresses, UINTN Count)
{
  if (!Addresses || Count != 22 || EfiGetCurrentTpl () != TPL_APPLICATION) return FALSE;
  UINTN Out = (UINTN)Addresses;
  if ((Out & 3) || Out > MAX_UINTN - Count * sizeof (*Addresses) ||
      (Out < NX_RAIL_DB_BASE + NX_RAIL_DB_BYTES &&
       Out + Count * sizeof (*Addresses) > NX_RAIL_DB_BASE)) return FALSE;

  UINT8 *Map = AllocatePool (SIZE_64KB + 2 * NX_RAIL_DB_BYTES);
  if (!Map) return FALSE;
  UINT8 *First = Map + SIZE_64KB;
  UINT8 *Second = First + NX_RAIL_DB_BYTES;
  EFI_TPL Old = gBS->RaiseTPL (TPL_NOTIFY);
  BOOLEAN Ok = NxRailReserved (Map) && NxRailCopy ((UINT32 *)First) && NxRailCopy ((UINT32 *)Second);
  gBS->RestoreTPL (Old);
  // Parsing and publication use private copies only. Equal reads do not
  // prove a rail's current vote, nor exclude writers on other processors.
  Ok = Ok && !CompareMem (First, Second, NX_RAIL_DB_BYTES) &&
       NxRailCommandDb (First, NX_RAIL_DB_BYTES, Addresses, Count);
  FreePool (Map);
  return Ok;
}
#endif
