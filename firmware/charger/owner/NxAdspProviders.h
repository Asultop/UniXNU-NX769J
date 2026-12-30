// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX_ADSP_PROVIDERS_H
#define NX_ADSP_PROVIDERS_H
#include <Uefi.h>
#include <Protocol/SimpleFileSystem.h>

// Load and Discard operate on inert data at TPL_APPLICATION.
EFI_STATUS NxAdspProvidersLoad (EFI_FILE_PROTOCOL *Root);
EFI_STATUS NxAdspProvidersDiscard (VOID);
// Only after a recoverable load stop with no entry. The count survives
// cleanup for diagnosis. It never grants permission to operate hardware.
UINTN NxAdspProvidersDeniedAt (VOID);
// Completed StartImage calls. Once nonzero, do not unload or return to BDS.
UINTN NxAdspProvidersStarted (VOID);
BOOLEAN NxAdspDiscardDenied (VOID);

// Only the committed normal XNU handoff may call Start. The caller checks
// ownership, configuration, memory and watchdog first. Even a failed start
// can change hardware. Never return to BDS or retry after this call.
EFI_STATUS NxAdspProvidersStart (VOID);

// Tracks completed StartImage calls even if another provider later fails.
BOOLEAN NxAdspProvidersOwns (EFI_HANDLE Image);
#ifdef NX_RAIL_DIAGNOSTIC
#include "NxRailReport.h"
BOOLEAN NxRailAddresses (UINT32 *Addresses, UINTN Count);
VOID NxRailCapture (NX_RAIL_REPORT *Box, UINT64 Generation);
#endif
#endif
