// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX_ADSP_RUNTIME_H
#define NX_ADSP_RUNTIME_H
#include <Uefi.h>
#include "Nx769jChargerMailbox.h"

typedef struct {
  NX769J_CHARGER_MAILBOX *Box;
  NX769J_CHARGER_PROOF Pending;
  BOOLEAN Committed;
  BOOLEAN Sealed;
} NX_ADSP_RUN;

BOOLEAN NxAdspEdgeRead (NX769J_CHARGER_BASELINE *Cold);
EFI_STATUS NxAdspSubmitRam (EFI_HANDLE Startup, EFI_HANDLE Volume, UINT64 Generation,
                            NX769J_CHARGER_PROOF *Pending);
EFI_STATUS NxAdspCommit (NX_ADSP_RUN *Run, EFI_HANDLE Startup, EFI_HANDLE Volume,
                         NX769J_CHARGER_MAILBOX *Box, UINT64 Generation);
BOOLEAN NxAdspFinish (NX_ADSP_RUN *Run, EFI_STATUS ExitStatus);
BOOLEAN NxAdspInventory (BOOLEAN Started);
BOOLEAN NxAdspConfiguration (VOID);
UINT32 NxAdspPreflight (EFI_HANDLE Startup, EFI_HANDLE Volume);
#endif
