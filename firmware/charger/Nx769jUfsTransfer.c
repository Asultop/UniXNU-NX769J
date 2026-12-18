// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jUfsTransfer.h"
#include <IndustryStandard/UfsHci.h>

// ShengUfs 8f7ea0f RootQueue.h hostStopQueue and TransferPoll.h.
// The NX769J Android UFS driver selects MCQ at REG_UFS_MEM_CFG bit 0.
// Legacy doorbells cannot establish MCQ idleness.
#define NX_UFS_MEM_CFG  0x300
#define NX_UFS_FATAL    0x71880U

STATIC BOOLEAN
Idle (NX769J_UFS_READ Read, VOID *Context)
{
  STATIC CONST UINT32 Checks[][3] = {
    { UFS_HC_ENABLE_OFFSET,   BIT0,          BIT0 },
    { UFS_HC_STATUS_OFFSET,   0x0f,          0x0f },
    { NX_UFS_MEM_CFG,         BIT0,          0 },
    { UFS_HC_UTRLDBR_OFFSET,  MAX_UINT32,    0 },
    { UFS_HC_UTMRLDBR_OFFSET, MAX_UINT32,    0 },
    { UFS_HC_IS_OFFSET,       NX_UFS_FATAL,  0 }
  };
  for (UINTN I = 0; I < ARRAY_SIZE (Checks); ++I) {
    UINT32 Value = MAX_UINT32;
    if (Read (Context, NX769J_UFS_BASE + Checks[I][0], &Value) != EFI_SUCCESS ||
        Value == MAX_UINT32 || (Value & Checks[I][1]) != Checks[I][2]) {
      return FALSE;
    }
  }
  return TRUE;
}

STATIC BOOLEAN
ValidProof (CONST NX769J_CHARGER_PROOF *Proof, UINT64 Generation)
{
  return Generation != 0 && Proof->Generation == Generation &&
         Proof->Magic == NX769J_CHARGER_MAGIC && Proof->Slot == 'a' && Proof->Revision != 0;
}

EFI_STATUS
Nx769jUfsPrepareTransfer (
  NX769J_UFS_TRANSFER *Transfer, UINT64 Generation,
  EFI_HANDLE Lun1, EFI_HANDLE Lun4, EFI_HANDLE Modem,
  NX769J_UFS_OBSERVE Observe, NX769J_UFS_READ Read, VOID *Context,
  NX769J_CHARGER_PROOF *Pending
  )
{
  // The owner must actually report both zero counts. An omitted field
  // cannot establish that no files or pending transfers remain.
  NX769J_UFS_OWNER Owner = {.OpenFiles = MAX_UINTN, .PendingRequests = MAX_UINTN};
  NX769J_CHARGER_PROOF Proof = {0};
  if (Pending) {
    Proof = *Pending;
    *Pending = (NX769J_CHARGER_PROOF){0};
  }
  if (!Transfer) {
    return EFI_INVALID_PARAMETER;
  }
  Transfer->Armed = FALSE;
  Transfer->Pending = (NX769J_CHARGER_PROOF){0};
  if (Transfer->Generation) {
    return EFI_ALREADY_STARTED;
  }
  Transfer->Generation = Generation ? Generation : MAX_UINT64;
  if (!Observe || !Read || !ValidProof (&Proof, Generation) ||
      !Lun1 || !Lun4 || !Modem || Lun1 == Lun4 || Modem == Lun4 || Modem == Lun1) {
    return EFI_INVALID_PARAMETER;
  }
  if (Observe (Context, &Owner) != EFI_SUCCESS ||
      Owner.Generation != Generation || Owner.Controller != NX769J_UFS_BASE ||
      Owner.Lun1 != Lun1 || Owner.Lun4 != Lun4 || Owner.Modem != Modem ||
      Owner.AllLunsSealedThroughExit != TRUE || Owner.CallbacksRetired != TRUE || Owner.DmaDrained != TRUE ||
      Owner.OpenFiles || Owner.PendingRequests) {
    return EFI_ACCESS_DENIED;
  }
  if (!Idle (Read, Context)) {
    return EFI_NOT_READY;
  }
  Transfer->Read = Read;
  Transfer->Context = Context;
  Transfer->Pending = Proof;
  Transfer->Armed = TRUE;
  return EFI_SUCCESS;
}

EFI_STATUS
Nx769jUfsFinishTransfer (
  NX769J_UFS_TRANSFER *Transfer, UINT64 Generation, EFI_STATUS ExitStatus,
  NX769J_CHARGER_PROOF *Released
  )
{
  if (Released) {
    *Released = (NX769J_CHARGER_PROOF){0};
  }
  if (!Transfer) {
    return EFI_INVALID_PARAMETER;
  }
  BOOLEAN Armed = Transfer->Armed;
  Transfer->Armed = FALSE;
  NX769J_CHARGER_PROOF Proof = Transfer->Pending;
  Transfer->Pending = (NX769J_CHARGER_PROOF){0};
  if (!Released || !Armed || ExitStatus != EFI_SUCCESS || !Transfer->Read ||
      Generation != Transfer->Generation || !ValidProof (&Proof, Generation)) {
    return EFI_ACCESS_DENIED;
  }
  if (!Idle (Transfer->Read, Transfer->Context)) {
    return EFI_NOT_READY;
  }
  *Released = Proof;
  return EFI_SUCCESS;
}
