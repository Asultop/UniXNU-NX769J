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
static EFI_FILE_PROTOCOL root, file;
static EFI_TPL tpl;
static UINT8 packed[PACKED_BYTES + 1], expected[RAW_BYTES];
static EFI_GUID publications[COUNT+1];
static UINTN image[COUNT], handles[COUNT+1], interfaces[COUNT+1];
static UINTN loaded, dispatched, bytes, cursor, closes, which, cases;
static int pools, allocation, failAlloc;
static enum {
  Normal, BadClose, OpenError, NoDt, Duplicate, Missing, Preexisting, LoadError,
  StartError, DuplicateImage, NullImage, NullOutput, Replacement, Stale, Mutated,
  WrongTpl, Reenter, Warning
} fault;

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
  return EFI_SUCCESS;
}
static EFI_STATUS protocol (EFI_HANDLE handle, EFI_GUID *guid, VOID **interface)
{
  UINTN i = (UINTN *)handle - handles;
  assert (i <= COUNT && !memcmp (guid, &publications[i], 16));
  *interface = &interfaces[i];
  if (fault == NullOutput && i == which) *interface = NULL;
  if (fault == Replacement && i == 0 && dispatched == 14) *interface = &interfaces[1];
  return EFI_SUCCESS;
}
static EFI_STATUS loadImage (BOOLEAN bootPolicy, EFI_HANDLE parent, EFI_DEVICE_PATH_PROTOCOL *path,
                             VOID *buffer, UINTN size, EFI_HANDLE *result)
{
  UINTN i = loaded++;
  RECORD *row = &((RECORD *)(expected + 64))[i];
  assert (i < COUNT && !dispatched && !bootPolicy && parent == gImageHandle);
  assert (path && path->Type == HARDWARE_DEVICE_PATH && path->SubType == HW_VENDOR_DP);
  assert (!memcmp (&((VENDOR_DEVICE_PATH *)path)->Guid, &row->File, 16));
  assert (size == row->Size && !memcmp (buffer, expected + row->Offset, size));
  assert (!NxAdspProvidersOwns (&image[i]));
  *result = &image[i];
  if (fault == Mutated && i == 0) mRaw[RAW_BYTES-1] ^= 1;
  if (i == which) {
    if (fault == LoadError) return EFI_SECURITY_VIOLATION;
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
  mStarted = loaded = dispatched = cursor = closes = allocation = failAlloc = 0;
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
  assert (loaded == loads && dispatched == starts && mStarted == owned);
  assert (!NxAdspProvidersOwns (NULL) && !NxAdspProvidersOwns (gImageHandle));
  for (UINTN i = 0; i < COUNT; ++i) assert (NxAdspProvidersOwns (&image[i]) == (i < owned));
}

int main (void)
{
  root.Open = openArchive;
  file.Read = readArchive;
  file.Close = closeArchive;
  services.LocateHandle = locate;
  services.HandleProtocol = protocol;
  services.LoadImage = loadImage;
  services.StartImage = startImage;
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
  prepare (Normal, 0);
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
  FreePool (mRaw);
  assert (!pools);
  printf ("NX769J providers: %zu simulated boots, %u verified images, no vendor execution\n",
          (size_t)cases, COUNT);
  return 0;
}
