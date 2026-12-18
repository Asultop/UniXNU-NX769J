// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "NxAdspRuntime.h"
#include "NxAdspEdge.h"
#include "NxAdspRam.h"
#include "NxAdspProviders.h"
#include "Nx769jChargerEvidence.h"
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>

// Single firmware instance, single committed launch. A copied handoff
// cannot redirect the proof to a different kernel or retry a failed exit.
STATIC NX_ADSP_RUN *mCommittedRun;
STATIC NX769J_CHARGER_MAILBOX *mDestination;
STATIC UINT64 mEpoch;

// The diagnostic route shares these checks but stops before the first
// hardware mutex access, watchdog change or vendor entry.
UINT32
NxAdspPreflight (EFI_HANDLE Startup, EFI_HANDLE Volume)
{
  if (!NxAdspNormalBoot ()) return 1;
  if (!NxAdspConfiguration ()) return 2;
  if (!NxAdspReserved ()) return 3;
  if (!NxAdspRamSource (Startup, Volume)) return 4;
  if (!NxAdspInventory (FALSE)) return 5;
  return 0;
}

// Begin is irreversible. There is no return to a menu after vendor entry.
// All media operations and provider callbacks finish before the last map.
EFI_STATUS
NxAdspCommit (NX_ADSP_RUN *Run, EFI_HANDLE Startup, EFI_HANDLE Volume,
              NX769J_CHARGER_MAILBOX *Box, UINT64 Generation)
{
  if (mCommittedRun || !Run || Run->Committed || Run->Sealed || Run->Box || !Box ||
      ((UINTN)Box & 63) || !Generation || !Startup || !Volume || Startup == Volume ||
      !NxChargerVacant (Box) || EfiGetCurrentTpl () != TPL_APPLICATION) return EFI_INVALID_PARAMETER;
  if (NxAdspPreflight (Startup, Volume)) return EFI_ACCESS_DENIED;
  NX769J_CHARGER_BASELINE First;
  if (!NxAdspEdgeRead (&First) || !NxEdgeReceipt (&First)) return EFI_NOT_READY;
  if (gBS->SetWatchdogTimer (120, 0, 0, NULL) != EFI_SUCCESS) return EFI_DEVICE_ERROR;
  if (!NxChargerBegin (Box, Generation)) return EFI_ACCESS_DENIED;
  mCommittedRun = Run;
  mEpoch = Generation;
  Run->Committed = TRUE;
  Run->Box = Box;
  EFI_STATUS Status = NxAdspProvidersStart ();
  if (Status != EFI_SUCCESS) return Status;
  if (!NxAdspInventory (TRUE) || !NxAdspConfiguration () ||
      gBS->SetWatchdogTimer (120, 0, 0, NULL) != EFI_SUCCESS) return EFI_SECURITY_VIOLATION;
  Status = NxAdspSubmitRam (Startup, Volume, Generation, &Run->Pending);
  if (Status != EFI_SUCCESS) return Status;
  if (!NxEdgeReceipt (&Run->Pending.Baseline) || Run->Pending.Generation != Generation ||
      Run->Pending.Slot != 'a' || !Run->Pending.Revision || Run->Pending.Magic != NX769J_CHARGER_MAGIC ||
      NxAdspRamClose (Volume) != EFI_SUCCESS || !NxAdspRamSource (Startup, NULL) ||
      !NxAdspInventory (TRUE) || !NxAdspReserved () || !NxAdspEdgeRead (NULL))
    return EFI_SECURITY_VIOLATION;
  if (Run->Box != Box || Box->Epoch != Generation || Box->State != NX_CHARGE_PREPARING ||
      Box->Tag != NX_CHARGE_TAG || Box->Endpoint) return EFI_SECURITY_VIOLATION;
  Run->Sealed = TRUE;
  mDestination = Box;
  return EFI_SUCCESS;
}

// No EFI services, allocation or protocol access beyond this point.
BOOLEAN
NxAdspFinish (NX_ADSP_RUN *Run, EFI_STATUS ExitStatus)
{
  if (!Run || Run != mCommittedRun || !mDestination) return FALSE;
  NX769J_CHARGER_MAILBOX *Box = mDestination;
  mDestination = NULL;
  if (Run->Committed != TRUE || Run->Sealed != TRUE || Run->Box != Box ||
      Box->Epoch != mEpoch || Run->Pending.Generation != mEpoch) return FALSE;
  Run->Sealed = FALSE;
  if (ExitStatus != EFI_SUCCESS || Box->Endpoint || !NxEdgeReceipt (&Run->Pending.Baseline))
    return FALSE;
  CONST volatile UINT8 *Proof = (CONST volatile UINT8 *)&Box->Proof;
  for (UINTN I = 0; I < sizeof Box->Proof; ++I) if (Proof[I]) return FALSE;
  if (!NxAdspEdgeRead (NULL)) return FALSE;
  return NxChargerPublish (Box, &Run->Pending, NX_CHARGE_EXCLUSIVE) != 0;
}
