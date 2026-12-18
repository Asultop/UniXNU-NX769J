// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jChargerFlow.h"

// Match the AP/ADSP partition used by Survey.h and Smp2pLayout.h.
STATIC BOOLEAN
ExclusiveAp (NX769J_AP_OBSERVE Observe, VOID *Context, UINT64 Generation,
             NX769J_AP_GRANT Grant)
{
  // Both zeroes are meaningful. Missing observations must not imply AP
  // host zero or an empty queue.
  NX769J_AP_OWNER Owner = {.LocalHost = MAX_UINT32, .PendingOperations = MAX_UINTN};
  return Observe && Observe (Context, &Owner) == EFI_SUCCESS &&
         Owner.Generation == Generation && Owner.Grant == Grant &&
         Owner.SmemBase == 0x81d00000 && Owner.SmemSize == 0x200000 &&
         Owner.LocalHost == 0 && Owner.RemoteHost == 2 &&
         Owner.AllClientsAccounted == TRUE && Owner.CallbacksRetired == TRUE &&
         Owner.PendingOperations == 0;
}

EFI_STATUS
Nx769jChargerPrepare (
  NX769J_CHARGER_FLOW *Flow, NX769J_CHARGER_MAILBOX *Box,
  CONST NX769J_CHARGER_PROVIDER *Provider
  )
{
  if (!Flow || !Box || ((UINTN)Box & 7)) {
    return EFI_INVALID_PARAMETER;
  }
  if (Flow->Box || Flow->Transfer.Generation || !NxChargerVacant (Box)) {
    return EFI_ALREADY_STARTED;
  }
  if (!Provider || !Provider->ObserveUfs || !Provider->ReadUfs || !Provider->ObserveAp) {
    return EFI_UNSUPPORTED;
  }
  // Pin the callback set and media handles before invoking any provider.
  CONST NX769J_UFS_OBSERVE ObserveUfs = Provider->ObserveUfs;
  CONST NX769J_UFS_READ ReadUfs = Provider->ReadUfs;
  CONST NX769J_AP_OBSERVE ObserveAp = Provider->ObserveAp;
  VOID *Context = Provider->Context;
  NX769J_CHARGER_BOOT Boot = Provider->Boot;
  CONST NX769J_CHARGER_MEDIA Media = Provider->Media;
  if (!Boot.Generation || !Boot.XnuReservationsProtected) {
    return EFI_ACCESS_DENIED;
  }
  EFI_STATUS Status = Nx769jCollectChargerEvidence (&Media, &Boot);
  if (Status != EFI_SUCCESS) {
    return Status;
  }
  if (Boot.Modem != Media.Modem ||
      !ExclusiveAp (ObserveAp, Context, Boot.Generation, NxApSealedThroughExit)) {
    return EFI_ACCESS_DENIED;
  }
  // Even an error from ProcessPilImageExt may leave the DSP running.
  if (!NxChargerBegin (Box, Boot.Generation)) {
    return EFI_ACCESS_DENIED;
  }
  Flow->Box = Box;
  Flow->ObserveAp = ObserveAp;
  NX769J_CHARGER_PROOF Pending = {0};
  Status = Nx769jStartChargerPil (&Boot, &Pending);
  if (Status != EFI_SUCCESS) {
    return Status;
  }
  return Nx769jUfsPrepareTransfer (
    &Flow->Transfer, Boot.Generation, Media.Lun1, Media.Lun4, Media.Modem,
    ObserveUfs, ReadUfs, Context, &Pending);
}

EFI_STATUS
Nx769jChargerFinish (NX769J_CHARGER_FLOW *Flow, EFI_STATUS ExitStatus)
{
  if (!Flow || !Flow->Box) {
    return EFI_INVALID_PARAMETER;
  }
  NX769J_CHARGER_MAILBOX *Box = Flow->Box;
  NX769J_CHARGER_PROOF Released;
  EFI_STATUS Status = Nx769jUfsFinishTransfer (
    &Flow->Transfer, Box->Epoch, ExitStatus, &Released);
  if (Status != EFI_SUCCESS) {
    return Status;
  }
  if (!ExclusiveAp (Flow->ObserveAp, Flow->Transfer.Context, Released.Generation, NxApReleasedToXnu)) {
    return EFI_ACCESS_DENIED;
  }
  // No other writer may have populated even part of the destination.
  CONST volatile UINT8 *Raw = (CONST volatile UINT8 *)&Box->Proof;
  for (UINTN I = 0; I < sizeof Box->Proof; ++I) {
    if (Raw[I]) {
      return EFI_SECURITY_VIOLATION;
    }
  }
  if (Box->Endpoint || !NxChargerPublish (Box, &Released, NX_CHARGE_EXCLUSIVE)) {
    return EFI_ACCESS_DENIED;
  }
  return EFI_SUCCESS;
}
