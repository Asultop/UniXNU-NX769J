#ifndef NX769J_ANDROID_BOOT_H
#define NX769J_ANDROID_BOOT_H
#define NX_ANDROID_BOOT_GUID {0x920a6781,0xa7ce,0x46d3,{0xbd,0xdb,0x21,0xbe,0xff,0x58,0xfd,0x8f}}
typedef struct {
  EFI_STATUS (EFIAPI *Boot)(EFI_HANDLE ImageHandle);
} NX_ANDROID_BOOT_PROTOCOL;
#endif
