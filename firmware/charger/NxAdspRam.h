// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX_ADSP_RAM_H
#define NX_ADSP_RAM_H
#include <Uefi.h>
#include <Protocol/SimpleFileSystem.h>

// A distinct volatile media handle. Never substitute it for modem_a.
EFI_STATUS NxAdspRamOpen (EFI_FILE_PROTOCOL *Root, EFI_HANDLE *Volume);
EFI_STATUS NxAdspRamClose (EFI_HANDLE Volume);
BOOLEAN NxAdspRamSource (EFI_HANDLE Startup, EFI_HANDLE Volume);
BOOLEAN Nx769jCheckAdspFiles (EFI_FILE_PROTOCOL *Root);
#endif
