/* SPDX-License-Identifier: MIT
 * Read-only qualification and an optional exclusive USB stream DMA lease.
 */
#ifndef QCOM_USB_QUALIFY_H
#define QCOM_USB_QUALIFY_H

typedef unsigned int QUSB_U32;
typedef unsigned long long QUSB_U64;
typedef int (*QUSB_READ32)(void *cookie, QUSB_U64 address, QUSB_U32 *value);
typedef int (*QUSB_WRITE32)(void *cookie, QUSB_U64 address, QUSB_U32 value);
typedef void (*QUSB_BARRIER)(void *cookie);
typedef void (*QUSB_DELAY_US)(void *cookie, QUSB_U32 microseconds);
#include "Nx769jUsbSoc.h"
#define QUSB_GCC_BASE QUD_GCC_BASE
#define QUSB_DWC3_BASE QUD_DWC3_BASE
#define QUSB_SMMU_BASE QUD_SMMU_BASE
#define QUSB_SMMU_BYTES QUD_SMMU_BYTES
#define QUSB_STREAM_ID QUD_STREAM_ID

typedef enum {
  QusbQualified = 0,
  QusbBadArgument,
  QusbReadFailed,
  QusbClockOff,
  QusbResetAsserted,
  QusbUnknownDwc3,
  QusbUnknownSmmu,
  QusbGlobalDisabled,
  QusbExtendedStreamIds,
  QusbNoExplicitStream,
  QusbMultipleStreams,
  QusbSharedStream,
  QusbStreamTranslated,
  QusbStreamFaulting,
  QusbUnsupportedStreamType,
  QusbPowerDomainOff,
  QusbCoreRunning,
  QusbWriteFailed,
  QusbOwnershipChanged,
  QusbWrongCoreRole,
  QusbUnsafePowerState,
  QusbParentClockNotReady,
  QusbClockForcedOff,
  QusbClockTimeout,
  QusbNoFreeStream
} QUSB_RESULT;

typedef enum {
  QusbDmaUnqualified = 0,
  QusbDmaInheritedGlobalBypass,
  QusbDmaExactStreamBypass,
  QusbDmaInheritedUnmatchedBypass,
  QusbDmaInheritedSharedStreamBypass
} QUSB_DMA_MODE;

typedef struct {
  QUSB_U32 gcc_cbcr[5]; /* core, iface, aggregate, UTMI, sleep */
  QUSB_U32 gcc_bcr, gcc_gdscr, gcc_cfg_gdscr;
  QUSB_U32 gsnpsid, gctl, gusb2phycfg, dcfg, dctl, dsts;
} QUSB_INHERITED;

typedef struct {
  QUSB_DMA_MODE mode;
  QUSB_U32 id0, id1, id7, scr0;
  QUSB_U32 stream_count, valid_count, match_count, index, smr, s2cr;
  QUSB_U32 extended_stream_ids, stream_id, stream_mask;
  QUSB_U32 context_bank, context_sctlr, context_cbar, context_tcr;
  QUSB_U64 context_ttbr0;
} QUSB_SMMU_STATE;

QUSB_RESULT QcomUsbInspectInherited(QUSB_READ32 read32, void *cookie, QUSB_INHERITED *state);
QUSB_RESULT QcomUsbQualifyIdentityDma(QUSB_READ32 read32, void *cookie, QUSB_SMMU_STATE *state);
#endif
