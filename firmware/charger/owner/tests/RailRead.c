// SPDX-License-Identifier: BSD-2-Clause-Patent
// Anonymous Linux pages only. No physical memory, device mapping or firmware.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#undef NULL
#include <Uefi.h>
STATIC BOOLEAN Readable (UINTN Address);
#include "NxRailRead.h"

static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
static EFI_TPL tpl = TPL_APPLICATION;
static UINT8 *source;
static unsigned calls, pools, cases, denied;
static enum {
  Normal, Split, Merged, AllocFail, BadMap, WrongVersion, BadStride, Truncated, Oversize,
  WrongType, Protected, Runtime, Gap, Overlap, Overflow, Unaligned, Empty, Change, BadDb
} fault;

static VOID protect (int mode)
{
  assert (mprotect (source, NX_RAIL_DB_BYTES, mode) == 0);
}

STATIC BOOLEAN
Readable (UINTN Address)
{
  assert (tpl == TPL_NOTIFY && calls < 64);
  assert (Address == NX_RAIL_DB_BASE + (calls % 32) * 4096);
  if (calls == 32) {
    if (fault == Change) {
      // A simulated peer changes the final byte between copies.
      protect (PROT_READ | PROT_WRITE);
      source[NX_RAIL_DB_BYTES - 1] ^= 1;
    }
    protect (PROT_NONE);
  }
  if (++calls == denied) return FALSE;
  // A premature load or any store by the reader faults the host test.
  if (calls % 32 == 0) protect (PROT_READ);
  return TRUE;
}

EFI_TPL EfiGetCurrentTpl (void) { return tpl; }
VOID *AllocatePool (UINTN bytes)
{
  assert (!pools && tpl == TPL_APPLICATION && bytes == 0x50000);
  if (fault == AllocFail) return NULL;
  ++pools;
  return malloc (bytes);
}
VOID FreePool (VOID *p)
{
  assert (tpl == TPL_APPLICATION && pools == 1 && p);
  --pools;
  free (p);
}
INTN CompareMem (CONST VOID *a, CONST VOID *b, UINTN n)
{
  assert (tpl == TPL_APPLICATION && a != source && b != source && a != b && n == 0x20000);
  return memcmp (a, b, n);
}
static EFI_TPL enter (EFI_TPL level)
{
  assert (tpl == TPL_APPLICATION && level == TPL_NOTIFY);
  tpl = level;
  return TPL_APPLICATION;
}
static VOID leave (EFI_TPL old)
{
  assert (tpl == TPL_NOTIFY && old == TPL_APPLICATION);
  tpl = old;
}
static EFI_STATUS memory (UINTN *bytes, EFI_MEMORY_DESCRIPTOR *map, UINTN *key,
                          UINTN *step, UINT32 *version)
{
  assert (tpl == TPL_NOTIFY && *bytes == SIZE_64KB);
  *step = sizeof *map + 8;
  *bytes = 2 * *step;
  *key = 7;
  *version = EFI_MEMORY_DESCRIPTOR_VERSION;
  EFI_MEMORY_DESCRIPTOR *next = (VOID *)((UINT8 *)map + *step);
  *map = (EFI_MEMORY_DESCRIPTOR){.Type=EfiReservedMemoryType, .PhysicalStart=NX_RAIL_DB_BASE,
                                 .NumberOfPages=32, .Attribute=EFI_MEMORY_UC | EFI_MEMORY_XP};
  *next = (EFI_MEMORY_DESCRIPTOR){.Type=EfiMemoryMappedIO, .NumberOfPages=1,
                                  .PhysicalStart=NX_RAIL_DB_BASE + NX_RAIL_DB_BYTES};
  switch (fault) {
  case Split:
    *next = *map;
    next->PhysicalStart += 4096;
    next->NumberOfPages = 31;
    map->NumberOfPages = 1;
    break;
  case Merged:
    map->PhysicalStart -= 4096;
    map->NumberOfPages = 34;
    next->PhysicalStart += 4096;
    break;
  case BadMap: return EFI_BUFFER_TOO_SMALL;
  case WrongVersion: ++*version; break;
  case BadStride: *step = 0; break;
  case Truncated: --*bytes; break;
  case Oversize: *bytes = SIZE_64KB + 1; break;
  case WrongType: map->Type = EfiConventionalMemory; break;
  case Protected: map->Attribute |= EFI_MEMORY_RP; break;
  case Runtime: map->Attribute |= EFI_MEMORY_RUNTIME; break;
  case Gap: --map->NumberOfPages; break;
  case Overlap: *next = *map; break;
  case Overflow: map->NumberOfPages = MAX_UINT64; break;
  case Unaligned: ++map->PhysicalStart; break;
  case Empty: map->NumberOfPages = 0; break;
  default: break;
  }
  return EFI_SUCCESS;
}

static void check (BOOLEAN want, unsigned pages)
{
  UINT32 output[23];
  memset (output, 0xab, sizeof output);
  calls = 0;
  protect (PROT_NONE);
  assert (NxRailAddresses (output, 22) == want);
  assert (!pools && tpl == TPL_APPLICATION && calls == pages);
  for (unsigned i = 0; i < 23; ++i) {
    UINT32 expected = want && i < 22 ? 0x40000 + 16 * (i / 2) + 4 * (i % 2) : 0xabababab;
    assert (output[i] == expected);
  }
  ++cases;
}

int main (void)
{
  services.GetMemoryMap = memory;
  services.RaiseTPL = enter;
  services.RestoreTPL = leave;
  source = mmap ((void *)(UINTN)NX_RAIL_DB_BASE, NX_RAIL_DB_BYTES, PROT_READ | PROT_WRITE,
                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
  assert ((UINTN)source == NX_RAIL_DB_BASE);
  static const char keys[][8] = {"ldob15","ldoc3","ldok6","smpc1","smpc3","smpc6",
                                 "smpc2","smpi4","ldom5","ldom1","ldoi2"};
  memcpy (source + 4, "\xdb\x30\x03\x0c", 4);
  source[8] = 4;
  source[14] = 11;
  for (UINT32 i = 0; i < 11; ++i) {
    UINT32 base = 0x40000 + 16 * i;
    memcpy (source + 144 + 24 * i, keys[i], 8);
    memcpy (source + 160 + 24 * i, &base, 4);
  }
  for (fault = Normal; fault <= Merged; ++fault) check (TRUE, 64);
  for (fault = AllocFail; fault <= Empty; ++fault) check (FALSE, 0);
  fault = Normal;
  for (denied = 1; denied <= 64; ++denied) check (FALSE, denied);
  denied = 0;
  fault = Change;
  check (FALSE, 64);
  fault = BadDb;
  protect (PROT_READ | PROT_WRITE);
  source[4] = 0;
  check (FALSE, 64);
  UINT32 out[22];
  assert (!NxRailAddresses (NULL, 22) && !NxRailAddresses (out, 21));
  assert (!NxRailAddresses ((UINT32 *)source, 22));
  tpl = TPL_CALLBACK;
  assert (!NxRailAddresses (out, 22) && !pools);
  assert (!munmap (source, NX_RAIL_DB_BYTES));
  printf ("NX769J CmdDB capture: %u host cases, 64 page denials, 4 argument/TPL checks\n", cases);
  return 0;
}
