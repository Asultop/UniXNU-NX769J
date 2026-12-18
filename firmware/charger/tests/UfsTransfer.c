// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <assert.h>
#include <stdio.h>
#include <string.h>
#undef NULL
#include "../Nx769jUfsTransfer.h"

typedef struct {
  NX769J_UFS_OWNER Owner;
  EFI_STATUS Observation;
  UINTN Reads;
  UINTN BadRead;
  UINT32 Value;
  EFI_STATUS ReadStatus;
  BOOLEAN OmitCounts;
} MOCK;

STATIC int Handles[3];
STATIC MOCK Mock;
STATIC NX769J_UFS_TRANSFER Transfer;
STATIC NX769J_CHARGER_PROOF Proof, Empty;
STATIC UINTN Cases;

STATIC EFI_STATUS EFIAPI
Observe (VOID *Context, NX769J_UFS_OWNER *Owner)
{
  assert (Context == &Mock && Mock.Reads == 0);
  if (Mock.OmitCounts)
    memcpy (Owner, &Mock.Owner, OFFSET_OF (NX769J_UFS_OWNER, OpenFiles));
  else
    *Owner = Mock.Owner;
  return Mock.Observation;
}

STATIC EFI_STATUS EFIAPI
Read (VOID *Context, UINT64 Address, UINT32 *Value)
{
  STATIC CONST UINT32 Offsets[] = {0x34, 0x30, 0x300, 0x58, 0x78, 0x20};
  STATIC CONST UINT32 Values[] = {1, 15, 0, 0, 0, 0};
  UINTN I = Mock.Reads % 6;
  assert (Context == &Mock && Mock.Reads < 12 && Address == 0x01D84000ULL + Offsets[I]);
  *Value = Values[I];
  if (++Mock.Reads == Mock.BadRead) {
    *Value = Mock.Value;
    return Mock.ReadStatus;
  }
  return EFI_SUCCESS;
}

STATIC VOID
Reset (VOID)
{
  ++Cases;
  Mock = (MOCK){.Owner = {7, 0x01d84000, Handles, Handles+1, Handles+2,
                           TRUE, TRUE, TRUE, 0, 0}};
  Transfer = (NX769J_UFS_TRANSFER){0};
  Proof = (NX769J_CHARGER_PROOF){7, 1, NX769J_CHARGER_MAGIC, 'a', {0}};
  Proof.Baseline.Words[84] = 123;
}

STATIC EFI_STATUS
Prepare (VOID)
{
  EFI_STATUS Status = Nx769jUfsPrepareTransfer (
    &Transfer, 7, Handles, Handles+1, Handles+2, Observe, Read, &Mock, &Proof);
  assert (memcmp (&Proof, &Empty, sizeof Proof) == 0);
  return Status;
}

STATIC VOID
Reject (EFI_STATUS Exit)
{
  memset (&Proof, 1, sizeof Proof);
  assert (Nx769jUfsFinishTransfer (&Transfer, 7, Exit, &Proof) != EFI_SUCCESS);
  assert (!Transfer.Armed && !memcmp (&Transfer.Pending, &Empty, sizeof Proof));
  assert (!memcmp (&Proof, &Empty, sizeof Proof));
}

int main (void)
{
  Reset ();
  assert (Prepare () == EFI_SUCCESS && Mock.Reads == 6);
  assert (Nx769jUfsFinishTransfer (&Transfer, 7, EFI_SUCCESS, &Proof) == EFI_SUCCESS);
  assert (Proof.Baseline.Words[84] == 123 && Mock.Reads == 12);
  Reject (EFI_SUCCESS);

#define DENY(Change) do { Reset (); Change; assert (Prepare () != EFI_SUCCESS); \
                          Reject (EFI_SUCCESS); assert (!Mock.Reads); } while (0)
  DENY (Mock.Observation = EFI_UNSUPPORTED);
  DENY (Mock.Observation = EFI_WARN_UNKNOWN_GLYPH);
  DENY (Mock.Owner.Generation++);
  DENY (Mock.Owner.Controller++);
  DENY (Mock.Owner.Lun1 = Handles + 2);
  DENY (Mock.Owner.Lun4 = Handles);
  DENY (Mock.Owner.Modem = Handles);
  DENY (Mock.Owner.OpenFiles++);
  DENY (Mock.Owner.PendingRequests++);
  DENY (Mock.OmitCounts = TRUE);
  DENY (Mock.Owner.DmaDrained = 2);
  DENY (Mock.Owner.CallbacksRetired = FALSE);
  DENY (Mock.Owner.DmaDrained = FALSE);
  DENY (Mock.Owner.AllLunsSealedThroughExit = FALSE);
  DENY (Proof.Generation++);
  DENY (Proof.Slot = 'b');
  DENY (Proof.Magic = 0);
  DENY (Proof.Revision = 0);
  Reset ();
  assert (Prepare () == EFI_SUCCESS);
  Reject (EFI_INVALID_PARAMETER);
  Reject (EFI_SUCCESS);
  assert (Mock.Reads == 6);
  Reset ();
  assert (Prepare () == EFI_SUCCESS);
  Transfer.Generation++;
  Reject (EFI_SUCCESS);
  Reset ();
  assert (Prepare () == EFI_SUCCESS && Prepare () == EFI_ALREADY_STARTED);
  Reject (EFI_SUCCESS);

  UINT32 Bad[] = {0, 7, 1, BIT31, BIT0, BIT7};
  for (UINTN I = 1; I <= 12; ++I) {
    for (UINTN J = 0; J < 3; ++J) {
      Reset ();
      Mock.BadRead = I;
      Mock.Value = J == 1 ? MAX_UINT32 : Bad[(I-1) % 6];
      Mock.ReadStatus = J == 2 ? EFI_DEVICE_ERROR : EFI_SUCCESS;
      assert (Prepare () == (I <= 6 ? EFI_NOT_READY : EFI_SUCCESS));
      Reject (EFI_SUCCESS);
      assert (Mock.Reads == I);
    }
  }
  printf ("UFS transfer passed %zu mock cases\n", (size_t)Cases);
  return 0;
}
