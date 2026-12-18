// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J final Boot Services map. This inspects descriptor bytes only.
// Reservation says nothing about page-table permissions, PAS or ownership.
#ifndef NX_MPSS_MAP_H
#define NX_MPSS_MAP_H
#include <Uefi.h>

STATIC UINT32
NxMpssMapMask (CONST VOID *Map, UINTN Bytes, UINTN Step)
{
  // MemoryMapLib.c. Bit order is shared with the MPSS observation record.
  STATIC CONST struct { UINT32 Base, Bytes; } Regions[] = {
    {0x8bc00000, 0x0f400000}, // MPSS
    {0x9b000000, 0x00080000}, // Modem DTB
    {0x86b00000, 0x04900000}, // DSM
    {0x8b400000, 0x00800000}, // DSM 2
    {0x84800000, 0x00200000}, // QLink log
    {0x81d00000, 0x00200000}, // SMEM
    {0x9b090000, 0x0000a000}  // IPA GSI firmware
  };
  CONST UINT8 *Raw = Map;
  if (!Map || ((UINTN)Map & 7) || !Bytes || Bytes > MAX_UINTN - (UINTN)Map ||
      Step < sizeof (EFI_MEMORY_DESCRIPTOR) || (Step & 7) || Bytes % Step) return 0;

  // Mu emits zero VirtualStart before SetVirtualAddressMap. A nonzero
  // virtual range could alias any target, even from an unrelated owner.
  for (UINTN At = 0; At < Bytes; At += Step) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)(Raw + At);
    if ((D->Type >= EfiMaxMemoryType && D->Type < MEMORY_TYPE_OEM_RESERVED_MIN) ||
        D->VirtualStart || (D->PhysicalStart & EFI_PAGE_MASK) || !D->NumberOfPages ||
        D->NumberOfPages > (MAX_UINT64 - D->PhysicalStart) / EFI_PAGE_SIZE) return 0;
  }

  UINT32 Mask = 0;
  for (UINTN I = 0; I < ARRAY_SIZE (Regions); ++I) {
    UINT64 Base = Regions[I].Base, Limit = Base + Regions[I].Bytes;
    UINT64 Low = Limit, High = Base, Covered = 0;
    BOOLEAN Valid = TRUE;
    for (UINTN At = 0; Valid && At < Bytes; At += Step) {
      CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)(Raw + At);
      UINT64 Start = MAX (Base, D->PhysicalStart);
      UINT64 End = MIN (Limit, D->PhysicalStart + D->NumberOfPages * EFI_PAGE_SIZE);
      if (End <= Start) continue;
      // All seven reservations are MEM_RES, UNCACHEABLE, Reserv. Mu can
      // strip the XP capability when exporting the final EFI memory map.
      if (D->Type != EfiReservedMemoryType || (D->Attribute & ~EFI_MEMORY_XP) != EFI_MEMORY_UC) {
        Valid = FALSE;
        break;
      }
      // A merged descriptor can span several regions. Count only its
      // intersection. Check prior entries if this fragment is inside the
      // previous span so a duplicate page cannot compensate for a gap.
      if (Start < High && End > Low) {
        for (UINTN Prior = 0; Prior < At; Prior += Step) {
          CONST EFI_MEMORY_DESCRIPTOR *P = (CONST VOID *)(Raw + Prior);
          if (P->PhysicalStart < End && P->PhysicalStart + P->NumberOfPages * EFI_PAGE_SIZE > Start) {
            Valid = FALSE;
            break;
          }
        }
      }
      Low = MIN (Low, Start);
      High = MAX (High, End);
      Covered += End - Start;
    }
    if (Valid && Covered == Regions[I].Bytes) Mask |= 1U << I;
  }
  return Mask;
}
#endif
