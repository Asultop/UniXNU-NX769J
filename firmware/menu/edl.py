#!/usr/bin/env python3
"""Stage the NX769J recovery action in the pinned power-on selector."""

import shutil
from pathlib import Path

LIB = Path('UniXNUPkg/Library/UniXNULib')
USB = Path(__file__).resolve().parents[2] / 'package/usb'

# Probe/DXE.inc has no Qualcomm SCM protocol. Use the same SMCCC continuation,
# cookie check and failure rollback as the physical observer, without USB I/O.
HELPER = r'''
#define NX_EDL_QUIET_ONLY 1
#include "Nx769jEdl.inc"
#include "Nx769jEdlSmc.h"

EFI_STATUS
NxClearDload (VOID)
{
  CONST CHAR8  *Failure;
  UINT64       Midr;
  UINT64       Level;

  __asm__ volatile ("mrs %0, midr_el1" : "=r" (Midr));
  __asm__ volatile ("mrs %0, CurrentEL" : "=r" (Level));
  Midr &= 0xff00fff0ULL;
  if ((Level != 4) || ((Midr != 0x4100d800) && (Midr != 0x4100d810) && (Midr != 0x4100d820))) {
    return EFI_UNSUPPORTED;
  }
  Failure = nx_edl_clear_dload (edl_smc_quiet);
  UniXNULog ("menu: dload cookie %a", Failure);
  return (AsciiStrCmp (Failure, "DLOAD CLEAR") == 0) ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}

STATIC
EFI_STATUS
NxEnterEdl (VOID)
{
  CONST CHAR8  *Failure;
  UINT64       Midr;
  UINT64       Level;

  __asm__ volatile ("mrs %0, midr_el1" : "=r" (Midr));
  __asm__ volatile ("mrs %0, CurrentEL" : "=r" (Level));
  Midr &= 0xff00fff0ULL;
  UniXNULog ("action: nx769j-edl smccc-v1 EL%u midr=%lx", (UINT32)(Level >> 2), Midr);
  // This image also runs in the A72 QEMU fixture. Never issue board SCM
  // requests there. Accept the three core types observed on the handset.
  if ((Level != 4) || ((Midr != 0x4100d800) && (Midr != 0x4100d810) && (Midr != 0x4100d820))) {
    return EFI_UNSUPPORTED;
  }

  Failure = nx_edl_reset (edl_smc_quiet);
  // A real reset cannot return. Do not follow a failed cookie check with
  // a generic reset, which could silently start the wrong OS.
  UniXNULog ("action: nx769j-edl failed: %a", Failure);
  Print (L"EDL failed: %a\r\n", Failure);
  gBS->Stall (2000000);
  return EFI_DEVICE_ERROR;
}
'''


def extend(name, anchor, addition):
    path = LIB / name
    text = path.read_text(encoding='utf-8')
    if text.count(anchor) != 1:
        raise SystemExit(f'edl: {name} anchor matched {text.count(anchor)} times')
    if anchor + addition in text:
        return
    path.write_text(text.replace(anchor, anchor + addition), encoding='utf-8')


def main():
    if not (LIB / 'Boot.c').is_file():
        raise SystemExit('edl: run from the staged UniXNU package')
    for name in ('Nx769jEdl.h', 'Nx769jEdlSmc.h', 'Nx769jEdl.c'):
        shutil.copyfile(USB / name, LIB / name.replace('.c', '.inc'))
    extend('Internal.h', '  UniXNUActionExit,\n', '  UniXNUActionEdl,\n')
    extend('Internal.h', '  UniXNUActionEdl,\n', '  UniXNUActionRecovery,\n')
    extend('Internal.h', '  UniXNUActionRecovery,\n', '  UniXNUActionFastboot,\n')
    extend('Internal.h', '  IN CONST CHAR8  *Format,\n  ...\n  );\n', '\nEFI_STATUS\nNxClearDload (\n  VOID\n  );\n')
    extend('Menu.c', '#include "Internal.h"\n', '#include "Nx769jAndroidBoot.h"\n')
    extend('Menu.c', '  RotateMs = Config->RotateSeconds * 1000;\n',
           '''
  // ABL may leave boot-key events queued. Discard those before drawing the
  // menu, with a bound in case the input driver repeats a held key.
  if (gST->ConIn != NULL) {
    for (Index = 0; Index < 32; ++Index) {
      if (EFI_ERROR (gST->ConIn->ReadKeyStroke (gST->ConIn, &Key))) {
        break;
      }
    }
  }

  // A recovery restart re-enters this same menu with a different initrd.
  // Wait for an explicit choice even when the console reports no device path.
  {
    EFI_GUID RamdiskGuid = NX_RECOVERY_RAMDISK_GUID;
    VOID *Ramdisk;
    if (!EFI_ERROR (gBS->LocateProtocol (&RamdiskGuid, NULL, &Ramdisk))) {
      RemainingMs = -1;
      RotateMs = 0;
      UniXNULog ("menu: TWRP ramdisk present, waiting for selection");
    }
  }
''')
    extend('Menu.c',
           '    Status = gBS->WaitForEvent (EventCount, Events, &Signaled);\n'
           '    if (EFI_ERROR (Status)) {\n',
           '      Selected = Config->DefaultIndex;  // Focus alone is never confirmation.\n')
    extend('Config.c',
           '      Entry->Action = UniXNUActionBootAndroid;\n',
           '    } else if (AsciiStrCmp (Action, "boot-recovery") == 0) {\n'
           '      Entry->Action = UniXNUActionRecovery;\n')
    extend('Boot.c', '      return EFI_ERROR (Status) ? Status : Android->Boot (ImageHandle);\n    }\n',
           '''    case UniXNUActionRecovery: {
      EFI_GUID RamdiskGuid = NX_RECOVERY_RAMDISK_GUID;
      EFI_GUID RequestGuid = NX_RECOVERY_BOOT_GUID;
      NX_ANDROID_BOOT_PROTOCOL *Recovery = NULL;
      EFI_STATUS Status = gBS->LocateProtocol (&RamdiskGuid, NULL, (VOID **)&Recovery);
      UniXNULog ("action: boot-recovery: ramdisk %r", Status);
      if (!EFI_ERROR (Status)) {
        Status = Recovery->Boot (ImageHandle);
        UniXNULog ("action: boot-recovery: ramdisk returned %r", Status);
        return Status;
      }
      Status = gBS->LocateProtocol (&RequestGuid, NULL, (VOID **)&Recovery);
      UniXNULog ("action: boot-recovery: request %r", Status);
      if (EFI_ERROR (Status)) {
        UniXNULog ("action: boot-recovery: %r", Status);
        return Status;
      }
      Status = Recovery->Boot (ImageHandle);
      if (!EFI_ERROR (Status)) {
        UniXNULog ("action: nx769j-twrp recovery request verified");
        gRT->ResetSystem (EfiResetCold, EFI_SUCCESS, 0, NULL);
        return EFI_DEVICE_ERROR;
      }
      UniXNULog ("TWRP request failed: %r", Status);
      return Status;
    }
''')
    extend('Config.c',
           '    } else if (AsciiStrCmp (Action, "exit") == 0) {\n'
           '      Entry->Action = UniXNUActionExit;\n',
           '    } else if (AsciiStrCmp (Action, "edl") == 0) {\n'
           '      Entry->Action = UniXNUActionEdl;\n')
    extend('Boot.c', '#include <Protocol/UniXNULoader.h>\n', HELPER)
    # Use the board's EE0-only SPMI request and verified readback. The
    # NX769J PMK8550 restart cell stores the bootloader reason 2 in bits 7:1.
    restart = (Path(__file__).resolve().parents[1] /
               'Platforms/ZTE/nx769jPkg/Drivers/Nx769jRecoveryFatDxe/RecoveryInitrd.h').read_text()
    restart = restart[restart.index('STATIC BOOLEAN\nNxReasonWait'):restart.index('STATIC BOOLEAN\nNxRecoveryReason')]
    extend('Boot.c', HELPER, restart)
    extend('Config.c', '      Entry->Action = UniXNUActionEdl;\n',
           '    } else if (AsciiStrCmp (Action, "fastboot") == 0) {\n'
           '      Entry->Action = UniXNUActionFastboot;\n')
    extend('Boot.c',
           '    case UniXNUActionExit:\n'
           '      UniXNULog ("action: exit");\n'
           '      return EFI_SUCCESS;\n',
           '    case UniXNUActionEdl:\n'
           '      return NxEnterEdl ();\n'
           '''    case UniXNUActionFastboot:
      if (EFI_ERROR (NxClearDload ())) return EFI_DEVICE_ERROR;
      if (!NxRestartMode ((volatile UINT32 *)(UINTN)0xc400000,
                          (volatile UINT32 *)(UINTN)0xc42d000,
                          (volatile UINT32 *)(UINTN)0xc440000,
                          (volatile UINT32 *)(UINTN)0xc500000, 4U)) return EFI_DEVICE_ERROR;
      gRT->ResetSystem (EfiResetCold, EFI_SUCCESS, 0, NULL);
      return EFI_DEVICE_ERROR;
''')
    # Keep a manual recovery entry even with an old or unreadable payload.
    # ConfigLoad has already resolved the default by ID. Never change it.
    extend('Config.c',
           '  Config->SourceLabel = AllocateCopyPool (StrSize (Label), Label);\n',
           '''
  if (Config->EntryCount > 0) {
    UINTN  Idx;

    for (Idx = 0; Idx < Config->EntryCount; ++Idx) {
      if (Config->Entries[Idx].Action == UniXNUActionEdl) {
        break;
      }
    }

    if (Idx == Config->EntryCount) {
      CHAR8   *Id = AsciiDup ("edl");
      CHAR16  *Title = AllocateCopyPool (sizeof (L"EDL (9008)"), L"EDL (9008)");
      UNIXNU_ENTRY *Slot = NULL;

      if ((Id != NULL) && (Title != NULL)) {
        Slot = GrowArray ((VOID **)&Config->Entries, &Config->EntryCount, sizeof (UNIXNU_ENTRY));
      }

      if (Slot != NULL) {
        Slot->Type   = UniXNUEntryAction;
        Slot->Action = UniXNUActionEdl;
        Slot->Id     = Id;
        Slot->Title  = Title;
      } else {
        if (Id != NULL) { FreePool (Id); }
        if (Title != NULL) { FreePool (Title); }
        UniXNULog ("EDL entry allocation failed");
      }
    }
  }
''')
    # Give an unattended failure before ExitBootServices a bounded way out.
    # Give the diagnostic EDL default the same escape to supervised XNU.
    # Never alternate between two failed entries.
    extend('Main.c', '  BOOLEAN          Countdown;\n',
           '  BOOLEAN          RecoveryTried = FALSE;\n')
    extend('Main.c', '  gBS->SetWatchdogTimer (0, 0, 0, NULL);\n  UniXNULogInit ();\n',
           '  if (EFI_ERROR (NxClearDload ())) {\n'
           '    UniXNULog ("menu: dload cookie cleanup failed");\n'
           '  }\n')
    extend('Main.c',
           '    gBS->SetWatchdogTimer (0, 0, 0, NULL);\n'
           '    Countdown = FALSE;\n',
           '''
    if (EFI_ERROR (Status) && !RecoveryTried &&
        (Index == Config.DefaultIndex) && (Config.Timeout > 0)) {
      UINTN  Recovery;

      for (Recovery = 0; Recovery < Config.EntryCount; ++Recovery) {
        if (((Entry->Type == UniXNUEntryXnu) &&
             (Config.Entries[Recovery].Type == UniXNUEntryAction) &&
             (Config.Entries[Recovery].Action == UniXNUActionEdl)) ||
            ((Entry->Type == UniXNUEntryAction) && (Entry->Action == UniXNUActionEdl) &&
             (Config.Entries[Recovery].Type == UniXNUEntryXnu))) {
          RecoveryTried = TRUE;
          Config.DefaultIndex = Recovery;
          Countdown = TRUE;
          break;
        }
      }
    }
''')
    print('edl: installed shared NX769J reset and menu action')


if __name__ == '__main__':
    main()
