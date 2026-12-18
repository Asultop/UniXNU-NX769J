// SPDX-License-Identifier: BSD-2-Clause-Patent
// The v4 recovery image has no kernel. On a recovery boot ABL supplies
// TWRPNX769J.img's ramdisk in the live initrd. Match only that board image.
#define NX_TWRP_BYTES 48973166U
#define NX_TWRP_CRC 0x209f0dd8U
#define NX_TWRP_MAGIC 0x184c2102U

STATIC BOOLEAN
NxRecoveryPresent (CONST UINT8 *Initrd, UINTN Bytes)
{
  // Account for the vendor and generic ramdisks and page padding. The
  // archive is a legacy LZ4 stream and may have no alignment at all.
  if (!Initrd || Bytes < NX_TWRP_BYTES || Bytes > 80U * 1024 * 1024) return FALSE;
  UINTN Limit = Bytes - NX_TWRP_BYTES;
  for (UINTN At = 0; At <= Limit; ++At) {
    if (Initrd[At] != 2 || Initrd[At+1] != 0x21 || Initrd[At+2] != 0x4c || Initrd[At+3] != 0x18)
      continue;
    UINT32 Crc;
    if (!EFI_ERROR(gBS->CalculateCrc32((VOID *)(Initrd + At), NX_TWRP_BYTES, &Crc)) &&
        Crc == NX_TWRP_CRC) return TRUE;
  }
  return FALSE;
}

// SM8650 PMK8550 SDAM restart@48, bits 7:1. See the NX769J vendor FDT
// and drivers/power/reset/qcom-reboot-reason.c. Only EE0-owned APIDs
// may write the cell. Never issue a reset without matching readback.
STATIC BOOLEAN
NxReasonWait (volatile UINT32 *Channel)
{
  for (UINTN Try = 0; Try != 2000; ++Try) {
    UINT32 Status = Channel[2];
    if (Status & 1U) return (Status & 14U) == 0;
    gBS->Stall(1);
  }
  return FALSE;
}

STATIC BOOLEAN
NxRestartMode (volatile UINT32 *Core, volatile UINT32 *Config,
               volatile UINT32 *Observer, volatile UINT32 *Channels, UINT8 Mode)
{
  UINT32 Count = Core[1] & 0x7ffU, Apid = 1024;
  if ((Core[0] >> 28) != 7 || !Count || Count > 1024) return FALSE;
  for (UINT32 I = 0; I < Count; ++I) {
    if (((Core[0x2000/4 + I] >> 8) & 0xfffU) != 0x71 || (Config[I] & 7U)) continue;
    if (Apid != 1024) return FALSE;
    Apid = I;
  }
  if (Apid >= Count) return FALSE;
  volatile UINT32 *Rd = Observer + Apid * (0x20/4);
  volatile UINT32 *Wr = Channels + Apid * (0x1000/4);
  Rd[0] = (1U << 27) | (0x48U << 4);
  if (!NxReasonWait(Rd)) return FALSE;
  UINT8 Old = (UINT8)Rd[6];
  UINT8 Value = (Old & 1U) | Mode;
  if (Old == Value) return TRUE;
  // Bits 7:1 are restart modes. Bit 1 is the recovery request this helper owns.
  // Other pending modes belong to the bootloader and must not be overwritten.
  if (Old & 0xfcU) return FALSE;
  Wr[4] = Value;
  MemoryFence();
  Wr[0] = 0x48U << 4;
  if (!NxReasonWait(Wr)) return FALSE;
  Rd[0] = (1U << 27) | (0x48U << 4);
  return NxReasonWait(Rd) && (UINT8)Rd[6] == Value;
}

STATIC BOOLEAN
NxRecoveryReason (volatile UINT32 *Core, volatile UINT32 *Config,
                  volatile UINT32 *Observer, volatile UINT32 *Channels)
{
  return NxRestartMode(Core, Config, Observer, Channels, 2U);
}

STATIC BOOLEAN
NxAndroidReason (volatile UINT32 *Core, volatile UINT32 *Config,
                 volatile UINT32 *Observer, volatile UINT32 *Channels)
{
  return NxRestartMode(Core, Config, Observer, Channels, 0U);
}
