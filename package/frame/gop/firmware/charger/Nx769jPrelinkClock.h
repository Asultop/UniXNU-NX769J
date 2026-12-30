/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* The offset belongs to this request's validated /chosen node. */
#pragma once
#include "Nx769jClock.h"
STATIC_ASSERT(sizeof(struct nx_boot_clock)==40, "NX769J clock ABI");
STATIC UINTN mNxClockOffset;

STATIC BOOLEAN NxStampClock (VOID *Tree, UINTN Bytes)
{
  struct nx_boot_clock Stamp;
  EFI_TIME Time = {0};
  UINT64 Hz;
  if (mNxClockOffset > Bytes || Bytes - mNxClockOffset < sizeof(Stamp)) return FALSE;
  UINT8 *Slot = (UINT8 *)Tree + mNxClockOffset;
  CopyMem(&Stamp, Slot, sizeof(Stamp));
  if (Stamp.version != 1 || !IsZeroBuffer(Slot,24) ||
      ((Stamp.utc_at_sample == 0) != (Stamp.rtc_at_sample == 0)) ||
      (Stamp.utc_at_sample && (Stamp.utc_at_sample < 1704067200ULL ||
       Stamp.utc_at_sample >= 4102444800ULL || Stamp.rtc_at_sample == MAX_UINT32))) return FALSE;
  if (!gST->RuntimeServices || !gST->RuntimeServices->GetTime) {
    Stamp.status = NX_TIME_NO_SERVICE;
  } else if (EFI_ERROR(gST->RuntimeServices->GetTime(&Time,NULL))) {
    Stamp.status = NX_TIME_READ_FAILED;
  } else {
    __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(Stamp.ticks) :: "memory");
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(Hz));
    Stamp.hz = (UINT32)Hz;
    Stamp.zone = Time.TimeZone;
    Stamp.seconds = nx_boot_epoch(Time.Year,Time.Month,Time.Day,Time.Hour,Time.Minute,Time.Second,Time.TimeZone);
    Stamp.status = Stamp.seconds && Hz && Hz <= MAX_UINT32 ? NX_TIME_OK : NX_TIME_INVALID;
  }
  CopyMem(Slot,&Stamp,sizeof(Stamp));
  return TRUE;
}
