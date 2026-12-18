#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <openssl/sha.h>
#undef NULL
#include "../Nx769jChargerPil.c"

EFI_GUID gEfiBlockIoProtocolGuid, gEfiSimpleFileSystemProtocolGuid, gEfiPartitionInfoProtocolGuid;
static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS = &services;
static EFI_BLOCK_IO_MEDIA media;
static EFI_BLOCK_IO_PROTOCOL io = {.Media = &media};
static EFI_PARTITION_INFO_PROTOCOL partition;
static EFI_SIMPLE_FILE_SYSTEM_PROTOCOL fs;
static EFI_FILE_PROTOCOL root, file;
static EFI_TPL tpl = TPL_APPLICATION;
static int duplicate, calls, badMap, corrupt, captured;
static EFI_STATUS result;
static FILE *stream;

UINTN Sha256GetContextSize (void) { return sizeof (SHA256_CTX); }
BOOLEAN Sha256Init (void *h) { return SHA256_Init (h); }
BOOLEAN Sha256Update (void *h, const void *p, UINTN n) { return SHA256_Update (h,p,n); }
BOOLEAN Sha256Final (void *h, UINT8 *p) { return SHA256_Final (p,h); }
INTN CompareMem (const void *a, const void *b, UINTN n) { return memcmp (a,b,n); }
void *ZeroMem (void *p, UINTN n) { return memset (p,0,n); }
void *AllocatePool (UINTN n) { return malloc (n); }
void FreePool (void *p) { free (p); }
EFI_TPL EfiGetCurrentTpl (void) { return tpl; }

static EFI_STATUS memory (UINTN *n, EFI_MEMORY_DESCRIPTOR *d, UINTN *k, UINTN *s, UINT32 *v)
{
  *s = sizeof *d;
  *n = *s * 2;
  if (!d) return EFI_BUFFER_TOO_SMALL;
  d[0] = (EFI_MEMORY_DESCRIPTOR){.Type=EfiReservedMemoryType, .PhysicalStart=0x81c60000,
                                .NumberOfPages=0x2a0};
  d[1] = (EFI_MEMORY_DESCRIPTOR){.Type=EfiReservedMemoryType, .PhysicalStart=0x9de80000,
                                .NumberOfPages=0x4100 - badMap};
  return EFI_SUCCESS;
}

static EFI_STATUS closeFile (EFI_FILE_PROTOCOL *f)
{
  if (f == &file) fclose (stream);
  return EFI_SUCCESS;
}

static EFI_STATUS readFile (EFI_FILE_PROTOCOL *f, UINTN *n, void *p)
{
  *n = fread (p, 1, *n, stream);
  if (corrupt && *n) ((UINT8 *)p)[0] ^= 1;
  return EFI_SUCCESS;
}

static EFI_STATUS openFile (EFI_FILE_PROTOCOL *r, EFI_FILE_PROTOCOL **out,
                            CHAR16 *name, UINT64 mode, UINT64 attr)
{
  char path[32] = {0};
  assert (mode == EFI_FILE_MODE_READ && !attr);
  if (!memcmp (name, L"\\image", 14)) return EFI_NOT_FOUND;
  assert (!memcmp (name, L"\\image\\", 14));
  for (int i=0; name[7+i]; ++i) path[i] = name[i+7];
  stream = fopen (path, "rb");
  *out = &file;
  return stream ? EFI_SUCCESS : EFI_NOT_FOUND;
}

static EFI_STATUS volume (EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *f, EFI_FILE_PROTOCOL **r)
{
  *r = &root;
  return EFI_SUCCESS;
}

static EFI_STATUS handles (EFI_LOCATE_SEARCH_TYPE t, EFI_GUID *g, void *key,
                           UINTN *n, EFI_HANDLE **h)
{
  *n = 1 + duplicate;
  *h = calloc (*n, sizeof **h);
  (*h)[0] = &partition;
  return EFI_SUCCESS;
}

static EFI_STATUS protocol (EFI_HANDLE h, EFI_GUID *g, void **p)
{
  if (g == &gEfiBlockIoProtocolGuid) *p = &io;
  else if (g == &gEfiPartitionInfoProtocolGuid) *p = &partition;
  else if (g == &gEfiSimpleFileSystemProtocolGuid) *p = &fs;
  else return EFI_NOT_FOUND;
  return EFI_SUCCESS;
}

static void capture (void *ctx, NX769J_CHARGER_BASELINE *b)
{
  captured++;
  b->Offset = 0x1000;
}

static EFI_STATUS dispatch (const CHAR16 *name)
{
  assert (captured && !memcmp (name, L"FULL_ADSP", sizeof L"FULL_ADSP"));
  ++calls;
  return result;
}

static EFI_STATUS locate (EFI_GUID *g, void *reg, void **p)
{
  static NX_PIL pil = {1, dispatch};
  assert (g == &mPilGuid);
  *p = &pil;
  return EFI_SUCCESS;
}

int main (void)
{
  services.GetMemoryMap = memory;
  services.LocateProtocol = locate;
  services.LocateHandleBuffer = handles;
  services.HandleProtocol = protocol;
  fs.OpenVolume = volume;
  file.Read = readFile;
  file.Close = root.Close = closeFile;
  root.Open = openFile;
  media.MediaPresent = media.ReadOnly = media.LogicalPartition = TRUE;
  media.BlockSize = 4096;
  media.LastBlock = 89599;
  partition.Type = PARTITION_TYPE_GPT;
  partition.Info.Gpt = (EFI_PARTITION_ENTRY){
    .StartingLBA=4614, .EndingLBA=4614 + 89599, .PartitionName=L"modem_a",
    .UniquePartitionGUID=mModemGuid, .PartitionTypeGUID=mModemType
  };
  NX769J_CHARGER_BOOT b = {.Generation=77, .Modem=&partition, .AblSlotSuffix="_a", .XnuAfterBds=1,
    .AuditedPilDrivers=1, .XnuReservationsProtected=1, .ExclusiveUfsHandoff=1,
    .CaptureLow=capture};
  memcpy (b.StockUefiSha256,mUefi,32);
  memcpy (b.XblConfigSha256,mXbl,32);
  NX769J_CHARGER_PROOF p, empty = {0};
#define DENY(field, value) do { \
    __typeof__(field) saved = field; field = value; \
    memset (&p,0xff,sizeof p); \
    assert (EFI_ERROR (Nx769jStartChargerPil (&b, &p))); \
    assert (!memcmp (&p,&empty,sizeof p) && !calls && !captured); \
    field = saved; \
  } while (0)
  DENY (b.Generation,0);
  DENY (b.Modem,&media);
  DENY (b.AblSlotSuffix[1],'b');
  DENY (b.XnuAfterBds,0);
  DENY (b.AuditedPilDrivers,0);
  DENY (b.XnuReservationsProtected,0);
  DENY (b.ExclusiveUfsHandoff,0);
  DENY (b.StockUefiSha256[0],0);
  DENY (b.XblConfigSha256[0],0);
  DENY (tpl,TPL_CALLBACK);
  DENY (media.ReadOnly,0);
  DENY (duplicate,1);
  DENY (badMap,1);
  DENY (corrupt,1);
  result = EFI_DEVICE_ERROR;
  assert (Nx769jStartChargerPil (&b,&p) == result && calls == 1 && !p.Magic);
  assert (Nx769jStartChargerPil (&b,&p) == EFI_ALREADY_STARTED && calls == 1);
  mSubmitted = FALSE; // Simulate a new boot.
  result = EFI_SUCCESS;
  assert (!Nx769jStartChargerPil (&b,&p) && calls == 2 && captured == 2);
  assert (p.Magic == NX769J_CHARGER_MAGIC && p.Slot == 'a' && p.Generation == 77 &&
          p.Revision == 1 && p.Baseline.Offset == 0x1000);
  return 0;
}
