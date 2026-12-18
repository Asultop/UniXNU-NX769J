#ifndef NX769J_CHARGER_PIL_H
#define NX769J_CHARGER_PIL_H

#include <Uefi.h>
#include "Nx769jChargerProof.h"

typedef struct {
  UINT64 Generation;
  EFI_HANDLE Modem;
  CHAR8 AblSlotSuffix[3];
  UINT8 StockUefiSha256[32];
  UINT8 XblConfigSha256[32];
  BOOLEAN XnuAfterBds;
  BOOLEAN AuditedPilDrivers;
  BOOLEAN XnuReservationsProtected;
  BOOLEAN ExclusiveUfsHandoff;
  VOID *Context;
  // Optional. Supply only a stable pre-launch item 443, otherwise leave zero.
  VOID (EFIAPI *CaptureLow)(VOID *Context, NX769J_CHARGER_BASELINE *Baseline);
} NX769J_CHARGER_BOOT;

BOOLEAN
Nx769jChargerReleaseMatches (CONST UINT8 *Uefi, CONST UINT8 *Xbl);

BOOLEAN NxAdspReserved (VOID);

EFI_STATUS
Nx769jStartChargerPil (
  IN CONST NX769J_CHARGER_BOOT *Boot,
  OUT NX769J_CHARGER_PROOF *Proof
  );

#endif
