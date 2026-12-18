// SPDX-License-Identifier: BSD-2-Clause-Patent
// Private DarwinBoot integration, after the board observer declarations.
#include "NxAdspRuntime.h"
#include "NxAdspProviders.h"
#include "Nx769jAndroidBoot.h"

STATIC BOOLEAN
NxAdspNormalTarget (EFI_HANDLE Startup)
{
  STATIC EFI_GUID Request = NX_RECOVERY_BOOT_GUID;
  STATIC EFI_GUID Recovery = NX_RECOVERY_RAMDISK_GUID;
  VOID *Protocol = NULL;
  UINT64 Cpu = READ_SYSREG (midr_el1) & 0xff00fff0ULL;
  return DarwinCurrentEl () == 4 &&
         (Cpu == 0x4100d800 || Cpu == 0x4100d810 || Cpu == 0x4100d820) &&
         gBS->HandleProtocol (Startup, &Request, &Protocol) == EFI_SUCCESS && Protocol &&
         gBS->HandleProtocol (Startup, &Recovery, &Protocol) == EFI_UNSUPPORTED;
}

STATIC NX769J_CHARGER_MAILBOX *
NxAdspFindMailbox (CONST KERNEL *Kernel, UINT64 Base, UINT64 HeadSize)
{
  NX769J_CHARGER_MAILBOX *Found = NULL;
  if (!Base || !HeadSize || Base > MAX_UINT64 - HeadSize || Kernel->Count > MAX_SEGMENTS) return NULL;
  for (UINTN I = 0; I < Kernel->Count; ++I) {
    CONST SEGMENT *S = &Kernel->Segments[I];
    if (S->Protection != 3 || S->FileSize < sizeof (*Found)) continue;
    if (S->Address < Kernel->Base || S->Address - Kernel->Base > HeadSize ||
        S->FileSize > S->Size || S->FileSize > HeadSize - (S->Address - Kernel->Base)) return NULL;
    UINT64 Address = Base + (S->Address - Kernel->Base);
    for (UINT64 Off = (0 - Address) & 63; Off <= S->FileSize - sizeof (*Found); Off += 64) {
      NX769J_CHARGER_MAILBOX *Box = (VOID *)(UINTN)(Address + Off);
      if (Box->Tag != NX_CHARGE_TAG) continue;
      if (Found || !NxChargerVacant (Box)) return NULL;
      Found = Box;
    }
  }
  return Found;
}

// Abandon a staged request only while the provider files are still data.
STATIC VOID
NxAdspAbort (EFI_HANDLE Volume, BOOLEAN Loaded, CONST NX_ADSP_RUN *Run)
{
  if (Run->Committed) {
    // Never dispatch another entry on top of partially started drivers.
    // The EFI watchdog was armed before the first StartImage call.
    Print (L"NX769J ADSP stopped after provider commit\n");
    CpuDeadLoop ();
  }
  if (Loaded) NxAdspProvidersDiscard ();
  if (Volume) NxAdspRamClose (Volume);
}
