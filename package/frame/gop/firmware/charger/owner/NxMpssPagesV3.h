// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J prelink only. The original V2 allocation and map readers stay intact.
#ifndef NX_MPSS_PAGES_V3_H
#define NX_MPSS_PAGES_V3_H
#include "NxMpssPages.h"

#if NX_MPSS_SCRATCH != 0x5000 || defined(NX_ADSP_INSPECT_ONLY)
#error "Requires the five-page MPSS scratch contract"
#endif

typedef struct {
  EFI_PHYSICAL_ADDRESS Base;
  UINT64 Attribute;
  UINT32 Type, Covered, Readable, Writable, Reason;
} NX_MPSS_PAGE_CHECK;

STATIC NX_MPSS_PAGE_CHECK mNxMpssCheck;

enum {
  NxPagesNone, NxPagesAllocation, NxPagesMap, NxPagesType, NxPagesAttribute,
  NxPagesOverlap, NxPagesGap, NxPagesTranslation, NxPagesRead, NxPagesWrite,
  NxPagesReady, NxPagesReadback, NxPagesClean
};

STATIC EFI_PHYSICAL_ADDRESS
NxMpssV3Reserve (VOID)
{
  // Only the address returned by our own successful AllocatePages may pass.
  mNxMpssCheck = (NX_MPSS_PAGE_CHECK){0};
  mNxMpssCheck.Reason = NxPagesAllocation;
  mNxMpssCheck.Base = NxMpssReservePages ();
  return mNxMpssCheck.Base;
}

#if defined(NX_MPSS_PAGE_FIXTURE)
#if defined(MDE_CPU_AARCH64) || defined(__aarch64__) || defined(_M_ARM64)
#error "A firmware build cannot use the host fixture"
#endif
STATIC BOOLEAN NxMpssTranslationReady (VOID);
STATIC UINT64 NxMpssTranslation (UINT64 Address, BOOLEAN Write);
STATIC BOOLEAN NxMpssScrub (UINT64 Base);
#else
STATIC BOOLEAN
NxMpssTranslationReady (VOID)
{
  UINT64 El, Control, Tcr;
  __asm__ volatile ("mrs %0, CurrentEL" : "=r" (El));
  if (El != 4) return FALSE;
  __asm__ volatile ("mrs %0, sctlr_el1\nmrs %1, tcr_el1" : "=r" (Control), "=r" (Tcr));
  return (Control & 5) == 5 && !(Tcr & (3ULL << 14));
}

// Same EL1 permission probe as XNU mmu_kvtop_wpreflight. Save PAR as well
// as DAIF. The write translation checks permission without issuing a store.
STATIC UINT64
NxMpssTranslation (UINT64 Address, BOOLEAN Write)
{
  UINT64 Saved, Old, Par;
  __asm__ volatile ("mrs %0, daif\nmsr daifset, #7\nmrs %1, par_el1"
                    : "=&r" (Saved), "=&r" (Old) : : "memory");
  if (Write) {
    __asm__ volatile ("at s1e1w, %0" : : "r" (Address) : "memory");
  } else {
    __asm__ volatile ("at s1e1r, %0" : : "r" (Address) : "memory");
  }
  __asm__ volatile ("isb sy\nmrs %0, par_el1\nmsr par_el1, %1\nmsr daif, %2"
                    : "=&r" (Par) : "r" (Old), "r" (Saved) : "memory");
  return Par;
}

// The successful exit path is serialized, before CPU1 starts. Clean and
// invalidate the private WB range to PoC before a later uncached mapping.
STATIC BOOLEAN
NxMpssScrub (UINT64 Base)
{
  volatile UINT64 *Words = (volatile UINT64 *)(UINTN)Base;
  for (UINTN I = 0; I < NX_MPSS_SCRATCH / sizeof (*Words); ++I) Words[I] = 0;
  DarwinFlush (Base, NX_MPSS_SCRATCH);
  UINT64 Any = 0;
  for (UINTN I = 0; I < NX_MPSS_SCRATCH / sizeof (*Words); ++I) Any |= Words[I];
  DarwinFlush (Base, NX_MPSS_SCRATCH);
  return Any == 0;
}
#endif

STATIC BOOLEAN
NxMpssV3Access (UINT64 Base)
{
  NX_MPSS_PAGE_CHECK *C = &mNxMpssCheck;
  C->Readable = C->Writable = 0;
  C->Reason = NxPagesTranslation;
  if (!NxMpssLowPages (Base) || C->Base != Base || !NxMpssTranslationReady ()) return FALSE;
  for (UINTN I = 0; I < 5; ++I) {
    UINT64 Address = Base + I * EFI_PAGE_SIZE;
    UINT64 Read = NxMpssTranslation (Address, FALSE);
    C->Reason = NxPagesRead;
    if ((Read & 1) || Read >> 56 != 0xff ||
        (Read & 0x000ffffffffff000ULL) != Address) return FALSE;
    C->Readable |= 1U << I;
    C->Reason = NxPagesWrite;
    if (NxMpssTranslation (Address, TRUE) != Read) return FALSE;
    C->Writable |= 1U << I;
  }
  return TRUE;
}

STATIC BOOLEAN
NxMpssV3Held (CONST VOID *Map, UINTN Bytes, UINTN Step, EFI_PHYSICAL_ADDRESS Base)
{
  NX_MPSS_PAGE_CHECK *C = &mNxMpssCheck;
  C->Attribute = 0;
  C->Type = C->Covered = C->Readable = C->Writable = 0;
  C->Reason = NxPagesMap;
  if (!Map || Base != C->Base || !NxMpssLowPages (Base) || !Bytes ||
      Step < sizeof (EFI_MEMORY_DESCRIPTOR) || (Step & 7) || ((UINTN)Map & 7) ||
      Bytes % Step || (UINTN)Map > MAX_UINTN - Bytes) return FALSE;
  for (UINTN At = 0; At < Bytes; At += Step) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST VOID *)((CONST UINT8 *)Map + At);
    if (D->VirtualStart || (D->PhysicalStart & EFI_PAGE_MASK) || !D->NumberOfPages ||
        D->NumberOfPages > (MAX_UINT64 - D->PhysicalStart) / EFI_PAGE_SIZE) return FALSE;
    UINT64 Start = MAX (Base, D->PhysicalStart);
    UINT64 End = MIN (Base + NX_MPSS_SCRATCH, D->PhysicalStart + D->NumberOfPages * EFI_PAGE_SIZE);
    if (End <= Start) continue;
    C->Type = D->Type;
    C->Attribute = D->Attribute;
    if (C->Type != EfiReservedMemoryType) { C->Reason = NxPagesType; return FALSE; }
    // Mu removes RP, XP and RO from the GCD capabilities. Only the exact
    // NX DXE heap capability set may additionally contain the WP bit.
    CONST UINT64 Heap = EFI_MEMORY_WP | EFI_MEMORY_UC | EFI_MEMORY_WC |
                        EFI_MEMORY_WT | EFI_MEMORY_WB;
    CONST UINT64 Normal = EFI_MEMORY_WB | EFI_MEMORY_UC | EFI_MEMORY_WC |
                          EFI_MEMORY_WT | EFI_MEMORY_UCE | EFI_MEMORY_XP;
    if (D->Attribute != Heap && (!(D->Attribute & EFI_MEMORY_WB) || (D->Attribute & ~Normal))) {
      C->Reason = NxPagesAttribute;
      return FALSE;
    }
    for (UINT64 Page = Start; Page < End; Page += EFI_PAGE_SIZE) {
      UINT32 Bit = 1U << ((Page - Base) / EFI_PAGE_SIZE);
      if (C->Covered & Bit) { C->Reason = NxPagesOverlap; return FALSE; }
      C->Covered |= Bit;
    }
  }
  if (C->Covered != 31) { C->Reason = NxPagesGap; return FALSE; }
  if (!NxMpssV3Access (Base)) return FALSE;
  C->Reason = NxPagesReady;
  return TRUE;
}

// Require another full, effective permission check after the last callback.
// An invalid record, stale key or partial reservation never reaches this call.
STATIC BOOLEAN
NxMpssV3Finalize (EFI_PHYSICAL_ADDRESS Base)
{
  NX_MPSS_PAGE_CHECK *C = &mNxMpssCheck;
  if (C->Reason != NxPagesReady || C->Covered != 31 || !NxMpssV3Access (Base)) return FALSE;
  C->Reason = NxPagesReadback;
  if (!NxMpssScrub (Base)) return FALSE;
  C->Reason = NxPagesClean;
  return TRUE;
}

// Append a bounded record in memory only, before the existing observer flush.
STATIC VOID
NxMpssV3Report (CHAR8 *Log, UINTN Bytes)
{
  if (!Log || !mNxMpssCheck.Reason) return;
  STATIC CONST CHAR8 Format[] = "NX769J MPSS pages attr=0000000000000000 type=00000000 cover=00 r=00 w=00 rc=00\r\n";
  UINTN Used = 0;
  while (Used < Bytes && Log[Used]) ++Used;
  if (Bytes - Used < sizeof (Format)) return;
  NX_MPSS_PAGE_CHECK *C = &mNxMpssCheck;
  UINT64 Values[] = {C->Attribute, C->Type, C->Covered, C->Readable, C->Writable, C->Reason};
  UINTN Field = 0;
  for (UINTN I = 0; I < sizeof (Format); ++I) {
    if (Format[I] != '=') { Log[Used + I] = Format[I]; continue; }
    Log[Used + I] = '=';
    UINTN Digits = Field == 0 ? 16 : (Field == 1 ? 8 : 2);
    UINT64 Value = Values[Field++];
    for (UINTN J = 0; J < Digits; ++J) {
      Log[Used + I + Digits - J] = "0123456789abcdef"[Value & 15];
      Value >>= 4;
    }
    I += Digits;
  }
}
#endif
