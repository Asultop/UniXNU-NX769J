// SPDX-License-Identifier: BSD-2-Clause-Patent
// Low memory belongs to the normal NX769J EFI loader. No ADSP or MPSS
// launch, PAS submission, vote or peer publication is authorized here.
#ifndef NX_MPSS_EXIT_H
#define NX_MPSS_EXIT_H
#include "NxMpssPages.h"
#include "NxRailReport.h"
#include "Nx769jChargerMailbox.h"

typedef struct {
  EFI_PHYSICAL_ADDRESS Base;
  UINT64 Epoch;
  UINTN Key;
  UINT32 Mask;
  BOOLEAN Held;
  BOOLEAN Sampled;
  BOOLEAN Finished;
} NX_MPSS_EXIT;

// This alternative is only for the verified, unloaded provider set.
// A partial launch or an incorrect generation must leave MPSS vacant.
STATIC BOOLEAN
NxMpssQuietSource (CONST NX769J_CHARGER_MAILBOX *Charger, CONST NX_RAIL_REPORT *Rails)
{
  if (!Charger || !Rails || Charger->Tag != NX_CHARGE_TAG ||
      Charger->State != NX_CHARGE_PREPARING || Charger->Endpoint ||
      !Charger->Epoch || Charger->Epoch != Rails->Epoch || Rails->Tag != NX_RAIL_TAG ||
      Rails->Result != NX_RAIL_PROVIDER_LOADED_ONLY || Rails->Count != NX_RAIL_PROVIDER_COUNT ||
      Rails->Status != EFI_NOT_STARTED) return FALSE;
  CONST UINT8 *Raw = (CONST UINT8 *)&Charger->Proof;
  for (UINTN I = 0; I < sizeof (Charger->Proof); ++I) if (Raw[I]) return FALSE;
  Raw = (CONST UINT8 *)Rails->Samples;
  for (UINTN I = 0; I < sizeof (Rails->Samples); ++I) if (Raw[I]) return FALSE;
  return TRUE;
}

STATIC BOOLEAN
NxMpssQuietReserve (NX_MPSS_EXIT *Hold, CONST NX_MPSS_RECORD *Record,
                    CONST NX769J_CHARGER_MAILBOX *Charger, CONST NX_RAIL_REPORT *Rails)
{
  if (!Hold || Hold->Epoch || Hold->Base || Hold->Finished || !NxMpssVacant (Record) ||
      !NxMpssQuietSource (Charger, Rails)) return FALSE;
  Hold->Epoch = Charger->Epoch;
  Hold->Base = NxMpssReservePages ();
  return Hold->Base != 0;
}

// Sample the unmodified map on each attempt, before DarwinDescribeInputs.
// Every new key, including one with a malformed map, invalidates the last.
STATIC VOID
NxMpssQuietMap (NX_MPSS_EXIT *Hold, CONST VOID *Map, UINTN Bytes, UINTN Capacity,
                UINTN Step, UINT32 Version, UINTN Key)
{
  Hold->Sampled = FALSE;
  Hold->Held = FALSE;
  Hold->Mask = 0;
  if (Hold->Finished || !Hold->Epoch || !NxMpssLowPages (Hold->Base) ||
      !Map || Bytes > Capacity || Version != EFI_MEMORY_DESCRIPTOR_VERSION) return;
  Hold->Key = Key;
  Hold->Mask = NxMpssMapMask (Map, Bytes, Step);
  Hold->Held = NxMpssPagesHeld (Map, Bytes, Step, Hold->Base);
  Hold->Sampled = TRUE;
}

// Called only on the successful exit path. No firmware services here.
// Publish partial coverage for diagnosis without exposing a usable address.
STATIC BOOLEAN
NxMpssQuietFinish (NX_MPSS_EXIT *Hold, NX_MPSS_RECORD *Record,
                   CONST NX769J_CHARGER_MAILBOX *Charger, CONST NX_RAIL_REPORT *Rails,
                   EFI_STATUS ExitStatus, UINTN Key)
{
  if (!Hold || Hold->Finished || !Hold->Sampled || Hold->Key != Key ||
      ExitStatus != EFI_SUCCESS) return FALSE;
  Hold->Finished = TRUE;
  if (!NxMpssQuietSource (Charger, Rails) || Hold->Epoch != Charger->Epoch) return FALSE;
  BOOLEAN Complete = Hold->Held && Hold->Mask == NX_MPSS_REGIONS;
  return NxMpssPublish (Record, Hold->Epoch, Complete ? Hold->Base : 0, Hold->Mask) != 0;
}

// On a pre-exit failure the reservation was never handed to a consumer.
STATIC VOID
NxMpssQuietAbort (NX_MPSS_EXIT *Hold)
{
  if (!Hold || Hold->Finished || !Hold->Epoch || !NxMpssLowPages (Hold->Base)) return;
  Hold->Finished = TRUE;
  (VOID)gBS->FreePages (Hold->Base, NX_MPSS_SCRATCH / EFI_PAGE_SIZE);
}
#endif
