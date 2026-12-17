/* SPDX-License-Identifier: MIT */
/* Included by the private DarwinBoot staging copy. */
#include "Handoff.h"

// Count complete keys, including bare or conflicting assignments. The mask
// indexes ADT children in order. The image builder verifies all eight MPIDRs.
STATIC
BOOLEAN
NxObserverCpuArgs (CONST CHAR8 *Line)
{
  STATIC CONST CHAR8 *CONST Args[] = {
    "nx769j-cdc=1", "nx769j-cdc-wd=1", "nx769j-cdc-early=1", "cpus=1",
    "cpumask=0xfd", "smp=1", "armcpu-spi-ipi=1", "armcpu-self-ipi=1", "armcpu-diagnostics=1",
    "nx769j-kick=1"
  };
  UINTN Seen = 0;
  while (*Line != 0) {
    CONST CHAR8 *Start;
    UINTN Key, I;
    while ((*Line == ' ') || (*Line == '\t')) { Line++; }
    Start = Line;
    while ((*Line != 0) && (*Line != ' ') && (*Line != '\t') && (*Line != '=')) { Line++; }
    Key = (UINTN)(Line - Start);
    while ((*Line != 0) && (*Line != ' ') && (*Line != '\t')) { Line++; }
    if (Key == 0) { continue; }
    for (I = 0; I < ARRAY_SIZE (Args); I++) {
      if ((AsciiStrnCmp (Start, Args[I], Key) != 0) || (Args[I][Key] != '=')) { continue; }
      if (((Seen & (1U << I)) != 0) || (AsciiStrLen (Args[I]) != (UINTN)(Line - Start)) ||
          (CompareMem (Start, Args[I], (UINTN)(Line - Start)) != 0)) { return FALSE; }
      Seen |= 1U << I;
    }
  }
  // The first three switches are mandatory. Select exactly one topology.
  return (Seen == 0x0f) || (Seen == 0x1f7) || (Seen == 0x3f7);
}

STATIC CONST UINT8 NxObserverCode[] = {
#include "Observer.inc"
};
STATIC_ASSERT (sizeof (NxObserverCode) <= EFI_PAGES_TO_SIZE (NX_DIAG_PAGES - 1), "observer size");

// The high span includes both firmware gaps. Only the head is contiguous.
// Low conventional memory may be adopted after reserving the observer.
STATIC
BOOLEAN
NxObserverWindow (UINT64 Base, UINT64 Span, UINT64 Head, BOOLEAN Excluded,
                  BOOLEAN Outside, UINTN ExcludedSlots, UINTN OutsideSlots, BOOLEAN OutsideBs)
{
  if (!Excluded && !Outside) {
    return (Span == 0x80000000ULL) && (Base >= 0x8C0000000ULL) && (Base < 0x9C0000000ULL);
  }
  return Excluded && Outside && !OutsideBs && (ExcludedSlots == 64) && (OutsideSlots == 64) &&
         (Span == 0x380000000ULL) && (Base >= 0x880000000ULL) && (Base < 0x8AF700000ULL) &&
         (Head >= DARWIN_WINDOW_RESERVE (Span)) && (Head <= 0x8AF700000ULL - Base);
}

STATIC
EFI_STATUS
NxPrepareObserver (CONST KERNEL *Kernel, DARWIN_BOOT_ARGS *Args, EFI_PHYSICAL_ADDRESS *Region)
{
  EFI_STATUS Status;
  EFI_PHYSICAL_ADDRESS Base = 0xD7CBFFFF;
  UINT64 Mailbox = 0;
  UINT64 Entry = Args->PhysicalBase + (Kernel->Entry - Kernel->Base);
  struct nx_diag_handoff *H;
  UINTN Index, Offset;
  // Scan only the loaded, file-backed part of writable non-executable segments.
  for (Index = 0; Index < Kernel->Count; Index++) {
    CONST SEGMENT *Seg = &Kernel->Segments[Index];
    UINT64 Start = Args->PhysicalBase + (Seg->Address - Kernel->Base);
    if ((Seg->Protection != 3) || (Seg->FileSize < 0x10100)) { continue; }
    for (Offset = (0 - Start) & 63; Offset <= Seg->FileSize - 0x10100; Offset += 64) {
      UINT64 At = Start + Offset;
      if (U64 ((VOID *)(UINTN)At) != 0x31474f4c3732584eULL) { continue; }
      if ((Mailbox != 0) || !IsZeroBuffer ((VOID *)(UINTN)(At + 8), 0x100f8)) { return EFI_COMPROMISED_DATA; }
      Mailbox = At;
    }
  }
  if ((Mailbox == 0) || (Kernel->End - Kernel->Entry < 16)) { return EFI_UNSUPPORTED; }
  // Keep code, stack and DMA in a separate allocation in the low DXE heap.
  Status = gBS->AllocatePages (AllocateMaxAddress, EfiLoaderData, NX_DIAG_PAGES, &Base);
  if (EFI_ERROR (Status)) { return Status; }
  if (Base < 0xB8000000) {
    gBS->FreePages (Base, NX_DIAG_PAGES);
    return EFI_OUT_OF_RESOURCES;
  }
  *Region = Base;
  H = (VOID *)(UINTN)Base;
  ZeroMem (H, EFI_PAGES_TO_SIZE (NX_DIAG_PAGES));
  H->mailbox = Mailbox;
  H->kernel_watchdog = DarwinBootArgDisabled (Args->CommandLine, "nx769j-kick=1");
  CopyMem ((VOID *)(UINTN)(Base + NX_DIAG_HEADER), NxObserverCode, sizeof (NxObserverCode));
  AsciiSPrint (H->log, sizeof (H->log),
    "DARWINBOOT: kernel va 0x%lx pa 0x%lx entry pa 0x%lx args pa 0x%lx window 0x%lx\r\n"
    "video base 0x%lx %lux%lu row %lu bytes %lu bpp\r\n"
    "entry words %08x %08x %08x %08x\r\n"
    "CurrentEL %lu SCTLR_EL1 0x%lx TCR_EL1 0x%lx ID_AA64MMFR0_EL1 0x%lx ID_AA64PFR0_EL1 0x%lx\r\n"
    "observer 0x%lx mailbox 0x%lx\r\nNX769J loader usable=0x%lx\r\nargs %a\r\n",
    Kernel->Base, Args->PhysicalBase, Entry, (UINT64)(UINTN)Args, Args->MemorySize,
    Args->Video[0], Args->Video[3], Args->Video[4], Args->Video[2], Args->Video[5],
    U32 ((VOID *)(UINTN)Entry), U32 ((VOID *)(UINTN)(Entry + 4)),
    U32 ((VOID *)(UINTN)(Entry + 8)), U32 ((VOID *)(UINTN)(Entry + 12)),
    DarwinCurrentEl () >> 2, READ_SYSREG (sctlr_el1), READ_SYSREG (tcr_el1),
    READ_SYSREG (id_aa64mmfr0_el1), READ_SYSREG (id_aa64pfr0_el1), Base, Mailbox, Args->MemorySizeActual, Args->CommandLine);
  return EFI_SUCCESS;
}

STATIC
UINT64
NxStartObserver (UINT64 Base)
{
  struct nx_diag_handoff *H = (VOID *)(UINTN)Base;
  UINT64 Mailbox = H->mailbox;
  UINT64 Begin, Hz;
  // No EFI services from here. A successful CPU_ON transfers USB ownership
  // even if the monitor does not acknowledge. Never start two controllers.
  *(UINT32 *)(UINTN)(Mailbox + 8) = NX_DIAG_COOKIE;
  DarwinFlush (Mailbox, 0x10100);
  DarwinFlush (Base, EFI_PAGES_TO_SIZE (NX_DIAG_PAGES));
  register UINT64 Function __asm__ ("x0") = 0xc4000003;
  register UINT64 Affinity __asm__ ("x1") = 0x100;
  register UINT64 Vector __asm__ ("x2") = Base + NX_DIAG_HEADER;
  register UINT64 Context __asm__ ("x3") = 0;
  __asm__ volatile ("dsb sy\n\tic ialluis\n\tdsb sy\n\tisb\n\tsmc #0\n\tisb"
    : "+r" (Function), "+r" (Affinity), "+r" (Vector), "+r" (Context)
    : : "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory");
  if ((INT32)Function != 0) {
    *(UINT32 *)(UINTN)(Mailbox + 8) = 0;
    return 0;
  }
  Begin = READ_SYSREG (cntvct_el0);
  Hz = READ_SYSREG (cntfrq_el0);
  do {
    __asm__ volatile ("dc ivac, %0\n\tdsb sy" :: "r" (Base) : "memory");
    if (H->ready == NX_DIAG_COOKIE) { break; }
  } while (READ_SYSREG (cntvct_el0) - Begin < 3 * Hz);
  return Mailbox;
}
