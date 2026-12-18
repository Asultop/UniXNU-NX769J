// SPDX-License-Identifier: BSD-2-Clause-Patent
// Reuse the physical PIL test's file I/O, memory map, SHA and mock PIL.
#define main PhysicalPilTest
#include "../../tests/Pil.c"
#undef main
#include "NxAdspRam.c"
#include "NxAdspEdge.h"

EFI_GUID gEfiDevicePathProtocolGuid;
static struct {
  VENDOR_DEVICE_PATH Vendor;
  EFI_DEVICE_PATH_PROTOCOL End;
} startup = {
  {{ HARDWARE_DEVICE_PATH, HW_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } },
   {0xbe200aa3,0x80db,0x4fe2,{0xa2,0x51,0x10,0xd1,0xa1,0x45,0x27,0xa0}}},
  {END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {4,0}}
};
static int blockCount = 2, missingMarker, alternate, conflict, busy, postFault, tests;
static UINT8 storage;

VOID *CopyMem (void *a, const void *b, UINTN n) { return memmove (a,b,n); }
UINTN DevicePathNodeLength (CONST VOID *n)
{
  CONST EFI_DEVICE_PATH_PROTOCOL *p = n;
  return p->Length[0] + 256u * p->Length[1];
}
EFI_DEVICE_PATH_PROTOCOL *NextDevicePathNode (CONST VOID *n)
{
  return (VOID *)((UINT8 *)n + DevicePathNodeLength (n));
}
BOOLEAN IsDevicePathEnd (CONST VOID *n)
{
  CONST EFI_DEVICE_PATH_PROTOCOL *p = n;
  return p->Type == END_DEVICE_PATH_TYPE && p->SubType == END_ENTIRE_DEVICE_PATH_SUBTYPE;
}
BOOLEAN IsDevicePathValid (CONST EFI_DEVICE_PATH_PROTOCOL *p, UINTN max)
{
  while (max >= 4) {
    UINTN n = DevicePathNodeLength (p);
    if (n < 4 || n > max) return FALSE;
    if (IsDevicePathEnd (p)) return n == 4;
    max -= n;
    p = NextDevicePathNode (p);
  }
  return FALSE;
}

BOOLEAN NxAdspEdgeRead (NX769J_CHARGER_BASELINE *cold)
{
  assert (cold);
  ++captured;
  *cold = (NX769J_CHARGER_BASELINE){ NX_EDGE_ABSENT, {NX_EDGE_OFFSET,NX_EDGE_SIZE,NX_EDGE_USED,2u<<16,32} };
  return !busy;
}

static EFI_STATUS list (EFI_LOCATE_SEARCH_TYPE type, EFI_GUID *guid, void *key, UINTN *count, EFI_HANDLE **h)
{
  assert (type == ByProtocol && !key);
  assert (guid == &gEfiBlockIoProtocolGuid || guid == &gEfiSimpleFileSystemProtocolGuid);
  *count = guid == &gEfiBlockIoProtocolGuid ? blockCount : 2;
  *h = calloc (3, sizeof **h);
  (*h)[0] = &startup;
  (*h)[1] = alternate ? (EFI_HANDLE)&startup : mHandle;
  (*h)[2] = &partition;
  return EFI_SUCCESS;
}

static EFI_STATUS get (EFI_HANDLE h, EFI_GUID *guid, VOID **p)
{
  if (guid == &gEfiSimpleFileSystemProtocolGuid) *p = &fs;
  else if (guid == &gEfiDevicePathProtocolGuid) *p = h == &startup ? &startup.Vendor.Header : &mPath.Vendor.Header;
  else if (guid == &gEfiBlockIoProtocolGuid) *p = h == &startup ? &io : &mIo;
  else if (guid == &gEfiPartitionInfoProtocolGuid) *p = &mInfo;
  else if (guid == &mType && !missingMarker && h == mHandle) *p = NULL;
  else return EFI_NOT_FOUND;
  return EFI_SUCCESS;
}

static EFI_STATUS openPath (EFI_FILE_PROTOCOL *r, EFI_FILE_PROTOCOL **f, CHAR16 *name, UINT64 mode, UINT64 attr)
{
  if (conflict && !memcmp (name, L"\\image", sizeof L"\\image")) {
    *f = r;
    return conflict == 1 ? EFI_SUCCESS : EFI_DEVICE_ERROR;
  }
  return openFile (r, f, name, mode, attr);
}

static EFI_STATUS process (CONST CHAR16 *name)
{
  if (postFault == 1) badMap = 1;
  if (postFault == 2) blockCount = 3;
  return dispatch (name);
}

static EFI_STATUS findPil (EFI_GUID *guid, void *reg, void **p)
{
  EFI_STATUS status = locate (guid, reg, p);
  ((NX_PIL *)*p)->ProcessPilImageExt = process;
  return status;
}

int main (void)
{
  services.GetMemoryMap = memory;
  services.LocateProtocol = findPil;
  services.LocateHandleBuffer = list;
  services.HandleProtocol = get;
  fs.OpenVolume = volume;
  file.Read = readFile;
  file.Close = root.Close = closeFile;
  root.Open = openPath;
  media.MediaPresent = media.ReadOnly = TRUE;
  media.BlockSize = 512;
  media.LastBlock = SIZE_128MB / 512 - 1;
  mHandle = &mInfo;
  mBytes = &storage;
  mInfo.Revision = EFI_PARTITION_INFO_PROTOCOL_REVISION;
  mInfo.Type = PARTITION_TYPE_GPT;
  mInfo.Info.Gpt.UniquePartitionGUID = mPartition;
  mInfo.Info.Gpt.PartitionTypeGUID = mType;
  mInfo.Info.Gpt.EndingLBA = SECTORS - 1;
  mInfo.Info.Gpt.Attributes = BIT60;
  memcpy (mPath.Disk.Signature, &mPartition, sizeof mPartition);
  memcpy (mInfo.Info.Gpt.PartitionName, L"nx_adsp_ram", sizeof L"nx_adsp_ram");
  NX769J_CHARGER_PROOF p;
  assert (NxAdspRamSource (&startup, mHandle));
  assert (!NxAdspRamSource (NULL, mHandle) && !NxAdspRamSource (mHandle, mHandle));
  assert (!NxAdspRamSource (&startup, NULL) && !NxAdspRamSource (&startup, &partition));
#define REJECT(field, value) do { \
    __typeof__(field) saved = field; field = value; \
    assert (EFI_ERROR (NxAdspSubmitRam (&startup, mHandle, 71, &p)) && !calls && !mSubmitted); \
    field = saved; ++tests; \
  } while (0)
  REJECT (tpl, TPL_NOTIFY);
  REJECT (mBytes, NULL);
  REJECT (blockCount, 1);
  REJECT (blockCount, 3);
  REJECT (alternate, 1);
  REJECT (missingMarker, 1);
  REJECT (media.ReadOnly, FALSE);
  REJECT (media.RemovableMedia, TRUE);
  REJECT (media.LogicalPartition, TRUE);
  REJECT (media.LastBlock, 0);
  REJECT (startup.Vendor.Guid.Data1, 0);
  REJECT (mMedia.LogicalPartition, FALSE);
  REJECT (mMedia.LastBlock, 0);
  REJECT (mMedia.BlockSize, 4096);
  REJECT (mMedia.MediaPresent, FALSE);
  REJECT (mMedia.ReadOnly, FALSE);
  REJECT (mIo.ReadBlocks, NULL);
  REJECT (mIo.WriteBlocks, NULL);
  REJECT (mPath.Disk.Header.Type, 0);
  REJECT (mPath.Disk.Header.SubType, 0);
  REJECT (mPath.Disk.Header.Length[0], 0);
  REJECT (mPath.Disk.PartitionNumber, 2);
  REJECT (mPath.Disk.PartitionStart, 1);
  REJECT (mPath.Disk.PartitionSize, 1);
  REJECT (mPath.Disk.MBRType, 1);
  REJECT (mPath.Disk.SignatureType, 1);
  REJECT (mPath.Disk.Signature[0], 0);
  REJECT (mPath.End.SubType, 0);
  REJECT (mInfo.Type, PARTITION_TYPE_MBR);
  REJECT (mInfo.Info.Gpt.StartingLBA, 1);
  REJECT (mInfo.Info.Gpt.EndingLBA, 1);
  REJECT (mInfo.Info.Gpt.Attributes, 0);
  REJECT (mInfo.Info.Gpt.UniquePartitionGUID.Data1, 0);
  REJECT (mInfo.Info.Gpt.PartitionTypeGUID.Data1, 0);
  REJECT (conflict, 1);
  REJECT (conflict, 2);
  REJECT (corrupt, 1);
  REJECT (badMap, 1);
  REJECT (busy, 1);
  for (int i = 0; i < 5; ++i) {
    // Fresh boot, each with one simulated ProcessPilImageExt call.
    calls = captured = badMap = 0;
    blockCount = 2;
    mSubmitted = FALSE;
    postFault = i;
    result = i == 3 ? EFI_DEVICE_ERROR : i == 4 ? EFI_WARN_UNKNOWN_GLYPH : EFI_SUCCESS;
    EFI_STATUS status = NxAdspSubmitRam (&startup, mHandle, 71, &p);
    assert (calls == 1 && captured == 1 && mSubmitted);
    if (!i) {
      assert (status == EFI_SUCCESS && p.Magic == NX769J_CHARGER_MAGIC && p.Slot == 'a');
      assert (p.Generation == 71 && p.Revision == 1 && NxEdgeReceipt (&p.Baseline));
    } else assert (EFI_ERROR (status) && !p.Magic);
    assert (EFI_ERROR (NxAdspSubmitRam (&startup, mHandle, 72, &p)) && calls == 1);
  }
  mHandle = NULL;
  mBytes = NULL;
  assert (!NxAdspRamSource (&startup, NULL));
  blockCount = 1;
  assert (NxAdspRamSource (&startup, NULL));
  printf ("NX769J RAM: %d rejected inputs, 5 simulated submissions with replay denied, 60 split files\n", tests);
  return 0;
}
