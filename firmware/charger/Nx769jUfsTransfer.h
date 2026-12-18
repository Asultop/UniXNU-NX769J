// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX769J_UFS_TRANSFER_H
#define NX769J_UFS_TRANSFER_H

#include <Uefi.h>
#include "Nx769jChargerProof.h"

#define NX769J_UFS_BASE 0x01D84000ULL

// A trusted controller owner must account for all LUNs, not just the two
// used by the loader. Neither a BlockIo handle nor a quiet doorbell proves
// that timers, queued work and ExitBootServices callbacks cannot submit.
typedef struct {
  UINT64 Generation;
  UINT64 Controller;
  EFI_HANDLE Lun1;
  EFI_HANDLE Lun4;
  EFI_HANDLE Modem;
  BOOLEAN AllLunsSealedThroughExit;
  BOOLEAN CallbacksRetired;
  BOOLEAN DmaDrained;
  UINTN OpenFiles;
  UINTN PendingRequests;
} NX769J_UFS_OWNER;

typedef EFI_STATUS (EFIAPI *NX769J_UFS_OBSERVE)(
  VOID *Context, NX769J_UFS_OWNER *Owner);

// This callback and its context must remain available after boot services.
// Read only a known accessible UFSHCI window. Never invoke an EFI protocol.
typedef EFI_STATUS (EFIAPI *NX769J_UFS_READ)(
  VOID *Context, UINT64 Address, UINT32 *Value);

typedef struct {
  UINT64 Generation;
  NX769J_UFS_READ Read;
  VOID *Context;
  NX769J_CHARGER_PROOF Pending;
  BOOLEAN Armed;
} NX769J_UFS_TRANSFER;

// Pass the authenticated handles from current media evidence. Use one
// zero-initialized transfer per boot. The pending proof is consumed.
EFI_STATUS
Nx769jUfsPrepareTransfer (
  NX769J_UFS_TRANSFER *Transfer, UINT64 Generation,
  EFI_HANDLE Lun1, EFI_HANDLE Lun4, EFI_HANDLE Modem,
  NX769J_UFS_OBSERVE Observe, NX769J_UFS_READ Read, VOID *Context,
  NX769J_CHARGER_PROOF *Pending
  );

// Call once after the final ExitBootServices attempt. Never reuse a failed
// transfer. Success releases only the UFS condition, not AP GLINK ownership.
EFI_STATUS
Nx769jUfsFinishTransfer (
  NX769J_UFS_TRANSFER *Transfer, UINT64 Generation, EFI_STATUS ExitStatus,
  NX769J_CHARGER_PROOF *Released
  );

#endif
