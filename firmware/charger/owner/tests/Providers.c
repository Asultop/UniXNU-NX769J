// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native EFI service model. No vendor PE instructions execute here.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#undef NULL
#include "../NxAdspProviders.c"

static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
EFI_HANDLE gImageHandle = &services;
EFI_GUID gEfiLoadedImageProtocolGuid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static EFI_LOADED_IMAGE_PROTOCOL selfImage;
static EFI_DEVICE_PATH_PROTOCOL selfPath;
static EFI_FILE_PROTOCOL root, file;
static EFI_TPL tpl;
static UINT8 packed[PACKED_BYTES + 1], expected[RAW_BYTES];
static EFI_GUID publications[COUNT+1];
static UINTN image[COUNT], handles[COUNT+1], interfaces[COUNT+1];
static UINTN loaded, dispatched, unloaded, bytes, cursor, closes, which, cases;
static int pools, allocation, failAlloc;
#ifdef NX_PROVIDER_FV
EFI_GUID gEfiFirmwareVolume2ProtocolGuid = EFI_FIRMWARE_VOLUME2_PROTOCOL_GUID;
static EFI_FIRMWARE_VOLUME2_PROTOCOL fv;
static int badSection;
static EFI_STATUS readPe (const EFI_FIRMWARE_VOLUME2_PROTOCOL *vol, const EFI_GUID *name,
                          EFI_SECTION_TYPE type, UINTN instance, void **data, UINTN *size, UINT32 *auth)
{
  RECORD *row = &((RECORD *)(expected + 64))[loaded];
  assert (vol == &fv && !memcmp (name, &row->File, 16) && type == EFI_SECTION_PE32 && !instance);
  *size = row->Size;
  *data = AllocatePool (*size);
  memcpy (*data, expected + row->Offset, *size);
  if (badSection == 1) ((UINT8 *)*data)[0] ^= 1;
  *auth = badSection == 2 ? EFI_AUTH_STATUS_TEST_FAILED : 0;
  return EFI_SUCCESS;
}
EFI_DEVICE_PATH_PROTOCOL *DevicePathFromHandle (EFI_HANDLE h)
{
  assert (h == &fv);
  return &selfPath;
}
void EfiInitializeFwVolDevicepathNode (MEDIA_FW_VOL_FILEPATH_DEVICE_PATH *node, const EFI_GUID *name)
{
  memset (node, 0, sizeof *node);
  memcpy (&node->FvFileName, name, 16);
}
EFI_DEVICE_PATH_PROTOCOL *AppendDevicePathNode (const EFI_DEVICE_PATH_PROTOCOL *base,
                                               const EFI_DEVICE_PATH_PROTOCOL *node)
{
  assert (base == &selfPath);
  void *p = AllocatePool (sizeof (MEDIA_FW_VOL_FILEPATH_DEVICE_PATH));
  return memcpy (p, node, sizeof (MEDIA_FW_VOL_FILEPATH_DEVICE_PATH));
}
#endif
static enum {
  Normal, BadClose, OpenError, NoDt, Duplicate, Missing, Preexisting, LoadError,
  LoadDenied, StartError, DuplicateImage, NullImage, NullOutput, Replacement, Stale,
  Mutated, WrongTpl, Reenter, Warning
} fault;

#ifdef NX_RAIL_DIAGNOSTIC
static EFI_LOADED_IMAGE_PROTOCOL rpmh;
static _Alignas(4096) UINT8 rpmhBytes[SIZE_64KB], cache[4096];
static unsigned captures, lookups, dbReads, maps;
static enum { RailOk, RailReplace, RailHandle, RailNoImage, RailNoDb, RailBadMap } railFault;

// Model the board boundary. test_rail_read.py separately exercises the two
// reads and the actual CmdDB parser on protected anonymous pages.
BOOLEAN NxRailAddresses (UINT32 *addresses, UINTN count)
{
  assert (tpl == TPL_APPLICATION && count == 22 && mStarted == COUNT);
  ++dbReads;
  if (railFault == RailNoDb) return FALSE;
  for (UINTN i = 0; i < count; ++i)
    addresses[i] = 0x40000 + 16 * (i / 2) + 4 * (i % 2);
  return TRUE;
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
  assert (tpl == TPL_NOTIFY && *bytes >= sizeof *map && pools == 2);
  ++maps;
  *map = (EFI_MEMORY_DESCRIPTOR){ .Type = EfiBootServicesData,
                                  .PhysicalStart = (UINTN)cache, .NumberOfPages = 1 };
  if (railFault == RailBadMap) map->Attribute = EFI_MEMORY_RP;
  *key = 1;
  *step = *bytes = sizeof *map;
  *version = EFI_MEMORY_DESCRIPTOR_VERSION;
  return EFI_SUCCESS;
}
static void put64 (VOID *p, UINT64 value) { memcpy (p, &value, 8); }
static UINT32 *block (UINT8 *head, UINT32 bytes)
{
  UINTN size = 40 + ALIGN_VARIABLE (bytes + 4);
  memcpy (head, "phd0", 4);
  head[8] = EfiBootServicesData;
  put64 (head + 16, size);
  memcpy (head + 24, &bytes, 4);
  memcpy (head + size - 16, "ptal", 4);
  put64 (head + size - 8, size);
  return (UINT32 *)(head + 28);
}
#endif

INTN CompareMem (const void *a, const void *b, UINTN n) { return memcmp (a, b, n); }
void *ZeroMem (void *p, UINTN n) { return memset (p, 0, n); }
void *CopyMem (void *p, const void *q, UINTN n) { return memmove (p, q, n); }
UINT64 LShiftU64 (UINT64 v, UINTN n) { return v << n; }
EFI_TPL EfiGetCurrentTpl (void) { return tpl; }
UINTN Print (CONST CHAR16 *format, ...) { return 0; }
void *AllocatePool (UINTN n)
{
  if (++allocation == failAlloc) return NULL;
  ++pools;
  return malloc (n);
}
void *AllocateZeroPool (UINTN n)
{
  void *p = AllocatePool (n);
  return p ? memset (p, 0, n) : NULL;
}
void FreePool (void *p) { assert (p && pools > 0); --pools; free (p); }

static EFI_STATUS openArchive (EFI_FILE_PROTOCOL *r, EFI_FILE_PROTOCOL **f, CHAR16 *path,
                               UINT64 mode, UINT64 attributes)
{
  static CONST CHAR16 name[] = L"\\EFI\\UniXNU\\Payloads\\prov.lzm";
  assert (r == &root && !memcmp (name, path, sizeof name) && !attributes && mode == EFI_FILE_MODE_READ);
  assert (NxAdspProvidersStart () == EFI_NOT_READY && !loaded);
  if (fault == OpenError) return EFI_NOT_FOUND;
  *f = &file;
  return EFI_SUCCESS;
}
static EFI_STATUS readArchive (EFI_FILE_PROTOCOL *f, UINTN *n, VOID *buffer)
{
  assert (f == &file && cursor <= bytes);
  if (*n > bytes - cursor) *n = bytes - cursor;
  memcpy (buffer, packed + cursor, *n);
  cursor += *n;
  return EFI_SUCCESS;
}
static EFI_STATUS closeArchive (EFI_FILE_PROTOCOL *f)
{
  assert (f == &file && ++closes == 1);
  return fault == BadClose ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

static EFI_STATUS locate (EFI_LOCATE_SEARCH_TYPE type, EFI_GUID *guid, VOID *key,
                          UINTN *size, EFI_HANDLE *handle)
{
#ifdef NX_RAIL_DIAGNOSTIC
  ++lookups;
#endif
  assert (type == ByProtocol && !key && *size == sizeof *handle);
  UINTN i;
  for (i = 0; i <= COUNT; ++i)
    if (!memcmp (guid, &publications[i], 16)) break;
  assert (i <= COUNT);
  if (i == COUNT) {
    if (fault == NoDt) return EFI_NOT_FOUND;
  } else if (fault == Preexisting && i == which) {
    // The requested output already belongs to an unknown producer.
  } else if (i >= dispatched || (fault == Missing && i == which) ||
             (fault == Stale && !i && dispatched == 14)) {
    return EFI_NOT_FOUND;
  } else if (fault == Duplicate && i == which) {
    *size *= 2;
    return EFI_BUFFER_TOO_SMALL;
  }
  *handle = &handles[i];
#ifdef NX_RAIL_DIAGNOSTIC
  if (i == 9 && railFault == RailHandle) *handle = &handles[COUNT];
#endif
  return EFI_SUCCESS;
}
static EFI_STATUS protocol (EFI_HANDLE handle, EFI_GUID *guid, VOID **interface)
{
#ifdef NX_PROVIDER_FV
  if (guid == &gEfiFirmwareVolume2ProtocolGuid && handle == &fv) {
    *interface = &fv;
    return EFI_SUCCESS;
  }
#endif
  if (guid == &gEfiLoadedImageProtocolGuid) {
    assert (tpl == TPL_APPLICATION);
    if (handle == gImageHandle) {
      *interface = &selfImage;
      return EFI_SUCCESS;
    }
#ifdef NX_RAIL_DIAGNOSTIC
    assert (handle == &image[9]);
    if (railFault == RailNoImage) return EFI_NOT_FOUND;
    *interface = &rpmh;
    return EFI_SUCCESS;
#else
    return EFI_NOT_FOUND;
#endif
  }
#ifdef NX_RAIL_DIAGNOSTIC
  if (railFault == RailHandle && handle == &handles[COUNT] && !memcmp (guid, &publications[9], 16)) {
    *interface = rpmhBytes + 0xe108;
    return EFI_SUCCESS;
  }
#endif
  UINTN i = (UINTN *)handle - handles;
  assert (i <= COUNT && !memcmp (guid, &publications[i], 16));
  *interface = &interfaces[i];
#ifdef NX_RAIL_DIAGNOSTIC
  if (i == 9 && railFault != RailReplace) *interface = rpmhBytes + 0xe108;
#endif
  if (fault == NullOutput && i == which) *interface = NULL;
  if (fault == Replacement && i == 0 && dispatched == 14) *interface = &interfaces[1];
  return EFI_SUCCESS;
}
static EFI_STATUS unloadImage (EFI_HANDLE img)
{
  assert (unloaded < loaded && img == &image[unloaded]);
  ++unloaded;
  return EFI_SUCCESS;
}
static EFI_STATUS loadImage (BOOLEAN bootPolicy, EFI_HANDLE parent, EFI_DEVICE_PATH_PROTOCOL *path,
                             VOID *buffer, UINTN size, EFI_HANDLE *result)
{
  UINTN i = loaded++;
  RECORD *row = &((RECORD *)(expected + 64))[i];
  assert (i < COUNT && !dispatched && !bootPolicy && parent == gImageHandle);
#ifdef NX_PROVIDER_FV
  MEDIA_FW_VOL_FILEPATH_DEVICE_PATH *fileNode = (VOID *)path;
  assert (!buffer && !size && !memcmp (&fileNode->FvFileName, &row->File, 16));
  buffer = expected + row->Offset;
  size = row->Size;
#else
  // A non-FV path is deferred and a NULL path is rejected by the image-required
  // security handlers. Use the FV-backed path of the loading image itself.
  assert (path == &selfPath);
  assert (size == row->Size && !memcmp (buffer, expected + row->Offset, size));
#endif
#ifdef NX_RAIL_DIAGNOSTIC
  if (i == 9) {
    assert (size == sizeof rpmhBytes);
    memcpy (rpmhBytes, buffer, size);
    put64 (rpmhBytes + 0xe158, (UINTN)(rpmhBytes + 0x188c));
    rpmhBytes[0xe3c8] = 1;
    rpmh = (EFI_LOADED_IMAGE_PROTOCOL){ .ParentHandle = parent, .ImageBase = rpmhBytes,
      .ImageSize = size, .ImageCodeType = EfiBootServicesCode, .ImageDataType = EfiBootServicesData };
  }
#endif
  assert (!NxAdspProvidersOwns (&image[i]));
  *result = &image[i];
  if (fault == Mutated && i == 0) mRaw[RAW_BYTES-1] ^= 1;
  if (i == which) {
    if (fault == LoadError) return EFI_SECURITY_VIOLATION;
    if (fault == LoadDenied) { *result = NULL; return EFI_ACCESS_DENIED; }
    if (fault == NullImage) *result = NULL;
    if (fault == DuplicateImage) *result = i ? &image[i-1] : parent;
  }
  return EFI_SUCCESS;
}
static EFI_STATUS startImage (EFI_HANDLE img, UINTN *size, CHAR16 **data)
{
  UINTN i = dispatched++;
  assert (loaded == COUNT && i < COUNT && img == &image[i] && !size && !data);
  assert (!NxAdspProvidersOwns (img));
  if (i) assert (NxAdspProvidersOwns (&image[i-1]));
  if (fault == Reenter) {
    assert (NxAdspProvidersStart () == EFI_ALREADY_STARTED);
    assert (NxAdspProvidersDiscard () == EFI_ACCESS_DENIED);
    assert (NxAdspProvidersLoad (&root) == EFI_ALREADY_STARTED);
  }
  if (fault == WrongTpl) tpl = TPL_CALLBACK;
  if (i == which && fault == StartError) return EFI_DEVICE_ERROR;
  if (i == which && fault == Warning) return EFI_WARN_UNKNOWN_GLYPH;
  return EFI_SUCCESS;
}

// Each reset represents a distinct boot. Production code has no such API.
static void reset (int mode, UINTN index)
{
  ++cases;
  if (mRaw) FreePool (mRaw);
  assert (!pools);
  mRaw = NULL;
  memset (mImages, 0, sizeof mImages);
  memset (mOutputs, 0, sizeof mOutputs);
  mPhase = Empty;
  mStarted = loaded = dispatched = unloaded = cursor = closes = allocation = failAlloc = 0;
  bytes = PACKED_BYTES;
  fault = mode;
  which = index;
  tpl = TPL_APPLICATION;
}
static void prepare (int mode, UINTN index)
{
  reset (mode, index);
  assert (NxAdspProvidersStart () == EFI_NOT_READY && !NxAdspProvidersOwns (NULL));
  assert (NxAdspProvidersLoad (&root) == EFI_SUCCESS && pools == 1 && closes == 1);
  assert (!memcmp (mRaw, expected, RAW_BYTES) && !dispatched && !loaded);
  assert (NxAdspProvidersLoad (&root) == EFI_ALREADY_STARTED);
}
static void finish (EFI_STATUS status, UINTN loads, UINTN starts, UINTN owned)
{
  assert (NxAdspProvidersStart () == status);
  assert (NxAdspProvidersStart () == EFI_ALREADY_STARTED);
  assert (NxAdspProvidersDiscard () == EFI_ACCESS_DENIED);
  assert (NxAdspProvidersLoad (&root) == EFI_ALREADY_STARTED);
  assert (loaded == loads && dispatched == starts && mStarted == owned &&
          NxAdspProvidersStarted () == owned);
  assert (!NxAdspProvidersOwns (NULL) && !NxAdspProvidersOwns (gImageHandle));
  for (UINTN i = 0; i < COUNT; ++i) assert (NxAdspProvidersOwns (&image[i]) == (i < owned));
}

#ifdef NX_RAIL_DIAGNOSTIC
// Each check gets a fresh mailbox. Reuse of that mailbox is forbidden even
// after a refusal, with either the same or a new boot generation.
static void capture (UINT32 result, EFI_STATUS status, unsigned reads, unsigned scans)
{
  NX_RAIL_REPORT box = { .Tag = NX_RAIL_TAG };
  EFI_TPL old = tpl;
  int live = pools;
  UINTN starts = dispatched, loads = loaded;
  unsigned priorDb = dbReads, priorMaps = maps;
  NxRailCapture (&box, 71);
  assert (box.Tag == NX_RAIL_TAG && box.Epoch == 71 && box.Result == result && box.Status == status);
  assert (dbReads == priorDb + reads && maps == priorMaps + scans);
  assert (tpl == old && live == pools && starts == dispatched && loads == loaded);
  if (result == NxRailCaptured) {
    assert (NxRailValid (&box) && box.Count == 22);
    for (unsigned i = 0; i < box.Count; ++i) {
      NX_RAIL_SAMPLE *sample = &box.Samples[i];
      assert (sample->Address == 0x40000 + 16 * (i / 2) + 4 * (i % 2));
      if (rpmhBytes[0xe3cc] && i == 0) {
        assert (sample->State == NxRailObserved && sample->CachedPresent && sample->Cached == 900);
        assert (sample->ActivePresent && !sample->Active && sample->Dirty == 2 && sample->InFlight);
      } else if (rpmhBytes[0xe3cc] && i == 1) {
        assert (sample->State == NxRailNoDrv);
      } else assert (sample->State == NxRailAbsent);
    }
  } else {
    NX_RAIL_SAMPLE empty[NX_RAIL_WORDS] = {0};
    assert (!NxRailValid (&box) && !box.Count && !memcmp (box.Samples, empty, sizeof empty));
  }
  NX_RAIL_REPORT saved = box;
  unsigned before = lookups;
  NxRailCapture (&box, 71);
  NxRailCapture (&box, 72);
  assert (!memcmp (&box, &saved, sizeof box) && before == lookups);
  assert (dbReads == priorDb + reads && maps == priorMaps + scans && live == pools);
  ++captures;
}
static void railChecks (void)
{
  NX_RAIL_REPORT box = { .Tag = NX_RAIL_TAG };
  unsigned before = lookups;
  NxRailCapture (NULL, 71);
  NxRailCapture (&box, 0);
  assert (NxRailVacant (&box));
  box.Tag ^= 1;
  NxRailCapture (&box, 71);
  box.Tag ^= 1;
  assert (NxRailVacant (&box));
  box.Samples[21].InFlight = 1;
  NxRailCapture (&box, 71);
  box.Samples[21].InFlight = 0;
  assert (NxRailVacant (&box) && before == lookups && !maps && !dbReads);
  tpl = TPL_CALLBACK;
  capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
  tpl = TPL_APPLICATION;
  for (railFault = RailReplace; railFault <= RailNoImage; ++railFault)
    capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
  railFault = RailOk;
  rpmh.ParentHandle = NULL;
  capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
  rpmh.ParentHandle = gImageHandle;
  mRaw[64] ^= 1;
  capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
  mRaw[64] ^= 1;
  railFault = RailNoDb;
  capture (NxRailDbMissing, EFI_NOT_READY, 1, 0);
  railFault = RailOk;
  rpmhBytes[0xe158] ^= 1;
  capture (NxRailCacheInvalid, EFI_SECURITY_VIOLATION, 1, 0);
  rpmhBytes[0xe158] ^= 1;
  RECORD *row = (RECORD *)(mRaw + 64) + 9;
  mRaw[row->Offset + 1] ^= 1;
  capture (NxRailCacheInvalid, EFI_SECURITY_VIOLATION, 1, 0);
  mRaw[row->Offset + 1] ^= 1;
  failAlloc = allocation + 1;
  capture (NxRailCacheInvalid, EFI_OUT_OF_RESOURCES, 1, 0);
  failAlloc = 0;
  capture (NxRailCaptured, EFI_SUCCESS, 1, 1);
  UINT32 *rows = block (cache, 48), *drv = block (cache + 256, 72);
  rpmhBytes[0xe3cc] = 2;
  put64 (rpmhBytes + 0xe3d0, (UINTN)rows);
  rows[0] = 0x40000;
  rows[6] = 0x40004;
  put64 (rows + 2, (UINTN)drv);
  drv[0] = drv[8] = 2;
  drv[1] = drv[4] = drv[7] = 1;
  drv[3] = 900;
  railFault = RailBadMap;
  capture (NxRailCacheInvalid, EFI_COMPROMISED_DATA, 1, 1);
  railFault = RailOk;
  capture (NxRailCaptured, EFI_SUCCESS, 1, 1);
  assert (!memcmp (mRaw, expected, RAW_BYTES));
  printf ("NX769J rail capture: %u reports, two replay refusals per report, four input refusals\n",
          captures);
}
#endif

int main (void)
{
  selfImage.FilePath = &selfPath;
#ifdef NX_PROVIDER_FV
  selfImage.DeviceHandle = &fv;
  fv.ReadSection = readPe;
#endif
  root.Open = openArchive;
  file.Read = readArchive;
  file.Close = closeArchive;
  services.LocateHandle = locate;
  services.HandleProtocol = protocol;
  services.LoadImage = loadImage;
  services.UnloadImage = unloadImage;
  services.StartImage = startImage;
#ifdef NX_RAIL_DIAGNOSTIC
  services.RaiseTPL = enter;
  services.RestoreTPL = leave;
  services.GetMemoryMap = memory;
#endif
  assert (fread (packed, PACKED_BYTES, 1, stdin) == 1);
  assert (fread (expected, RAW_BYTES, 1, stdin) == 1);
  assert (fread (publications, sizeof publications, 1, stdin) == 1 && getchar () == EOF);
  reset (Normal, 0);
  assert (NxAdspProvidersLoad (NULL) == EFI_INVALID_PARAMETER);
  tpl = TPL_CALLBACK;
  assert (NxAdspProvidersLoad (&root) == EFI_INVALID_PARAMETER);
  for (int i = 1; i <= 3; ++i) {
    reset (Normal, 0);
    failAlloc = i;
    assert (NxAdspProvidersLoad (&root) == EFI_OUT_OF_RESOURCES && closes == 1 && !pools);
  }
  reset (OpenError, 0);
  assert (NxAdspProvidersLoad (&root) == EFI_NOT_FOUND && !closes);
  reset (BadClose, 0);
  assert (NxAdspProvidersLoad (&root) == EFI_SECURITY_VIOLATION && !pools);
  for (int i = -1; i <= 1; ++i) {
    reset (Normal, 0);
    bytes += i;
    if (!i) packed[10] ^= 1;
    assert (NxAdspProvidersLoad (&root) == EFI_SECURITY_VIOLATION && !pools);
    assert (NxAdspProvidersStart () == EFI_NOT_READY && !loaded && !dispatched);
    if (!i) packed[10] ^= 1;
  }
  prepare (LoadDenied, 2);
  assert (NxAdspProvidersStart () == EFI_ACCESS_DENIED);
  assert (NxAdspProvidersDeniedAt () == 2 && loaded == 3 && !dispatched);
  assert (NxAdspDiscardDenied () && unloaded == 2 && !pools);
  assert (NxAdspProvidersDeniedAt () == 2 && !NxAdspDiscardDenied ());
  assert (NxAdspProvidersStart () == EFI_ALREADY_STARTED);
#ifdef NX_PROVIDER_FV
  for (badSection = 1; badSection <= 2; ++badSection) {
    prepare (Normal, 0);
    assert (NxAdspProvidersStart () == EFI_SECURITY_VIOLATION && !loaded && !dispatched);
    assert (NxAdspDiscardDenied () && !pools);
  }
  badSection = 0;
#ifdef NX_PROVIDER_LOAD_ONLY
  prepare (Normal, 0);
  assert (NxAdspProvidersStart () == EFI_NOT_STARTED && loaded == COUNT && !dispatched);
  assert (NxAdspDiscardDenied () && unloaded == COUNT && !pools && NxAdspProvidersDeniedAt () == COUNT);
  assert (NxAdspProvidersStart () == EFI_ALREADY_STARTED);
  puts ("PASS FV load-only, 18 unstarted images retired");
  return 0;
#elif defined (NX_PROVIDER_START_LIMIT)
  prepare (Normal, 0);
  assert (NxAdspProvidersStart () == EFI_NOT_STARTED);
  assert (dispatched == NX_PROVIDER_START_LIMIT && mStarted == NX_PROVIDER_START_LIMIT &&
          NxAdspProvidersStarted () == NX_PROVIDER_START_LIMIT &&
          NxAdspProvidersDeniedAt () == NX_PROVIDER_START_LIMIT);
  assert (unloaded == 0 && pools == 1);
  assert (!NxAdspDiscardDenied ());
  assert (NxAdspProvidersStart () == EFI_ALREADY_STARTED);
  for (UINTN i = 0; i < COUNT; ++i)
    assert (NxAdspProvidersOwns (&image[i]) == (i < NX_PROVIDER_START_LIMIT));
  prepare (Missing, NX_PROVIDER_START_LIMIT - 1);
  assert (NxAdspProvidersStart () == EFI_PROTOCOL_ERROR);
  assert (dispatched == NX_PROVIDER_START_LIMIT && mStarted == NX_PROVIDER_START_LIMIT &&
          NxAdspProvidersStarted () == NX_PROVIDER_START_LIMIT && unloaded == 0 && pools == 1);
  prepare (Duplicate, NX_PROVIDER_START_LIMIT - 1);
  assert (NxAdspProvidersStart () == EFI_PROTOCOL_ERROR);
  assert (dispatched == NX_PROVIDER_START_LIMIT && mStarted == NX_PROVIDER_START_LIMIT && unloaded == 0);
  prepare (NullOutput, NX_PROVIDER_START_LIMIT - 1);
  assert (NxAdspProvidersStart () == EFI_PROTOCOL_ERROR);
  assert (dispatched == NX_PROVIDER_START_LIMIT && mStarted == NX_PROVIDER_START_LIMIT && unloaded == 0);
  prepare (StartError, NX_PROVIDER_START_LIMIT - 1);
  assert (NxAdspProvidersStart () == EFI_DEVICE_ERROR);
  assert (dispatched == NX_PROVIDER_START_LIMIT &&
          mStarted == NX_PROVIDER_START_LIMIT - 1 &&
          NxAdspProvidersStarted () == NX_PROVIDER_START_LIMIT - 1 && unloaded == 0);
  puts ("PASS FV start limit: publications, errors and no unsafe unload");
  return 0;
#endif
#endif
  prepare (Normal, 0);
#ifdef NX_RAIL_DIAGNOSTIC
  capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
#endif
  assert (NxAdspProvidersDiscard () == EFI_SUCCESS && !pools);
  assert (NxAdspProvidersStart () == EFI_NOT_READY && !loaded && !dispatched);
  prepare (Normal, 0);
  tpl = TPL_CALLBACK;
  finish (EFI_ACCESS_DENIED, 0, 0, 0);
  prepare (Normal, 0);
  mRaw[64] ^= 1;
  finish (EFI_SECURITY_VIOLATION, 0, 0, 0);
  prepare (NoDt, 0);
  finish (EFI_PROTOCOL_ERROR, 0, 0, 0);
  prepare (Mutated, 0);
  finish (EFI_SECURITY_VIOLATION, COUNT-1, 0, 0);
  prepare (WrongTpl, 0);
  finish (EFI_ACCESS_DENIED, COUNT, 1, 1);
#ifdef NX_RAIL_DIAGNOSTIC
  tpl = TPL_APPLICATION;
  capture (NxRailProviderMissing, EFI_NOT_READY, 0, 0);
#endif
  prepare (Replacement, 0);
  finish (EFI_PROTOCOL_ERROR, COUNT, 14, 14);
  prepare (Stale, 0);
  finish (EFI_PROTOCOL_ERROR, COUNT, 14, 14);
  for (UINTN i = 0; i < COUNT; ++i) {
    prepare (Normal, i);
    RECORD *row = &((RECORD *)(mRaw + 64))[i];
    mRaw[row->Offset + row->Size - 1] ^= 1;
    finish (EFI_SECURITY_VIOLATION, 0, 0, 0);
    prepare (Preexisting, i);
    finish (EFI_ACCESS_DENIED, 0, 0, 0);
    prepare (LoadError, i);
    finish (EFI_SECURITY_VIOLATION, i+1, 0, 0);
    prepare (NullImage, i);
    finish (EFI_LOAD_ERROR, i+1, 0, 0);
    prepare (DuplicateImage, i);
    finish (EFI_LOAD_ERROR, i+1, 0, 0);
    prepare (StartError, i);
    finish (EFI_DEVICE_ERROR, COUNT, i+1, i);
    prepare (Warning, i);
    finish (EFI_WARN_UNKNOWN_GLYPH, COUNT, i+1, i);
    prepare (Missing, i);
    finish (EFI_PROTOCOL_ERROR, COUNT, i+1, i+1);
    prepare (Duplicate, i);
    finish (EFI_PROTOCOL_ERROR, COUNT, i+1, i+1);
    prepare (NullOutput, i);
    finish (EFI_PROTOCOL_ERROR, COUNT, i+1, i+1);
  }
  prepare (Reenter, 0);
  finish (EFI_SUCCESS, COUNT, COUNT, COUNT);
#ifdef NX_RAIL_DIAGNOSTIC
  railChecks ();
#endif
  FreePool (mRaw);
  assert (!pools);
  printf ("NX769J providers: %zu simulated boots, %u verified images, no vendor execution\n",
          (size_t)cases, COUNT);
  return 0;
}
