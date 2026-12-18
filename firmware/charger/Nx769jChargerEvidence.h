#ifndef NX769J_CHARGER_EVIDENCE_H
#define NX769J_CHARGER_EVIDENCE_H

#include "Nx769jChargerPil.h"

BOOLEAN NxAdspNormalBoot (VOID);

// The UFS owner must establish the two physical handles on the same controller.
typedef struct {
  EFI_HANDLE Modem;
  EFI_HANDLE Lun4;
  EFI_HANDLE Lun1;
} NX769J_CHARGER_MEDIA;

EFI_STATUS
Nx769jCollectChargerEvidence (
  IN CONST NX769J_CHARGER_MEDIA *Media,
  IN OUT NX769J_CHARGER_BOOT *Boot
  );

#endif
