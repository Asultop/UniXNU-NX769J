// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef _M_ARM64
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#undef NULL
#endif
#include "../NxRailSnapshot.h"

#ifdef _M_ARM64
EFI_STATUS
CompileSnapshot (EFI_LOADED_IMAGE_PROTOCOL *Image, CONST VOID *Interface,
                 CONST UINT8 *Pe, UINT32 *Addresses, NX_RAIL_SAMPLE *Samples)
{
  return NxRailSnapshot (Image, Interface, Pe, SIZE_64KB, Addresses, 22, Samples);
}
#else
static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
EFI_HANDLE gImageHandle = &services;
static EFI_LOADED_IMAGE_PROTOCOL image;
static EFI_TPL tpl = TPL_APPLICATION;
static UINT8 pe[SIZE_64KB];
static _Alignas(4096) UINT8 loaded[SIZE_64KB], pool[4096];
static UINT32 keys[3] = { 0x41000, 0x41004, 0x41008 };
static NX_RAIL_SAMPLE samples[3], empty[3];
static unsigned cases, allocations, mapFailure, failAlloc, unstable;
static UINT32 *rows, *drv;

INTN CompareMem (const void *a, const void *b, UINTN n)
{
  if (unstable && a == samples && n == sizeof samples) return 1;
  return memcmp (a, b, n);
}
void *ZeroMem (void *p, UINTN n) { return memset (p, 0, n); }
void *CopyMem (void *p, const void *q, UINTN n) { return memmove (p, q, n); }
UINT64 LShiftU64 (UINT64 v, UINTN n) { return v << n; }
EFI_TPL EfiGetCurrentTpl (void) { return tpl; }
void *AllocatePool (UINTN n)
{
  assert (tpl == TPL_APPLICATION && !allocations);
  if (failAlloc) return NULL;
  ++allocations;
  return malloc (n);
}
void FreePool (void *p) { assert (tpl == TPL_APPLICATION && allocations-- == 1); free (p); }
static EFI_TPL raise (EFI_TPL n)
{
  assert (tpl == TPL_APPLICATION && n == TPL_NOTIFY);
  tpl = n;
  return TPL_APPLICATION;
}
static VOID restore (EFI_TPL n)
{
  assert (tpl == TPL_NOTIFY && n == TPL_APPLICATION);
  tpl = n;
}
static EFI_STATUS memory (UINTN *bytes, EFI_MEMORY_DESCRIPTOR *map, UINTN *key,
                          UINTN *step, UINT32 *version)
{
  assert (tpl == TPL_NOTIFY && *bytes >= sizeof *map);
  *map = (EFI_MEMORY_DESCRIPTOR){ .Type = EfiBootServicesData, .PhysicalStart = (UINTN)pool,
                                  .NumberOfPages = 1 };
  *key = 1;
  *step = *bytes = sizeof *map;
  *version = EFI_MEMORY_DESCRIPTOR_VERSION;
  switch (mapFailure) {
  case 1: return EFI_BUFFER_TOO_SMALL;
  case 2: map->Type = EfiMemoryMappedIO; break;
  case 3: map->Attribute = EFI_MEMORY_RP; break;
  case 4: *step = 0; break;
  case 5: map->NumberOfPages = MAX_UINT64; break;
  case 6: *bytes = SIZE_64KB + 1; break;
  case 7: map->NumberOfPages = 0; break;
  }
  return EFI_SUCCESS;
}
static void pointer (void *p, UINTN value) { memcpy (p, &value, 8); }
static UINT32 *block (UINTN offset, UINT32 bytes)
{
  UINT8 *head = pool + offset;
  UINTN size = 40 + ((bytes + 11) & ~7U);
  memcpy (head, "phd0", 4);
  head[8] = EfiBootServicesData;
  pointer (head + 16, size);
  memcpy (head + 24, &bytes, 4);
  memcpy (head + size - 16, "ptal", 4);
  pointer (head + size - 8, size);
  return (UINT32 *)(head + 28);
}
static void check (EFI_STATUS want)
{
  EFI_TPL old = tpl;
  memset (samples, 0xab, sizeof samples);
  EFI_STATUS status = NxRailSnapshot (&image, loaded + 0xe108, pe, sizeof pe, keys, 3, samples);
  assert (status == want && !allocations && old == tpl);
  if (status != EFI_SUCCESS) assert (!memcmp (samples, empty, sizeof samples));
  ++cases;
}

int main (void)
{
  assert (fread (pe, 1, sizeof pe, stdin) == sizeof pe);
  memcpy (loaded, pe, sizeof pe);
  pointer (loaded + 0xe158, (UINTN)(loaded + 0x188c));
  services.RaiseTPL = raise;
  services.RestoreTPL = restore;
  services.GetMemoryMap = memory;
  image = (EFI_LOADED_IMAGE_PROTOCOL){ .ParentHandle = gImageHandle, .ImageBase = loaded,
    .ImageSize = sizeof loaded, .ImageCodeType = EfiBootServicesCode, .ImageDataType = EfiBootServicesData };
  check (EFI_COMPROMISED_DATA);
  loaded[0xe3c8] = 1;
  check (EFI_SUCCESS);
  assert (samples[0].State == NxRailAbsent && samples[2].Address == keys[2]);
  rows = block (0, 48);
  drv = block (256, 72);
  loaded[0xe3cc] = 2;
  pointer (loaded + 0xe3d0, (UINTN)rows);
  rows[0] = keys[0];
  rows[6] = keys[2];
  pointer (rows + 2, (UINTN)drv);
  drv[0] = 2;
  drv[4] = drv[7] = 1;
  check (EFI_SUCCESS);
  assert (samples[0].State == NxRailObserved && !samples[0].Active && samples[0].ActivePresent &&
          samples[1].State == NxRailAbsent && samples[2].State == NxRailNoDrv);
  drv[3] = 900;
  drv[6] = 1200;
  drv[8] = 2;
  drv[1] = 1;
  check (EFI_SUCCESS);
  assert (samples[0].Cached == 900 && samples[0].Active == 1200 &&
          samples[0].Dirty == 2 && samples[0].InFlight);
  for (mapFailure = 1; mapFailure <= 7; ++mapFailure)
    check (mapFailure == 1 ? EFI_BUFFER_TOO_SMALL : EFI_COMPROMISED_DATA);
  mapFailure = 0;
  failAlloc = 1; check (EFI_OUT_OF_RESOURCES); failAlloc = 0;
  unstable = 1; check (EFI_COMPROMISED_DATA); unstable = 0;
  tpl = TPL_CALLBACK; check (EFI_ACCESS_DENIED); tpl = TPL_APPLICATION;
  keys[1] = keys[0]; check (EFI_INVALID_PARAMETER); keys[1] += 4;
  keys[1]++; check (EFI_INVALID_PARAMETER); keys[1]--;
  pe[1] ^= 1; check (EFI_SECURITY_VIOLATION); pe[1] ^= 1;
  unsigned imageFaults[] = {0xe078, 0xe108, 0xe158, 0x188c, 0x2a3c};
  for (unsigned i = 0; i < ARRAY_SIZE (imageFaults); ++i) {
    loaded[imageFaults[i]] ^= 1; check (EFI_SECURITY_VIOLATION); loaded[imageFaults[i]] ^= 1;
  }
  unsigned poolFaults[] = {0, 8, 16, 24, 80, 88, 256, 280, 360, 368};
  for (unsigned i = 0; i < ARRAY_SIZE (poolFaults); ++i) {
    pool[poolFaults[i]] ^= 1; check (EFI_COMPROMISED_DATA); pool[poolFaults[i]] ^= 1;
  }
  rows[6] = rows[0]; check (EFI_COMPROMISED_DATA); rows[6] = keys[2];
  pointer (rows + 8, (UINTN)drv); check (EFI_COMPROMISED_DATA); pointer (rows + 8, 0);
  pointer (drv + 16, (UINTN)drv); check (EFI_COMPROMISED_DATA); pointer (drv + 16, 0);
  unsigned fields[] = {0, 1, 4, 7, 8};
  for (unsigned i = 0; i < ARRAY_SIZE (fields); ++i) {
    drv[fields[i]] ^= 4; check (EFI_COMPROMISED_DATA); drv[fields[i]] ^= 4;
  }
  pointer (rows + 2, (UINTN)(pool + 4092)); check (EFI_COMPROMISED_DATA);
  pointer (rows + 2, MAX_UINTN - 3); check (EFI_COMPROMISED_DATA);
  pointer (loaded + 0xe3d0, 4); check (EFI_COMPROMISED_DATA);
  UINT32 addresses[22];
  NX_RAIL_SAMPLE batch[22];
  memset (pool, 0, sizeof pool);
  rows = block (0, 22 * 24);
  loaded[0xe3cc] = 22;
  pointer (loaded + 0xe3d0, (UINTN)rows);
  for (unsigned i = 0; i < 22; ++i) {
    rows[6 * i] = 0x41000 + i * 4;
    addresses[21 - i] = rows[6 * i];
    drv = block (640 + i * 128, 72);
    pointer (rows + 6 * i + 2, (UINTN)drv);
    drv[0] = 2;
    drv[4] = drv[7] = 1;
    drv[3] = drv[6] = i;
  }
  assert (NxRailSnapshot (&image, loaded + 0xe108, pe, sizeof pe, addresses, 22, batch) == EFI_SUCCESS);
  for (unsigned i = 0; i < 22; ++i)
    assert (batch[i].Address == addresses[i] && batch[i].State == NxRailObserved &&
            batch[i].CachedPresent && batch[i].Cached == 21 - i && batch[i].Active == 21 - i);
  ++cases;
  printf ("NX769J RpmhDxe cache: %u host cases, no PE execution\n", cases);
  return 0;
}
#endif
