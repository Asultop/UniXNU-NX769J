// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX_MPSS_PAGES_H
#define NX_MPSS_PAGES_H
#include "NxMpssRecord.h"
#include "NxMpssMap.h"
#include <Library/UefiBootServicesTableLib.h>

// XNU lives in high RAM. Pin the PAS slots and the versioned SCM scratch
// area below 4 GiB, outside every image reservation.
#ifndef NX_ADSP_INSPECT_ONLY
STATIC EFI_PHYSICAL_ADDRESS
NxMpssReservePages (VOID)
{
  EFI_PHYSICAL_ADDRESS Base = NX_MPSS_HEAP_LIMIT - 1;
  UINTN Pages = NX_MPSS_SCRATCH / EFI_PAGE_SIZE;
  if (gBS->AllocatePages (AllocateMaxAddress, EfiReservedMemoryType, Pages, &Base) != EFI_SUCCESS)
    return 0;
  if (!NxMpssLowPages (Base)) {
    gBS->FreePages (Base, Pages);
    return 0;
  }
  return Base;
}
#endif

// Recheck the exact allocation on every exit attempt. No Boot Services
// after the final GetMemoryMap. NxMpssMapMask already checked geometry.
STATIC BOOLEAN
NxMpssPagesHeld (CONST VOID *Map, UINTN Bytes, UINTN Step, EFI_PHYSICAL_ADDRESS Base)
{
  if (!Map || !NxMpssLowPages (Base) || !Bytes || Step < sizeof (EFI_MEMORY_DESCRIPTOR) ||
      (Step & 7) || ((UINTN)Map & 7) || Bytes % Step || (UINTN)Map > MAX_UINTN - Bytes)
    return FALSE;
  UINTN Covered = 0;
  for (UINTN At = 0; At < Bytes; At += Step) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)((CONST UINT8 *)Map + At);
    if (D->VirtualStart || (D->PhysicalStart & EFI_PAGE_MASK) || !D->NumberOfPages ||
        D->NumberOfPages > (MAX_UINT64 - D->PhysicalStart) / EFI_PAGE_SIZE) return FALSE;
    UINT64 Start = MAX (Base, D->PhysicalStart);
    UINT64 End = MIN (Base + NX_MPSS_SCRATCH, D->PhysicalStart + D->NumberOfPages * EFI_PAGE_SIZE);
    if (End <= Start) continue;
    if (D->Type != EfiReservedMemoryType || !(D->Attribute & EFI_MEMORY_WB) ||
        (D->Attribute & ~(EFI_MEMORY_WB | EFI_MEMORY_UC | EFI_MEMORY_WC |
                          EFI_MEMORY_WT | EFI_MEMORY_UCE | EFI_MEMORY_XP)))
      return FALSE;
    for (UINT64 Page = Start; Page < End; Page += EFI_PAGE_SIZE) {
      UINTN Bit = 1U << ((Page - Base) / EFI_PAGE_SIZE);
      if (Covered & Bit) return FALSE;
      Covered |= Bit;
    }
  }
  return Covered == (1U << (NX_MPSS_SCRATCH / EFI_PAGE_SIZE)) - 1;
}
#endif
