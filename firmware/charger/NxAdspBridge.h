// SPDX-License-Identifier: BSD-2-Clause-Patent
// Private DarwinBoot integration, after the board observer declarations.
#include "NxAdspRuntime.h"
#include "NxAdspProviders.h"
#include "Nx769jAndroidBoot.h"
#if defined(NX_PROVIDER_FV) && !defined(NX_PROVIDER_LOAD_ONLY)
#define NX_EDL_QUIET_ONLY 1
#include "Nx769jEdl.inc"
#include "Nx769jEdlSmc.h"
#endif
#ifdef NX_MPSS_BOOT
#include "NxMpssPages.h"
#endif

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

STATIC VOID *
NxFindBox (CONST KERNEL *Kernel, UINT64 Base, UINT64 HeadSize, UINT64 Tag, UINTN Bytes)
{
  VOID *Found = NULL;
  if (!Kernel || !Base || !HeadSize || Base > MAX_UINT64 - HeadSize ||
      Bytes < sizeof (UINT64) || Kernel->Count > MAX_SEGMENTS) return NULL;
  for (UINTN I = 0; I < Kernel->Count; ++I) {
    CONST SEGMENT *S = &Kernel->Segments[I];
    if (S->Protection != 3 || S->FileSize < sizeof (UINT64)) continue;
    if (S->Address < Kernel->Base || S->Address - Kernel->Base > HeadSize ||
        S->FileSize > S->Size || S->FileSize > HeadSize - (S->Address - Kernel->Base)) return NULL;
    UINT64 Address = Base + (S->Address - Kernel->Base);
    for (UINT64 Off = (0 - Address) & 63; Off <= S->FileSize - sizeof (UINT64); Off += 64) {
      UINT64 *Box = (VOID *)(UINTN)(Address + Off);
      if (*Box != Tag) continue;
      if (Found || Bytes > S->FileSize - Off) return NULL;
      Found = Box;
    }
  }
  return Found;
}

STATIC NX769J_CHARGER_MAILBOX *
NxAdspFindMailbox (CONST KERNEL *Kernel, UINT64 Base, UINT64 HeadSize)
{
  NX769J_CHARGER_MAILBOX *Box = NxFindBox (Kernel, Base, HeadSize, NX_CHARGE_TAG, sizeof (*Box));
  return NxChargerVacant (Box) ? Box : NULL;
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
