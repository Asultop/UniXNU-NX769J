// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX769J_CHARGER_FLOW_H
#define NX769J_CHARGER_FLOW_H

#include "Nx769jChargerEvidence.h"
#include "Nx769jChargerMailbox.h"
#include "Nx769jUfsTransfer.h"

// The AP owner excludes all other producers on the AP/ADSP edge, including
// DXE timers, exit callbacks and runtime clients. An idle FIFO or free SMEM
// mutex cannot establish a grant. Only the owner can advance it after exit.
typedef enum {
  NxApSealedThroughExit = 1,
  NxApReleasedToXnu
} NX769J_AP_GRANT;

typedef struct {
  UINT64 Generation;
  UINT64 SmemBase;
  UINT32 SmemSize;
  UINT32 LocalHost;
  UINT32 RemoteHost;
  NX769J_AP_GRANT Grant;
  BOOLEAN AllClientsAccounted;
  BOOLEAN CallbacksRetired;
  UINTN PendingOperations;
} NX769J_AP_OWNER;

// Read a fresh owner record before PIL and again after successful exit.
// Both calls must work without EFI protocols, allocation or boot services.
typedef EFI_STATUS (EFIAPI *NX769J_AP_OBSERVE)(
  VOID *Context, NX769J_AP_OWNER *Owner);

typedef struct {
  NX769J_CHARGER_BOOT Boot;
  NX769J_CHARGER_MEDIA Media;
  NX769J_UFS_OBSERVE ObserveUfs;
  NX769J_UFS_READ ReadUfs;
  NX769J_AP_OBSERVE ObserveAp;
  VOID *Context;
} NX769J_CHARGER_PROVIDER;

// Keep a single zeroed instance, the loaded mailbox, both readers and
// their context in protected loader memory until Finish returns.
typedef struct {
  NX769J_CHARGER_MAILBOX *Box;
  NX769J_UFS_TRANSFER Transfer;
  NX769J_AP_OBSERVE ObserveAp;
} NX769J_CHARGER_FLOW;

// Committed normal boot only, at TPL_APPLICATION after the final payload
// read and before the final memory map. The UFS owner seals all LUNs in
// ObserveUfs after PIL. Never retry or start another owner after Begin.
EFI_STATUS
Nx769jChargerPrepare (
  NX769J_CHARGER_FLOW *Flow, NX769J_CHARGER_MAILBOX *Box,
  CONST NX769J_CHARGER_PROVIDER *Provider
  );

// After successful Prepare call once with the final ExitBootServices
// result, including failure. Stop the handoff on any non-success result.
EFI_STATUS
Nx769jChargerFinish (NX769J_CHARGER_FLOW *Flow, EFI_STATUS ExitStatus);

#endif
