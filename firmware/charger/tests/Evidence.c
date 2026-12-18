// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <sys/mman.h>
#include <zlib.h>
#define main pil_tests
#include "Pil.c"
#undef main
#include "../Nx769jChargerEvidence.c"

extern int fdt_check_header (const void *);
extern int fdt_path_offset (const void *, const char *);
extern const void *fdt_getprop (const void *, int, const char *, int *);
INT32 FdtCheckHeader (const void *f) { return fdt_check_header (f); }
INT32 FdtPathOffset (const void *f, const CHAR8 *p) { return fdt_path_offset (f,p); }
const void *FdtGetProp (const void *f, INT32 i, const CHAR8 *p, INT32 *n)
{
  return fdt_getprop (f,i,p,n);
}
UINT32 Fdt32ToCpu (UINT32 n) { return __builtin_bswap32 (n); }
void *CopyMem (void *a, const void *b, UINTN n) { return memcpy (a,b,n); }
void *AllocatePages (UINTN n) { return aligned_alloc (4096, n*4096); }
void FreePages (void *p, UINTN n) { free (p); }
static EFI_STATUS crc (void *p, UINTN n, UINT32 *out)
{
  *out = crc32 (0, p, n);
  return EFI_SUCCESS;
}

EFI_GUID gEfiDevicePathProtocolGuid;
static EFI_BLOCK_IO_PROTOCOL one, four;
static UINT8 path[8], child[8 + sizeof (HARDDRIVE_DEVICE_PATH)];
static UINT8 tables[2][40960];
static int damaged;
UINTN GetDevicePathSize (const EFI_DEVICE_PATH_PROTOCOL *p)
{
  return (void *)p == child ? sizeof child : sizeof path;
}
static EFI_STATUS lookup (EFI_HANDLE h, EFI_GUID *g, void **p)
{
  if (g == &gEfiDevicePathProtocolGuid) {
    *p = h == &four ? path : child;
    return EFI_SUCCESS;
  }
  if (g == &gEfiBlockIoProtocolGuid && (h == &one || h == &four)) {
    *p = h;
    return EFI_SUCCESS;
  }
  return protocol (h,g,p);
}

static void load (const char *name, UINTN offset, void *p, UINTN n)
{
  FILE *f = fopen (name,"rb");
  assert (f && !fseek (f,offset,SEEK_SET) && fread (p,1,n,f) == n);
  fclose (f);
}

static EFI_STATUS blocks (EFI_BLOCK_IO_PROTOCOL *disk, UINT32 id, EFI_LBA lba, UINTN n, void *p)
{
  assert (id == 17 && n % 4096 == 0 && !((UINTN)p % 4096));
  UINT8 *table = tables[disk == &four];
  if (lba == 1 || lba == disk->Media->LastBlock - 4) {
    assert (n == 20480);
    memcpy (p,table + (lba == 1 ? 0 : 20480),n);
  } else {
    const NX_EXTENT *e = disk == &four ? &mStock : &mConfig;
    assert (lba >= e->Start && lba + n / 4096 <= e->Start + e->Blocks);
    load (disk == &four ? "uefi.img" : "xbl_config.img", (lba-e->Start)*4096, p, n);
    if (damaged && disk == &one) ((UINT8 *)p)[0] ^= 1;
  }
  return EFI_SUCCESS;
}

// Reproduce rawprogram's storage-end fixups for a synthetic last block.
static void diskTable (UINT8 *p, const char *file, UINT64 last)
{
  load (file,4096,p,20480);
  memcpy (p+20480,p+4096,16384);
  memcpy (p+36864,p,4096);
  for (int i=0; i<2; ++i) {
    EFI_PARTITION_TABLE_HEADER *h = (void *)(p + i*36864);
    h->MyLBA = i ? last : 1;
    h->AlternateLBA = i ? 1 : last;
    h->LastUsableLBA = last - 5;
    h->PartitionEntryLBA = i ? last-4 : 2;
    h->Header.CRC32 = 0;
    h->Header.CRC32 = crc32 (0,(void *)h,92);
  }
}

int main (int argc, char **argv)
{
  (void)argv;
  assert (argc == 1 || argc == 2);
  media = (EFI_BLOCK_IO_MEDIA){.MediaPresent=1,.MediaId=17,.BlockSize=4096,.LastBlock=2000000};
  one = four = (EFI_BLOCK_IO_PROTOCOL){.ReadBlocks=blocks,.Media=&media};
  EFI_BLOCK_IO_MEDIA configMedia = media;
  if (argc == 2) {
    one.Media = &configMedia;
    one.Media->LastBlock = 5119;
    four.Media->LastBlock = 917503;
    load ("live-main1",4096,tables[0],20480);
    load ("live-main4",4096,tables[1],20480);
    load ("live-backup1",0,tables[0]+20480,20480);
    load ("live-backup4",0,tables[1]+20480,20480);
  } else {
    diskTable (tables[0],"gpt_main1.bin",media.LastBlock);
    diskTable (tables[1],"gpt_main4.bin",media.LastBlock);
  }
  services.HandleProtocol = lookup;
  services.CalculateCrc32 = crc;
  partition.Type = PARTITION_TYPE_GPT;
  memcpy (&partition.Info.Gpt, tables[1]+4096+5*128,128);
  HARDDRIVE_DEVICE_PATH *hd = (void *)(child+4);
  hd->Header = (EFI_DEVICE_PATH_PROTOCOL){MEDIA_DEVICE_PATH,MEDIA_HARDDRIVE_DP,{sizeof *hd,0}};
  hd->PartitionNumber = 6;
  hd->PartitionStart = 4614;
  hd->PartitionSize = 89600;
  hd->MBRType = MBR_TYPE_EFI_PARTITION_TABLE_HEADER;
  hd->SignatureType = SIGNATURE_TYPE_GUID;
  memcpy (hd->Signature,&mModem.Id,16);
  void *base = (void *)(UINTN)NX_BASE;
  assert (mmap (base, SIZE_256MB, PROT_READ|PROT_WRITE,
                MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE,-1,0) == base);
  *(UINT64 *)((UINT8 *)base+16) = NX_FAT + NX_FAT_LARGE;
  struct nx_boot_info *info = (void *)((UINT8 *)base+NX_INFO);
  info->signature = NX_SIGNATURE;
  info->initrd = 0xb7000000;
  info->initrd_size = 4096;
  info->fdt = 0xb7100000;
  UINT8 *rd = (void *)info->initrd, *dt = (void *)info->fdt;
  load ("boot.dtb",0,dt,8);
  info->fdt_size = FdtTotalSize (dt);
  load ("boot.dtb",0,dt,info->fdt_size);
  info->fdt_crc = crc32 (0,dt,info->fdt_size);
  const char config[] = "androidboot.slot_suffix = \"_a\"\nandroidboot.bootdevice = \"1d84000.ufshc\"\n";
  UINT32 len = sizeof config, sum = 0;
  for (unsigned i=0; i<len; i++) sum += config[i];
  memcpy (rd+4076-len,config,len);
  memcpy (rd+4076,&len,4);
  memcpy (rd+4080,&sum,4);
  memcpy (rd+4084,"#BOOTCONFIG\n",12);
  info->initrd_crc = crc32 (0,rd,4096);
  assert (Trailer (rd,4096) && Trailer (rd,4099));
  assert (!Trailer (rd,4100) && !Trailer (rd,19));
  rd[4080] ^= 1;
  assert (!Trailer (rd,4096));
  rd[4080] ^= 1;
#define CHECK_CONFIG(s) AndroidIdentity ((const UINT8 *)(s),sizeof (s)-1)
#define SLOT "androidboot.slot_suffix=_a\n"
#define DEVICE "androidboot.bootdevice=1d84000.ufshc\n"
  assert (CHECK_CONFIG (SLOT DEVICE));
  assert (!CHECK_CONFIG (SLOT SLOT DEVICE));
  assert (!CHECK_CONFIG (SLOT DEVICE "androidboot.slot_suffix=_b"));
  assert (!CHECK_CONFIG (SLOT DEVICE "androidboot.slot=b"));
  assert (!CHECK_CONFIG (SLOT "androidboot.bootdevice=other"));
  assert (!CHECK_CONFIG (SLOT "\0" DEVICE));
  assert (!CHECK_CONFIG (DEVICE "androidboot.slot_suffix=_b"));
  assert (!CHECK_CONFIG (DEVICE));
  NX769J_CHARGER_MEDIA m = {&partition,&four,&one};
  NX769J_CHARGER_BOOT b = {.XnuAfterBds=1,.ExclusiveUfsHandoff=1,.AuditedPilDrivers=1};
  assert (NxAdspNormalBoot ());
  assert (Nx769jCollectChargerEvidence (&m,&b) == EFI_SUCCESS && b.Modem == &partition);
#define REJECT(field, value) do { \
    __typeof__(field) saved = field; field = value; \
    assert (EFI_ERROR (Nx769jCollectChargerEvidence (&m,&b)) && !b.Modem && !b.AblSlotSuffix[0]); \
    field = saved; \
  } while (0)
  REJECT (info->initrd_size,4097);
  REJECT (info->initrd,NX_LIMIT);
  REJECT (info->fdt_crc,0);
  REJECT (info->initrd_crc,0);
  REJECT (m.Lun4,&one);
  REJECT (child[0],1);
  REJECT (tables[1][20480],0);
  tables[0][36864+16] ^= 1;
  assert (EFI_ERROR (Nx769jCollectChargerEvidence (&m,&b)) && !b.Modem);
  tables[0][36864+16] ^= 1;
  REJECT (tables[0][0],0);
  REJECT (damaged,1);
  assert (!munmap (base,SIZE_256MB));
  return 0;
}
