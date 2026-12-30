/* Normal boot layout, relative to the ABL kernel window. */
#pragma once
#define NX_BASE       0xa8000000
#define NX_ABL_GZIP_OFFSET 0x00080000
#define NX_LIMIT      0xb8000000
#define NX_INFO       0x02800000
#define NX_ENTRY      0x02801000
#define NX_SHIM       0x02820000
#define NX_FAT        0x02b21000
#define NX_FAT_LEGACY 0x04000000
#define NX_FAT_LARGE  0x08000000
#define NX_FAT_TAG    "NX769J-FAT-RAM02"
#define NX_FD_ADDRESS 0xa7100000
#define NX_FD_SIZE    0x00300000
#define NX_ENTRY_SCTLR_OFFSET 136
/* Optional observations in unused boot-info padding. No boot decision uses them. */
#define NX_ENTRY_TIME_OFFSET 0x100
#define NX_ENTRY_TIME_TAG_OFFSET 16
#define NX_ENTRY_TIME_TAG 0x31454d4954584e55
#define NX_ANDROID_MARKS (0xe3940000 + 1600 * 4464 + 40 * 4)
#define NX_SIGNATURE  0x315257504a36374eULL
#ifndef __ASSEMBLER__
/* The packer writes the signature, file size and original Linux Image header.
   The entry shim publishes the remaining fields only after checking the FDT. */
struct nx_boot_info {
  unsigned long long signature, file_size;
  unsigned char linux_header[64];
  unsigned long long fdt, fdt_size, initrd, initrd_size, entry_el;
  unsigned int kernel_crc, fdt_crc, initrd_crc;
  unsigned long long entry_sctlr;
  unsigned char fat_tag[16];
  /* Optional raw vendor XNUP prefix, outside the Android initrd view. */
  unsigned long long xnup, xnup_size;
  unsigned int xnup_crc;
};

struct nx_entry_time {
  unsigned long long tag, check;
  unsigned long long start, validated, handoff, hz;
  unsigned long long shift, packed;
};

/* All supported FAT16 and FAT32 images use 512-byte sectors and TotSec32.
   The unaligned BPB fields must be readable with SCTLR.A set before SEC. */
static inline int nx_valid_fat(const unsigned char *fat, unsigned long long bytes)
{
  unsigned sectors = fat[32] | (fat[33] << 8) | (fat[34] << 16) | ((unsigned)fat[35] << 24);
  return (bytes == NX_FAT_LEGACY || bytes == NX_FAT_LARGE) &&
         fat[11] == 0 && fat[12] == 2 && fat[19] == 0 && fat[20] == 0 &&
         sectors == bytes / 512 && fat[510] == 0x55 && fat[511] == 0xaa;
}
#endif
