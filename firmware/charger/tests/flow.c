// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay the two loader phases against production UFS and mailbox code.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#undef NULL
#include "../Nx769jChargerFlow.h"

STATIC NX769J_CHARGER_FLOW Flow;
STATIC NX769J_CHARGER_MAILBOX Box;
STATIC NX769J_CHARGER_PROVIDER Provider;
STATIC NX769J_CHARGER_PROOF Proof, Empty;
STATIC UINTN Cases;
STATIC int Handles[3];
STATIC struct {
  NX769J_AP_OWNER Ap;
  NX769J_UFS_OWNER Ufs;
  EFI_STATUS Evidence, Launch, Observation;
  BOOLEAN WrongModem, BadProof, Exited;
  UINTN Collections, ApChecks, Starts, Seals, Reads, BadRead;
} Mock;

EFI_STATUS
Nx769jCollectChargerEvidence (CONST NX769J_CHARGER_MEDIA *Media, NX769J_CHARGER_BOOT *Boot)
{
  assert (!Mock.Exited && !Mock.Collections++ && NxChargerVacant (&Box));
  assert (Boot->Generation == 77 && Media->Modem == Handles + 2);
  Boot->Modem = Mock.WrongModem ? Media->Lun1 : Media->Modem;
  Boot->AblSlotSuffix[1] = 'a';
  return Mock.Evidence;
}

EFI_STATUS
Nx769jStartChargerPil (CONST NX769J_CHARGER_BOOT *Boot, NX769J_CHARGER_PROOF *Pending)
{
  assert (!Mock.Exited && !Mock.Starts++ && Mock.ApChecks == 1);
  assert (Boot->AblSlotSuffix[1] == 'a' && Boot->Modem == Handles + 2);
  assert (Box.State == NX_CHARGE_PREPARING && Box.Epoch == Boot->Generation);
  *Pending = (NX769J_CHARGER_PROOF){77, 1, NX769J_CHARGER_MAGIC, 'a', {0}};
  Pending->Baseline.Words[84] = 123;
  if (Mock.BadProof) ++Pending->Generation;
  return Mock.Launch;
}

STATIC EFI_STATUS EFIAPI
ObserveAp (VOID *Context, NX769J_AP_OWNER *Owner)
{
  assert (Context == &Mock && Mock.Collections == 1);
  assert (Mock.ApChecks++ == (UINTN)Mock.Exited);
  assert (Mock.Reads == (Mock.Exited ? 12U : 0U));
  assert (!NxChargerRead (&Box, &Proof));
  assert (Owner->LocalHost == MAX_UINT32 && Owner->PendingOperations == MAX_UINTN);
  *Owner = Mock.Ap;
  return Mock.Observation;
}

STATIC EFI_STATUS EFIAPI
ObserveUfs (VOID *Context, NX769J_UFS_OWNER *Owner)
{
  assert (!Mock.Exited && Context == &Mock && !Mock.Seals++ && Mock.Starts == 1);
  *Owner = Mock.Ufs;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
ReadUfs (VOID *Context, UINT64 Address, UINT32 *Value)
{
  STATIC CONST UINT32 Offsets[] = {0x34, 0x30, 0x300, 0x58, 0x78, 0x20};
  STATIC CONST UINT32 Values[] = {1, 15, 0, 0, 0, 0};
  UINTN I = Mock.Reads % 6;
  assert (Context == &Mock && Mock.Seals == 1 && Mock.Reads < 12);
  assert (Mock.Exited == (Mock.Reads >= 6) && Address == NX769J_UFS_BASE + Offsets[I]);
  *Value = Values[I];
  return ++Mock.Reads == Mock.BadRead ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC VOID
Reset (VOID)
{
  ++Cases;
  Flow = (NX769J_CHARGER_FLOW){0};
  Box = (NX769J_CHARGER_MAILBOX){.Tag = NX_CHARGE_TAG};
  memset (&Mock, 0, sizeof Mock);
  Mock.Ap = (NX769J_AP_OWNER){77, 0x81d00000, 0x200000, 0, 2,
                              NxApSealedThroughExit, TRUE, TRUE, 0};
  Mock.Ufs = (NX769J_UFS_OWNER){77, NX769J_UFS_BASE, Handles, Handles+1, Handles+2,
                                TRUE, TRUE, TRUE, 0, 0};
  Provider = (NX769J_CHARGER_PROVIDER){
    .Boot = {.Generation = 77, .XnuReservationsProtected = TRUE},
    .Media = {Handles+2, Handles+1, Handles},
    .ObserveUfs = ObserveUfs, .ReadUfs = ReadUfs, .ObserveAp = ObserveAp, .Context = &Mock
  };
}

STATIC EFI_STATUS
Prepare (VOID)
{
  return Nx769jChargerPrepare (&Flow, &Box, &Provider);
}

STATIC VOID
Exit (VOID)
{
  assert (Prepare () == EFI_SUCCESS && Mock.Reads == 6 && Flow.Transfer.Armed);
  assert (Box.State == NX_CHARGE_PREPARING && !NxChargerRead (&Box, &Proof));
  assert (!memcmp (&Box.Proof, &Empty, sizeof Empty) && !Box.Endpoint);
  assert (!Provider.Boot.Modem && !Provider.Boot.AblSlotSuffix[1]);
  // No loader inputs or boot services survive the exit.
  Provider = (NX769J_CHARGER_PROVIDER){0};
  Mock.Exited = TRUE;
  Mock.Ap.Grant = NxApReleasedToXnu;
}

STATIC VOID
Reject (EFI_STATUS Status)
{
  assert (Nx769jChargerFinish (&Flow, Status) != EFI_SUCCESS);
  assert (!Flow.Transfer.Armed && !memcmp (&Flow.Transfer.Pending, &Empty, sizeof Empty));
  assert (!NxChargerRead (&Box, &Proof) && !Box.Endpoint);
  assert (!memcmp (&Box.Proof, &Empty, sizeof Empty));
  assert (Nx769jChargerFinish (&Flow, EFI_SUCCESS) != EFI_SUCCESS);
}

int main (void)
{
  Reset ();
  assert (Nx769jChargerPrepare (&Flow, &Box, NULL) == EFI_UNSUPPORTED);
  assert (Nx769jChargerPrepare (NULL, &Box, &Provider) == EFI_INVALID_PARAMETER);
  assert (Nx769jChargerPrepare (&Flow, NULL, &Provider) == EFI_INVALID_PARAMETER);
  assert (Nx769jChargerFinish (NULL, EFI_SUCCESS) == EFI_INVALID_PARAMETER);
  assert (NxChargerVacant (&Box) && !Mock.Collections);
  Reject (EFI_SUCCESS);

#define BLOCK(Change) do { Reset (); Change; assert (Prepare () != EFI_SUCCESS); \
    assert (!Mock.Starts && !Mock.Seals && !Mock.Reads); } while (0)
  BLOCK (Provider.ObserveAp = NULL);
  BLOCK (Provider.ReadUfs = NULL);
  BLOCK (Provider.ObserveUfs = NULL);
  BLOCK (Provider.Boot.Generation = 0);
  BLOCK (Provider.Boot.XnuReservationsProtected = FALSE);
  BLOCK (Box.Tag++);
  BLOCK (Box.Proof.Magic++);
  BLOCK (Mock.Evidence = EFI_SECURITY_VIOLATION);
  BLOCK (Mock.Evidence = EFI_WARN_UNKNOWN_GLYPH);
  BLOCK (Mock.WrongModem = TRUE);
  BLOCK (Mock.Ap.Grant = NxApReleasedToXnu);

#define FAILED(Change) do { Reset (); Change; assert (Prepare () != EFI_SUCCESS); \
    assert (Box.State == NX_CHARGE_PREPARING && Mock.Starts == 1); \
    assert (Prepare () == EFI_ALREADY_STARTED); Reject (EFI_SUCCESS); } while (0)
  FAILED (Mock.Launch = EFI_DEVICE_ERROR);
  FAILED (Mock.Launch = EFI_WARN_UNKNOWN_GLYPH);
  FAILED (Mock.BadProof = TRUE);
  FAILED (Mock.Ufs.AllLunsSealedThroughExit = FALSE);
  FAILED (Mock.Ufs.Modem = Handles);
  FAILED (Mock.BadRead = 4);

#define AFTER(Change) do { Reset (); Exit (); Change; Reject (EFI_SUCCESS); } while (0)
#define BOTH(Change) do { BLOCK (Change); AFTER (Change); } while (0)
  BOTH (Mock.Observation = EFI_UNSUPPORTED);
  BOTH (Mock.Observation = EFI_WARN_UNKNOWN_GLYPH);
  BOTH (Mock.Ap.Generation++);
  BOTH (Mock.Ap.SmemBase++);
  BOTH (Mock.Ap.SmemSize--);
  BOTH (Mock.Ap.LocalHost++);
  BOTH (Mock.Ap.RemoteHost++);
  BOTH (Mock.Ap.AllClientsAccounted = FALSE);
  BOTH (Mock.Ap.CallbacksRetired = FALSE);
  BOTH (Mock.Ap.PendingOperations++);
  AFTER (Mock.Ap.Grant = NxApSealedThroughExit);
  AFTER (Box.Tag++);
  AFTER (Box.Epoch++);
  AFTER (Box.State = 0);
  AFTER (Flow.ObserveAp = NULL);
  AFTER (Mock.BadRead = 12);
  assert (Mock.ApChecks == 1);
  Reset ();
  Exit ();
  Box.Proof.Baseline.Words[84] = 1;
  assert (Nx769jChargerFinish (&Flow, EFI_SUCCESS) == EFI_SECURITY_VIOLATION);
  assert (!NxChargerRead (&Box, &Proof) && !Flow.Transfer.Armed);
  Reset ();
  Exit ();
  Box.Endpoint = NX_CHARGE_EXCLUSIVE;
  assert (Nx769jChargerFinish (&Flow, EFI_SUCCESS) == EFI_ACCESS_DENIED);
  assert (!NxChargerRead (&Box, &Proof) && !Flow.Transfer.Armed);
  Reset ();
  Exit ();
  Reject (EFI_INVALID_PARAMETER);
  assert (Mock.Reads == 6 && Mock.ApChecks == 1);
  Reset ();
  Exit ();
  Reject (EFI_WARN_UNKNOWN_GLYPH);
  assert (Mock.Reads == 6 && Mock.ApChecks == 1);
  Reset ();
  Exit ();
  assert (Nx769jChargerFinish (&Flow, EFI_SUCCESS) == EFI_SUCCESS);
  assert (Mock.ApChecks == 2 && Mock.Reads == 12 && !Flow.Transfer.Armed);
  assert (!memcmp (&Flow.Transfer.Pending, &Empty, sizeof Empty));
  assert (NxChargerRead (&Box, &Proof) && Proof.Baseline.Words[84] == 123);
  assert (Nx769jChargerFinish (&Flow, EFI_SUCCESS) != EFI_SUCCESS);
  assert (NxChargerRead (&Box, &Proof) && Proof.Generation == 77);
  printf ("PASS charger flow: %lu mock boots\n", (unsigned long)Cases);
  return 0;
}
