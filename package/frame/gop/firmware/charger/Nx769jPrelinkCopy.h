/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Called only after the original DBRDISK1 and Mach-O checks, respectively.
 * Neither path changes the copy source, size, order or signed digest. */
#pragma once

STATIC UINTN
NxSparseClear (VOID *Target, UINTN Expanded, CONST VOID *Image, UINTN Bytes)
{
  CONST UINT8 *Data = Image;
  UINTN End = 0, Copied = 0;
  if (Bytes < 32 || Expanded > KERNEL_LIMIT) goto Full;
  UINT64 Count = ReadUnaligned64 ((CONST UINT64 *)(Data + 24));
  if (!Count || Count > 65536 || Count > (Bytes - 32) / 16) goto Full;
  UINTN Payload = Bytes - 32 - Count * 16;
  for (UINTN I = 0; I < Count; ++I) {
    UINT64 At = ReadUnaligned64 ((CONST UINT64 *)(Data + 32 + I * 16));
    UINT64 Size = ReadUnaligned64 ((CONST UINT64 *)(Data + 40 + I * 16));
    if (At < End || At > Expanded || !Size || Size > Expanded - At ||
        ((At | Size) & EFI_PAGE_MASK) || Size > Payload - Copied) goto Full;
    if (At > End) ZeroMem ((UINT8 *)Target + End, At - End);
    End = At + Size;
    Copied += Size;
  }
  if (Copied != Payload) goto Full;
  if (Expanded > End) ZeroMem ((UINT8 *)Target + End, Expanded - End);
  return Copied;
Full:
  ZeroMem (Target, Expanded);
  return 0;
}

STATIC UINTN
NxFilesetClear (VOID *Target, UINTN Used, CONST KERNEL *Kernel, UINTN ImageSize)
{
  // Load commands can be out of address order. Prove exact coverage of
  // [0, ImageSize) by walking offsets, including the final native segments.
  UINTN End = 0;
  if (!ImageSize || ImageSize > Used || !Kernel->Count || Kernel->Count > MAX_SEGMENTS ||
      Kernel->End < Kernel->Base || Kernel->End - Kernel->Base != ImageSize) goto Full;
  for (UINTN N = 0; N < Kernel->Count; ++N) {
    UINTN I = 0;
    while (I < Kernel->Count && Kernel->Segments[I].FileOffset != End) ++I;
    if (I == Kernel->Count) goto Full;
    CONST SEGMENT *Seg = &Kernel->Segments[I];
    if (!Seg->FileSize || Seg->FileSize != Seg->Size || Seg->FileSize > ImageSize - End ||
        Seg->Address < Kernel->Base || Seg->Address - Kernel->Base != End) goto Full;
    End += Seg->FileSize;
  }
  if (End != ImageSize) goto Full;
  // Always clear boot_args, all remaining sections and alignment gaps.
  if (Used > End) ZeroMem ((UINT8 *)Target + End, Used - End);
  return End;
Full:
  ZeroMem (Target, Used);
  return 0;
}
