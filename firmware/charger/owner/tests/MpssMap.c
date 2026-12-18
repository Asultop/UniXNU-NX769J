// SPDX-License-Identifier: BSD-2-Clause-Patent
// Cross-compile the same header used by the host tests without libc.
#ifdef MPSS_FIRMWARE
#ifdef MPSS_PAGES
#include "../NxMpssPages.h"
EFI_PHYSICAL_ADDRESS
ProbeReserve (VOID)
{
  return NxMpssReservePages ();
}
BOOLEAN
ProbeReport (CONST VOID *Map, UINTN Bytes, UINTN Step, EFI_PHYSICAL_ADDRESS Base,
             NX_MPSS_RECORD *Record, UINT64 Generation)
{
  UINT32 Mask = NxMpssMapMask (Map, Bytes, Step);
  BOOLEAN Held = NxMpssPagesHeld (Map, Bytes, Step, Base);
  return NxMpssPublish (Record, Generation, Held ? Base : 0, Mask) && NxMpssUsable (Record);
}
#else
#include "../NxMpssMap.h"
UINT32
ProbeMpssMap (CONST VOID *Map, UINTN Bytes, UINTN Step)
{
  return NxMpssMapMask (Map, Bytes, Step);
}
#endif
#else
#include <assert.h>
#include <stdio.h>
#include <string.h>
#undef NULL
#include "../NxMpssPages.h"

typedef EFI_MEMORY_DESCRIPTOR DESC;
typedef struct { DESC D; UINT64 extra; } PADDED;
static PADDED initial[7], test[16];
static unsigned cases;
static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
static EFI_PHYSICAL_ADDRESS offered;
static EFI_STATUS reply;
static unsigned allocated, freed, heldCases;

static EFI_STATUS allocate (EFI_ALLOCATE_TYPE mode, EFI_MEMORY_TYPE type, UINTN pages,
                            EFI_PHYSICAL_ADDRESS *base)
{
  assert (mode == AllocateMaxAddress && type == EfiReservedMemoryType && pages == 5);
  assert (*base == 0xd7cbffff && !allocated++);
  *base = offered;
  return reply;
}
static EFI_STATUS release (EFI_PHYSICAL_ADDRESS base, UINTN pages)
{
  assert (allocated == 1 && reply == EFI_SUCCESS && base == offered && pages == 5 && !freed++);
  return EFI_SUCCESS;
}

static void allocation (UINT64 base, EFI_STATUS status, BOOLEAN accepted)
{
  offered = base;
  reply = status;
  allocated = freed = 0;
  assert (NxMpssReservePages () == (accepted ? base : 0));
  assert (allocated == 1 && freed == (!accepted && status == EFI_SUCCESS));
}

static DESC reserved (UINT64 address, UINT64 pages)
{
  return (DESC){ .Type = EfiReservedMemoryType, .PhysicalStart = address,
                 .NumberOfPages = pages, .Attribute = EFI_MEMORY_UC };
}
static void check (unsigned count, unsigned want)
{
  PADDED before[16];
  memcpy (before, test, sizeof before);
  assert (NxMpssMapMask (test, sizeof *test * count, sizeof *test) == want);
  assert (!memcmp (before, test, sizeof before));
  ++cases;
}
static void reset (void)
{
  memset (test, 0, sizeof test);
  memcpy (test, initial, sizeof initial);
}

static void held (UINT64 base, unsigned count, BOOLEAN want)
{
  PADDED before[16];
  memcpy (before, test, sizeof before);
  assert (NxMpssPagesHeld (test, count * sizeof *test, sizeof *test, base) == want);
  assert (!memcmp (before, test, sizeof before));
  ++heldCases;
}

static void pages (void)
{
  UINT64 base = 0xb8000000, top = 0xd7cbb000;
  services.AllocatePages = allocate;
  services.FreePages = release;
  allocation (base, EFI_ACCESS_DENIED, FALSE);
  allocation (base, EFI_OUT_OF_RESOURCES, FALSE);
  allocation (base, EFI_WARN_UNKNOWN_GLYPH, FALSE);
  allocation (base, EFI_SUCCESS, TRUE);
  allocation (top, EFI_SUCCESS, TRUE);
  UINT64 invalid[] = {0, base - 4096, base + 1, top + 4096, 0x100000000ULL, MAX_UINT64 - 4095};
  for (unsigned i = 0; i < ARRAY_SIZE (invalid); ++i)
    allocation (invalid[i], EFI_SUCCESS, FALSE);
  // No service calls are allowed from the final map through publication.
  gBS = NULL;
  reset ();
  DESC *d = &test[7].D;
  *d = reserved (base, 4);
  d->Attribute = EFI_MEMORY_WB;
  held (base, 8, FALSE); // Legacy four-page coverage omits the exchange page.
  d->NumberOfPages = 5;
  held (base, 8, TRUE);
  for (unsigned i = 0; i < ARRAY_SIZE (invalid); ++i) held (invalid[i], 8, FALSE);
  d->PhysicalStart = top;
  held (top, 8, TRUE);
  d->PhysicalStart = base;
  d->Attribute = EFI_MEMORY_WB | EFI_MEMORY_XP;
  held (base, 8, TRUE);
  d->Attribute = EFI_MEMORY_UC;
  held (base, 8, FALSE);
  // Mu can report several cache capabilities. Sweep unknown bits too.
  UINT64 allowed = EFI_MEMORY_UC | EFI_MEMORY_WC | EFI_MEMORY_WT |
                   EFI_MEMORY_WB | EFI_MEMORY_UCE | EFI_MEMORY_XP;
  for (unsigned i = 0; i < 64; ++i) {
    UINT64 flag = 1ULL << i;
    d->Attribute = EFI_MEMORY_WB | flag;
    held (base, 8, (flag & allowed) != 0);
  }
  d->Attribute = allowed;
  held (base, 8, TRUE);
  d->Attribute = EFI_MEMORY_WB;
  d->Type = EfiBootServicesData;
  held (base, 8, FALSE);
  d->Type = EfiReservedMemoryType;
  d->VirtualStart = base;
  held (base, 8, FALSE);
  d->VirtualStart = 0;
  d->NumberOfPages = 4;
  held (base, 8, FALSE);
  test[8].D = *d;
  test[8].D.NumberOfPages = 1;
  held (base, 9, FALSE); // duplicated first page and missing last
  test[8].D.PhysicalStart += 4 * 4096;
  held (base, 9, TRUE);
  test[9] = test[8];
  held (base, 10, FALSE);
  d->NumberOfPages = 2;
  held (base, 9, FALSE); // hole in the middle
  d->NumberOfPages = 8;
  held (base, 8, TRUE); // merged
  assert (!NxMpssPagesHeld (NULL, sizeof test, sizeof *test, base));
  assert (!NxMpssPagesHeld (test, sizeof test - 1, sizeof *test, base));
  assert (!NxMpssPagesHeld (test, sizeof test, 0, base));
  printf ("NX769J MPSS scratch: 11 allocation cases, %u map checks and 3 invalid inputs\n", heldCases);
}

static void publication (void)
{
  UINT64 base = 0xb8000000;
  NX_MPSS_RECORD pristine = {.Tag = NX_MPSS_TAG}, box = pristine;
  assert (sizeof box == 32 && !memcmp (&box, "NX9MPSS2", 8));
  box.Tag = 0x315353504d39584eULL;
  assert (!NxMpssVacant (&box) && !NxMpssPublish (&box, 9, base, 127));
  box = pristine;
  assert (NxMpssVacant (&box) && !NxMpssUsable (&box));
  assert (!NxMpssVacant (NULL) && !NxMpssUsable (NULL) && !NxMpssPublish (NULL, 9, base, 127));
  assert (!NxMpssPublish (&box, 0, base, 127));
  assert (!NxMpssPublish (&box, 9, base + 1, 127));
  assert (!NxMpssPublish (&box, 9, 0x100000000ULL, 127));
  assert (!NxMpssPublish (&box, 9, base, 128));
  assert (!memcmp (&box, &pristine, sizeof box));
  for (unsigned byte = 0; byte < sizeof box; ++byte) {
    box = pristine;
    ((UINT8 *)&box)[byte] ^= 1;
    NX_MPSS_RECORD before = box;
    assert (!NxMpssVacant (&box) && !NxMpssPublish (&box, 9, base, 127));
    assert (!memcmp (&box, &before, sizeof box));
  }
  for (unsigned mask = 0; mask <= 127; ++mask) {
    for (unsigned ready = 0; ready <= 1; ++ready) {
      box = pristine;
      UINT64 metadata = ready ? base : 0;
      assert (NxMpssPublish (&box, 9, metadata, mask));
      assert (box.Generation == 9 && box.Metadata == metadata && box.Mask == mask && box.Published == 1);
      assert (!NxMpssVacant (&box) && NxMpssUsable (&box) == (mask == 127 && ready));
      NX_MPSS_RECORD before = box;
      assert (!NxMpssPublish (&box, 9, base, 127) && !NxMpssPublish (&box, 10, base, 127));
      assert (!memcmp (&box, &before, sizeof box));
    }
  }
  assert (NxMpssUsable (&box));
  box.Published = 2;
  assert (!NxMpssUsable (&box));
  box.Published = 1;
  box.Generation = 0;
  assert (!NxMpssUsable (&box));
  printf ("NX769J MPSS record: 32 nonvacant byte checks, 256 reports, 512 replay refusals\n");
}

int main (void)
{
  enum { All = 127 };
  UINT32 layout[7][2];
  assert (fread (layout, sizeof layout, 1, stdin) == 1 && getchar () == EOF);
  for (unsigned i = 0; i < 7; ++i) {
    initial[i].D = reserved (layout[i][0], layout[i][1] / 4096);
    initial[i].extra = MAX_UINT64;
  }
  reset ();
  check (7, All);
  assert (!NxMpssMapMask (NULL, sizeof initial, sizeof *test));
  assert (!NxMpssMapMask (test, 0, sizeof *test));
  assert (!NxMpssMapMask (test, sizeof initial, 0));
  assert (!NxMpssMapMask (test, sizeof initial, 8));
  assert (!NxMpssMapMask (test, 41 * 7, 41));
  assert (!NxMpssMapMask (test, sizeof initial - 1, sizeof *test));
  assert (!NxMpssMapMask ((UINT8 *)test + 1, sizeof initial, sizeof *test));
  assert (!NxMpssMapMask (test, MAX_UINTN, sizeof *test));
  assert (!NxMpssMapMask ((VOID *)(MAX_UINTN - 7), sizeof initial, sizeof *test));

  // A single output descriptor can span adjacent regions and the IPA
  // image gap. Descriptors outside the seven intervals do not grant bits.
  test[0].D = reserved (0x86b00000, (0x9b09a000 - 0x86b00000) / 4096);
  test[1] = initial[5];
  test[2] = initial[4];
  test[3].D = reserved (0x9b09a000, 1);
  test[3].D.Type = EfiRuntimeServicesCode;
  test[3].D.Attribute = EFI_MEMORY_WB | EFI_MEMORY_RUNTIME;
  check (4, All);
  test[4].D = reserved (0x9afff000, 2);
  check (5, All ^ 3);
  test[4].D = reserved (0x8b3ff000, 2);
  check (5, All ^ 12);
  test[4].D = reserved (0x8bbff000, 2);
  check (5, All ^ 9);

  for (unsigned i = 0; i < 7; ++i) {
    unsigned without = All ^ (1U << i);
    reset ();
    test[0] = initial[i];
    check (1, 1U << i);
    reset ();
    test[i] = initial[6];
    check (6, without);
    reset ();
    DESC *d = &test[i].D;
    d->Attribute |= EFI_MEMORY_XP;
    check (7, All);
    d->Attribute = 0;
    check (7, without);
    for (unsigned j = 0; j < 64; ++j) {
      UINT64 flag = 1ULL << j;
      d->Attribute = EFI_MEMORY_UC | flag;
      check (7, (flag == EFI_MEMORY_UC || flag == EFI_MEMORY_XP) ? All : without);
    }
    for (unsigned type = 1; type < EfiMaxMemoryType; ++type) {
      d->Attribute = EFI_MEMORY_UC;
      d->Type = type;
      check (7, without);
    }
    d->Type = MEMORY_TYPE_OEM_RESERVED_MIN;
    check (7, without);
    d->Type = MEMORY_TYPE_OS_RESERVED_MIN;
    check (7, without);
    reset ();
    test[7] = initial[i];
    check (8, without);
    test[7].D.Type = EfiBootServicesData;
    check (8, without);
    --d->NumberOfPages;
    check (7, without);
    // Same number of pages overall but first page duplicated, last missing.
    test[7].D = reserved (d->PhysicalStart, 1);
    check (8, without);
    // Last fragment first, then the gap closed by a middle fragment.
    UINT64 base = d->PhysicalStart;
    test[7].D = reserved (base + 4096 * d->NumberOfPages, 1);
    check (8, All);
    test[8].D = reserved (base + 4096, d->NumberOfPages - 1);
    d->NumberOfPages = 1;
    check (9, All);
    test[8].D.NumberOfPages--;
    check (9, without);
    test[8].D.NumberOfPages += 2;
    check (9, without);
    reset ();
    d->NumberOfPages = 0;
    check (7, 0);
    d->NumberOfPages = MAX_UINT64;
    check (7, 0);
    reset ();
    d->PhysicalStart++;
    check (7, 0);
    reset ();
    d->VirtualStart = d->PhysicalStart;
    check (7, 0);
    reset ();
    d->Type = EfiMaxMemoryType;
    check (7, 0);
  }
  reset ();
  test[7].D = reserved (MAX_UINT64 - 4095, 1);
  check (8, 0);
  test[7].D = reserved (0x100000000ULL + 0x8bc00000, 1);
  check (8, All);
  test[7].D.VirtualStart = 0x8bc00000;
  check (8, 0);

  // Exercise the exact 40-byte stride and every individual target page.
  static DESC single[90000];
  unsigned used = 0;
  for (unsigned i = 0; i < 7; ++i) {
    DESC d = initial[i].D;
    for (UINT64 p = 0; p < d.NumberOfPages; ++p) {
      assert (used < ARRAY_SIZE (single));
      single[used++] = reserved (d.PhysicalStart + 4096 * p, 1);
    }
  }
  assert (NxMpssMapMask (single, used * sizeof *single, sizeof *single) == All);
  pages ();
  publication ();
  printf ("NX769J MPSS map: %u map cases, 9 invalid inputs, %u individual pages, no physical reads\n",
          cases, used);
  return 0;
}
#endif
