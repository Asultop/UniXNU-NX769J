/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Single boot CPU until the observer starts. No services, MMIO or heap. */
#pragma once
STATIC UINT64 mNxBeginTicks[17], mNxPaintTicks;
STATIC UINTN mNxSparseSaved, mNxFilesetSaved;

STATIC VOID NxRecordStep (UINTN Stage)
{
  if (Stage && Stage <= 17 && !mNxBeginTicks[Stage - 1])
    mNxBeginTicks[Stage - 1] = READ_SYSREG (cntvct_el0);
}

STATIC CHAR8 *NxTimeText (CHAR8 *Out, CONST CHAR8 *Text)
{
  while (*Text) *Out++ = *Text++;
  return Out;
}

STATIC CHAR8 *NxTimeNumber (CHAR8 *Out, UINT64 Value)
{
  CHAR8 Words[20];
  UINTN Count = 0;
  do {
    Words[Count++] = (CHAR8)('0' + Value % 10);
    Value /= 10;
  } while (Value);
  while (Count) *Out++ = Words[--Count];
  return Out;
}

// Append to the existing log before NxStartObserver flushes the block.
// Unreached optional stages remain zero. Omit the line if it will not fit.
STATIC VOID NxRecordTiming (CHAR8 *Log, UINTN Bytes)
{
  UINTN Used = 0;
  while (Used < Bytes && Log[Used]) ++Used;
  // 21 unsigned values, 16 commas and fewer than 72 literal bytes.
  if (Bytes - Used < 512 || !mNxBeginTicks[0] || !mNxBeginTicks[16]) return;
  CHAR8 *P = NxTimeText (Log + Used, "NX769J EFI PRELINK hz=");
  P = NxTimeNumber (P, READ_SYSREG (cntfrq_el0));
  P = NxTimeText (P, " paint=");
  P = NxTimeNumber (P, mNxPaintTicks);
  P = NxTimeText (P, " sparse=");
  P = NxTimeNumber (P, mNxSparseSaved);
  P = NxTimeText (P, " fileset=");
  P = NxTimeNumber (P, mNxFilesetSaved);
  P = NxTimeText (P, " ticks=");
  for (UINTN I = 0; I < 17; ++I) {
    if (I) *P++ = ',';
    P = NxTimeNumber (P, mNxBeginTicks[I]);
  }
  P = NxTimeText (P, "\r\n");
  *P = 0;
}
