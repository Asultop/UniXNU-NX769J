// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native observations for the actual NxAdspBoard.c checks. No PE is executed.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#undef NULL
#include "NxAdspRuntime.h"
#include "NxAdspProviders.h"
#include <PiDxe.h>
#include <Guid/MemoryAllocationHob.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/HobLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/FirmwareVolume2.h>
#include <Protocol/LoadedImage.h>

#define BASE 40
#define SELF 33
#define TOTAL (BASE + 18)
static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
EFI_GUID gEfiLoadedImageProtocolGuid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
EFI_GUID gEfiFirmwareVolume2ProtocolGuid = EFI_FIRMWARE_VOLUME2_PROTOCOL_GUID;
EFI_GUID gEfiHobMemoryAllocModuleGuid = EFI_HOB_MEMORY_ALLOC_MODULE_GUID;
EFI_HANDLE gImageHandle;
static EFI_LOADED_IMAGE_PROTOCOL images[TOTAL];
static EFI_GUID ids[BASE];
static EFI_HANDLE handles[TOTAL+1];
static EFI_FIRMWARE_VOLUME2_PROTOCOL fv[2];
static EFI_HOB_MEMORY_ALLOCATION_MODULE module;
static UINT8 config[6856];
static UINTN count, pools;
static int noHob, badHandle, nullProtocol, noList, unowned, cases;
static enum {Stock, Missing, Duplicate, Modified, Short, BadAuth, Empty, Warning, Error} mode;
static struct {
  MEDIA_FW_VOL_FILEPATH_DEVICE_PATH file;
  EFI_DEVICE_PATH_PROTOCOL end;
} paths[BASE];

INTN CompareMem (CONST VOID *a, CONST VOID *b, UINTN n) { return memcmp (a, b, n); }
VOID *CopyMem (VOID *a, CONST VOID *b, UINTN n) { return memmove (a, b, n); }
VOID *ZeroMem (VOID *a, UINTN n) { return memset (a, 0, n); }
BOOLEAN CompareGuid (CONST GUID *a, CONST GUID *b) { return !memcmp (a, b, sizeof *a); }
UINT16 ReadUnaligned16 (CONST VOID *p) { UINT16 n; memcpy (&n, p, sizeof n); return n; }
VOID FreePool (VOID *p) { assert (p && pools); --pools; free (p); }
static VOID *copy (CONST VOID *p, UINTN size)
{
  ++pools;
  return memcpy (malloc (size), p, size);
}

VOID *GetFirstHob (UINT16 type)
{
  assert (type == EFI_HOB_TYPE_MEMORY_ALLOCATION);
  return noHob ? NULL : &module;
}
VOID *GetNextHob (UINT16 type, CONST VOID *start)
{
  assert (type == EFI_HOB_TYPE_MEMORY_ALLOCATION && start == (UINT8 *)&module + module.Header.HobLength);
  return NULL;
}

BOOLEAN NxAdspProvidersOwns (EFI_HANDLE h)
{
  for (int i = BASE; i < TOTAL; ++i)
    if (h == &images[i] && i != unowned) return TRUE;
  return FALSE;
}

static EFI_STATUS locate (EFI_LOCATE_SEARCH_TYPE type, EFI_GUID *guid, VOID *key,
                          UINTN *n, EFI_HANDLE **list)
{
  assert (type == ByProtocol && !key);
  if (noList) return EFI_NOT_FOUND;
  if (guid == &gEfiLoadedImageProtocolGuid) {
    *n = count;
    *list = copy (handles, count * sizeof handles[0]);
  } else {
    assert (guid == &gEfiFirmwareVolume2ProtocolGuid);
    EFI_HANDLE fvs[] = {&fv[0], &fv[1]};
    *n = 2;
    *list = copy (fvs, sizeof fvs);
  }
  return EFI_SUCCESS;
}

static EFI_STATUS protocol (EFI_HANDLE h, EFI_GUID *guid, VOID **out)
{
  assert (guid == &gEfiLoadedImageProtocolGuid || guid == &gEfiFirmwareVolume2ProtocolGuid);
  if (badHandle) return EFI_UNSUPPORTED;
  *out = nullProtocol ? NULL : h;
  return EFI_SUCCESS;
}

static EFI_STATUS readSection (CONST EFI_FIRMWARE_VOLUME2_PROTOCOL *self, CONST EFI_GUID *id,
                               EFI_SECTION_TYPE type, UINTN instance, VOID **data, UINTN *size,
                               UINT32 *auth)
{
  CONST EFI_GUID expected = {0x21e9bdd9,0x6c3f,0x4f10,{0x84,0xa5,0xbb,0xec,0x32,0x27,0x41,0xf1}};
  assert (CompareGuid (id, &expected) && type == EFI_SECTION_RAW && !instance);
  assert (!*data && !*size);
  if (mode == Missing || (self == &fv[0] && mode != Duplicate)) return EFI_NOT_FOUND;
  if (mode == Error) return EFI_DEVICE_ERROR;
  *data = mode == Empty ? NULL : copy (config, sizeof config);
  *size = sizeof config - (mode == Short);
  *auth = mode == BadAuth ? EFI_AUTH_STATUS_TEST_FAILED : 0;
  if (mode == Modified) ((UINT8 *)*data)[*size-1] ^= 1;
  return mode == Warning ? EFI_WARN_BUFFER_TOO_SMALL : EFI_SUCCESS;
}

static void reset (BOOLEAN started)
{
  assert (!pools);
  count = started ? TOTAL : BASE;
  mode = Stock;
  noHob = noList = badHandle = nullProtocol = unowned = 0;
  gImageHandle = &images[SELF];
  fv[0].ReadSection = fv[1].ReadSection = readSection;
  for (UINTN i = 0; i < TOTAL; ++i) {
    handles[i] = &images[i];
    images[i] = (EFI_LOADED_IMAGE_PROTOCOL){
      .ImageBase = (VOID *)(0x80000000ULL + i * SIZE_1MB), .ImageSize = SIZE_256KB
    };
    if (i == 0) continue;
    if (i >= BASE) {
      images[i].ParentHandle = gImageHandle;
      continue;
    }
    paths[i].file.Header = (EFI_DEVICE_PATH_PROTOCOL){
      MEDIA_DEVICE_PATH, MEDIA_PIWG_FW_FILE_DP, {sizeof paths[i].file, 0}
    };
    paths[i].file.FvFileName = ids[i];
    paths[i].end = (EFI_DEVICE_PATH_PROTOCOL){
      END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {4, 0}
    };
    images[i].FilePath = &paths[i].file.Header;
    images[i].ParentHandle = &images[0];
  }
  module.Header.HobType = EFI_HOB_TYPE_MEMORY_ALLOCATION;
  module.Header.HobLength = sizeof module;
  module.MemoryAllocationHeader.Name = gEfiHobMemoryAllocModuleGuid;
  module.MemoryAllocationHeader.MemoryBaseAddress = (UINTN)images[0].ImageBase;
  module.MemoryAllocationHeader.MemoryLength = images[0].ImageSize;
  module.ModuleName = ids[0];
}

static void inventory (BOOLEAN started, BOOLEAN ok)
{
  assert (NxAdspInventory (started) == ok && !pools);
  ++cases;
}
static void configuration (BOOLEAN ok)
{
  assert (NxAdspConfiguration () == ok && !pools);
  ++cases;
}

int main (void)
{
  services.LocateHandleBuffer = locate;
  services.HandleProtocol = protocol;
  assert (fread (ids, sizeof ids, 1, stdin) == 1);
  assert (fread (config, sizeof config, 1, stdin) == 1 && getchar () == EOF);
  for (int started = 0; started <= 1; ++started) {
    reset (started);
    inventory (started, TRUE);
    inventory (!started, FALSE);
    // Dispatcher.c replaces the original NULL path with the DXE core
    // firmware file node. The module HOB must still attest the image.
    paths[0] = paths[1];
    paths[0].file.FvFileName = ids[0];
    images[0].FilePath = &paths[0].file.Header;
    images[0].DeviceHandle = &fv[0];
    inventory (started, TRUE);
    images[0].DeviceHandle = NULL;
    inventory (started, FALSE);
    images[0].DeviceHandle = &fv[0];
    images[0].ParentHandle = gImageHandle;
    inventory (started, FALSE);
    images[0].ParentHandle = NULL;
    noHob = 1;
    inventory (started, FALSE);
    noHob = 0;
    module.MemoryAllocationHeader.MemoryLength++;
    inventory (started, FALSE);
    reset (started);
    // The inventory accepts a partial set of stock drivers in any order.
    handles[0] = &images[SELF];
    handles[1] = &images[0];
    for (int i = BASE; i < TOTAL; ++i) handles[i - BASE + 2] = &images[i];
    count = started ? 20 : 2;
    inventory (started, TRUE);
#define DENY(change) do { reset (started); change; inventory (started, FALSE); } while (0)
    DENY (noList = 1);
    DENY (badHandle = 1);
    DENY (nullProtocol = 1);
    DENY (handles[0] = NULL);
    DENY (count = TOTAL + 1);
    DENY (gImageHandle = handles[0]);
    DENY (gImageHandle = handles[1]);
    DENY (gImageHandle = &module);
    DENY (noHob = 1);
    DENY (module.Header.HobLength--);
    DENY (module.ModuleName.Data1 ^= 1);
    DENY (module.MemoryAllocationHeader.Name.Data1 ^= 1);
    DENY (module.MemoryAllocationHeader.MemoryBaseAddress++);
    DENY (module.MemoryAllocationHeader.MemoryLength++);
    DENY (images[0].ParentHandle = gImageHandle);
    DENY (images[0].FilePath = images[1].FilePath);
    DENY (images[1].FilePath = NULL);
    DENY (images[1].ImageBase = NULL);
    DENY (images[1].ImageSize = 0);
    DENY (paths[1].file.Header.Length[0] = 0);
    DENY (paths[1].file.Header.Type = HARDWARE_DEVICE_PATH);
    DENY (paths[1].end.Length[0] = 0);
    for (int i = 1; i < BASE; ++i) {
      DENY (paths[i].file.FvFileName.Data1 ^= 1);
      DENY (paths[i].file.FvFileName = ids[i == 1 ? 2 : 1]);
      DENY (handles[i] = handles[i-1]);
    }
    if (started) {
      DENY (count--);
      for (int i = BASE; i < TOTAL; ++i) {
        DENY (images[i].ParentHandle = handles[0]);
        DENY (handles[i] = handles[i == BASE ? BASE+1 : BASE]);
        DENY (unowned = i);
      }
    }
#undef DENY
  }
  for (int i = Stock; i <= Error; ++i) {
    reset (FALSE);
    mode = i;
    configuration (i == Stock);
  }
  reset (FALSE);
  noList = 1;
  configuration (FALSE);
  reset (FALSE);
  badHandle = 1;
  configuration (FALSE);
  reset (FALSE);
  nullProtocol = 1;
  configuration (FALSE);
  reset (FALSE);
  fv[0].ReadSection = NULL;
  configuration (FALSE);
  printf ("NX769J board: %d scenarios, 40 firmware GUIDs, 18 mock providers, 6856 configuration bytes\n", cases);
  return 0;
}
