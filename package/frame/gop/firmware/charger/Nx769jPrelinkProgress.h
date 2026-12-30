/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Included by the staged DarwinBoot driver only. No USB or CPU ownership. */
#pragma once
#define NX_FILESET_FULLSCREEN 1
#include "Nx769jBootLog.h"
#include "Nx769jPrelinkCopy.h"
#include "Nx769jPrelinkTiming.h"
#include "iso_font.c"

STATIC struct nx_boot_log mNxLog;
STATIC volatile UINT32 *mNxPixels;
STATIC CONST CHAR8 *mNxTitle;
STATIC UINTN mNxStage;
STATIC UINT32 mNxDrawn;

STATIC BOOLEAN NxPortrait (CONST UINT64 Video[6]) {
  return Video[0] == 0xe3940000ULL && Video[1] == 1 && Video[2] == 4464 &&
         Video[3] == NX_BOOT_WIDTH && Video[4] == NX_BOOT_HEIGHT && Video[5] == 32;
}

// After the final map this path uses only the existing mapping, local
// storage and the in-image font. A retry never calls a GOP service.
STATIC VOID NxPaint (BOOLEAN Fault) {
  if (mNxPixels == NULL) return;
  UINT64 Begin = READ_SYSREG (cntvct_el0);
  for (UINT32 Y = 0; Y < NX_BOOT_HEIGHT; ++Y) {
    if (!nx_loader_dirty_row(Y, mNxDrawn, mNxLog.serial, (unsigned)mNxStage, Fault)) continue;
    nx_boot_row(mNxPixels + Y * NX_BOOT_WIDTH, iso_font, &mNxLog, Y, mNxTitle, (unsigned)mNxStage, Fault);
  }
  __asm__ volatile ("dsb sy" ::: "memory");
  mNxDrawn = mNxLog.serial;
  mNxPaintTicks += READ_SYSREG (cntvct_el0) - Begin;
}

STATIC VOID NxStep (UINTN Stage, CONST CHAR8 *Title) {
  NxRecordStep (Stage);
  if (mNxPixels == NULL) return;
  mNxTitle = Title;
  mNxStage = Stage;
  nx_boot_line(&mNxLog, Title);
  NxPaint(FALSE);
}

STATIC VOID NxBegin (VOID) {
  UINT64 Video[6];
  ZeroMem (mNxBeginTicks, sizeof(mNxBeginTicks));
  mNxPaintTicks = mNxSparseSaved = mNxFilesetSaved = 0;
  NxRecordStep (1);
  mNxPixels = NULL;
  mNxDrawn = 0;
  if (EFI_ERROR(ReadBootVideo(Video)) || !NxPortrait(Video)) return;
  ZeroMem(&mNxLog, sizeof(mNxLog));
  mNxPixels = (volatile UINT32 *)(UINTN)Video[0];
  NxStep(1, "01 DARWINBOOT  /  CHECK BOOT REQUEST");
}

// Retain the original Print calls on QEMU and on any unfamiliar display.
// The physical panel sees the same diagnostics via the shared ring.
STATIC VOID NxPrintLine (CONST CHAR16 *Format, ...) {
  VA_LIST Args;
  CHAR16 Line[1024];
  VA_START(Args, Format);
  UINTN Count = UnicodeVSPrint(Line, sizeof(Line), Format, Args);
  VA_END(Args);
  for (UINTN I = 0; I < Count; ++I) {
    nx_log_byte(&mNxLog, (UINT8)(Line[I] < 128 ? Line[I] : '?'));
  }
  if (mNxLog.length) nx_log_byte(&mNxLog, '\n');
  if (mNxDrawn != mNxLog.serial) NxPaint(FALSE);
}
#define NxPrint(...) do { if (mNxPixels) NxPrintLine(__VA_ARGS__); else Print(__VA_ARGS__); } while (0)

STATIC EFI_STATUS NxRefuse (EFI_STATUS Status) {
  if (mNxPixels) {
    CHAR8 Line[] = "DARWINBOOT ERROR  /  0x0000000000000000";
    for (UINTN I = 0; I < 16; ++I)
      Line[sizeof(Line) - 2 - I] = "0123456789ABCDEF"[(Status >> (4 * I)) & 15];
    nx_boot_line(&mNxLog, Line);
    NxPaint(TRUE);
  }
  return Status;
}
