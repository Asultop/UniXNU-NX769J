// SPDX-License-Identifier: BSD-2-Clause-Patent
// A private, file-backed page fragment in the loaded 24A446 kernel. Never
// copy a launch result to disk, accept it from boot arguments or reuse it.
#ifndef NX769J_CHARGER_MAILBOX_H
#define NX769J_CHARGER_MAILBOX_H
#include "Nx769jChargerProof.h"

#define NX_CHARGE_TAG 0x314752484339584eULL /* NX9CHRG1 */
#define NX_CHARGE_PREPARING 1U
#define NX_CHARGE_TRANSFERRED 2U
#define NX_CHARGE_EXCLUSIVE 0x31585041U
typedef struct {
  unsigned long long Tag;
  unsigned int State;
  unsigned int Endpoint;
  unsigned long long Epoch;
  NX769J_CHARGER_PROOF Proof;
} NX769J_CHARGER_MAILBOX;

typedef char NX769J_CHARGER_MAILBOX_SIZE_CHECK[
  sizeof (NX769J_CHARGER_MAILBOX) == 392 ? 1 : -1];

// Absence means that no PIL owner ran. Any partial or malformed transfer
// prevents a second cold launch, even if the protocol subsequently failed.
static inline int
NxChargerVacant (const volatile NX769J_CHARGER_MAILBOX *Box)
{
  if (!Box || Box->Tag != NX_CHARGE_TAG) return 0;
  const volatile unsigned char *Raw = (const volatile unsigned char *)Box;
  for (unsigned i = sizeof (Box->Tag); i < sizeof (*Box); ++i)
    if (Raw[i]) return 0;
  return 1;
}

static inline int
NxChargerBegin (NX769J_CHARGER_MAILBOX *Box, unsigned long long Epoch)
{
  if (!Epoch || !NxChargerVacant (Box)) return 0;
  Box->Epoch = Epoch;
  __atomic_store_n (&Box->State, NX_CHARGE_PREPARING, __ATOMIC_RELEASE);
  return 1;
}

// Only the trusted, post-quiesce firmware callback can grant the AP edge.
static inline int
NxChargerPublish (NX769J_CHARGER_MAILBOX *Box, const NX769J_CHARGER_PROOF *Proof,
                  unsigned int Exclusive)
{
  if (!Box || Box->Tag != NX_CHARGE_TAG || Box->State != NX_CHARGE_PREPARING ||
      !Box->Epoch || !Proof || Proof->Generation != Box->Epoch || !Proof->Revision ||
      Proof->Magic != NX769J_CHARGER_MAGIC || Proof->Slot != 'a' ||
      Exclusive != NX_CHARGE_EXCLUSIVE) return 0;
  Box->Proof = *Proof;
  Box->Endpoint = Exclusive;
  __atomic_store_n (&Box->State, NX_CHARGE_TRANSFERRED, __ATOMIC_RELEASE);
  return 1;
}

static inline int
NxChargerRead (const volatile NX769J_CHARGER_MAILBOX *Box, NX769J_CHARGER_PROOF *Out)
{
  if (!Box || !Out || __atomic_load_n (&Box->State, __ATOMIC_ACQUIRE) != NX_CHARGE_TRANSFERRED ||
      Box->Tag != NX_CHARGE_TAG || !Box->Epoch || Box->Endpoint != NX_CHARGE_EXCLUSIVE)
    return 0;
  const volatile unsigned char *Raw = (const volatile unsigned char *)&Box->Proof;
  for (unsigned i = 0; i < sizeof (*Out); ++i) ((unsigned char *)Out)[i] = Raw[i];
  return Out->Generation == Box->Epoch && Out->Revision &&
         Out->Magic == NX769J_CHARGER_MAGIC && Out->Slot == 'a' &&
         __atomic_load_n (&Box->State, __ATOMIC_ACQUIRE) == NX_CHARGE_TRANSFERRED;
}
#endif
