#ifndef NX_ANDROID_DESCRIPTION
#define NX_ANDROID_DESCRIPTION L"Restart to HyperOS"
#define NX_ANDROID_DETAIL L"Firmware reset  /  current boot slot"
#endif
#ifndef NX_XNU_DESCRIPTION
#define NX_XNU_DESCRIPTION L"XNU  /  24A446  /  D94AP"
#endif
#ifndef NX_RECOVERY_DESCRIPTION
#define NX_RECOVERY_DESCRIPTION L"TWRP  /  user-selected recovery"
#define NX_RECOVERY_DETAIL L"ABL ramdisk  /  explicit confirmation"
#endif
#ifndef NX_EDL_DESCRIPTION
#define NX_EDL_DESCRIPTION L"Qualcomm 9008  /  debug access"
#define NX_EDL_DETAIL L"NX769J EDL  /  saved boot mode"
#endif
#ifndef NX_RESET_DESCRIPTION
#define NX_RESET_DESCRIPTION L"Firmware reset"
#define NX_RESET_DETAIL L"Restart using the current boot chain"
#endif
#ifndef NX_SHUTDOWN_DESCRIPTION
#define NX_SHUTDOWN_DESCRIPTION L"Power off"
#define NX_SHUTDOWN_DETAIL L"Shut down the handset"
#endif
#ifndef NX_ACTION_DESCRIPTION
#define NX_ACTION_DESCRIPTION L"Firmware action"
#define NX_ACTION_DETAIL L"Run this UEFI action"
#endif
// NX769J's one-shot selector uses the fonts and GOP primitives from UiOcLike.c.
// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <Protocol/UniXNULoader.h>

STATIC BOOLEAN mNxMenu;
STATIC UINTN mNxUnit;
STATIC UINTN mNxRows;
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxInk = PIXEL (0x0E, 0x17, 0x20);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxCard = PIXEL (0x19, 0x27, 0x34);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxFocus = PIXEL (0x1A, 0x3B, 0x42);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxMint = PIXEL (0x83, 0xEA, 0xCB);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxQuiet = PIXEL (0xAE, 0xBF, 0xCE);

STATIC VOID
NxFrame (UNIXNU_UI *Ui, UNIXNU_CONFIG *Config)
{
  UINTN S, X, Y, W, Units;
  CHAR16 Info[96];
  UNIXNU_LOADER_PROTOCOL *Loader;
  EFI_STATUS Status;

  mNxRows = MIN ((UINTN)Config->EntryCount, (UINTN)6);
  Units = 135 + 40 * mNxRows;
  mNxUnit = MAX ((UINTN)1, MIN (Ui->Width / 340, Ui->Height / Units));
  S = mNxUnit;
  W = MIN (Ui->Width - 20 * S, 330 * S);
  X = (Ui->Width - W) / 2;
  Y = (Ui->Height - Units * S) / 2;
  Ui->MenuLeft = X;
  Ui->MenuWidth = W;
  Ui->MenuTop = Y + 37 * S;
  Ui->RowHeight = 40 * S;
  Ui->VisibleRows = mNxRows;
  Ui->FooterTop = Y + (41 + 40 * mNxRows) * S;
  FillRect (Ui, 0, 0, Ui->Width, Ui->Height, mNxInk);
  DrawText (Ui, X, Y, L"NX769J  /  UEFI", S, mNxMint, mNxInk, W);
  DrawMenuText (Ui, X, Y + 11 * S, L"Choose a system", 2 * S, mText, mNxInk, W);
  Y = Ui->FooterTop + 50 * S;
  FillRect (Ui, X, Y, W, S, mNxCard);
  DrawText (Ui, X, Y + 5 * S, L"BOOT DETAILS", S, mNxMint, mNxInk, W);
  Status = gBS->LocateProtocol (&gUniXNULoaderProtocolGuid, NULL, (VOID **)&Loader);
  if (EFI_ERROR (Status)) {
    UnicodeSPrint (Info, sizeof (Info), L"GOP %ux%u  /  Loader unavailable", Ui->Width, Ui->Height);
  } else {
    UnicodeSPrint (Info, sizeof (Info), L"GOP %ux%u  /  Loader v%u", Ui->Width, Ui->Height,
                   (UINT32)(Loader->Revision >> 16));
  }
  UniXNULog ("selector: %s", Info);
  DrawBodyText (Ui, X, Y + 16 * S, Info, S, mNxQuiet, mNxInk, W);
}

STATIC VOID
NxEntry (UNIXNU_UI *Ui, UNIXNU_CONFIG *Config, UINTN Index, BOOLEAN Selected)
{
  UNIXNU_ENTRY *Entry;
  BOOLEAN IsXnu, IsAndroid, IsRecovery, IsEdl, IsReset, IsShutdown, IsFastboot;
  CONST CHAR16 *Description, *DetailText;
  UINTN S, X, W, Y, Ix, Iy;
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL Bg, Fg;
  CHAR16 Detail[128];

  if (Index >= mNxRows) {
    return;
  }
  Entry = &Config->Entries[Index];
  IsXnu = Entry->Type == UniXNUEntryXnu;
  IsAndroid = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "android") == 0;
  IsRecovery = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "twrp") == 0;
  IsEdl = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "edl") == 0;
  IsReset = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "reset") == 0;
  IsShutdown = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "shutdown") == 0;
  IsFastboot = Entry->Id != NULL && AsciiStrCmp (Entry->Id, "fastboot") == 0;
  Description = IsXnu ? NX_XNU_DESCRIPTION :
                IsAndroid ? NX_ANDROID_DESCRIPTION :
                IsRecovery ? NX_RECOVERY_DESCRIPTION :
                IsEdl ? NX_EDL_DESCRIPTION :
                IsReset ? NX_RESET_DESCRIPTION :
                IsFastboot ? L"Android bootloader" :
                IsShutdown ? NX_SHUTDOWN_DESCRIPTION : NX_ACTION_DESCRIPTION;
  DetailText = IsXnu ? NX_XNU_DESCRIPTION :
               IsAndroid ? NX_ANDROID_DETAIL :
               IsRecovery ? NX_RECOVERY_DETAIL :
               IsEdl ? NX_EDL_DETAIL :
               IsReset ? NX_RESET_DETAIL :
               IsFastboot ? L"Restart into ABL Fastboot" :
               IsShutdown ? NX_SHUTDOWN_DETAIL : NX_ACTION_DETAIL;
  S = mNxUnit;
  X = Ui->MenuLeft;
  W = Ui->MenuWidth;
  Y = Ui->MenuTop + Index * Ui->RowHeight;
  Ix = X + 10 * S;
  Iy = Y + 7 * S;
  Bg = Selected ? mNxFocus : mNxCard;
  Fg = Selected ? mNxMint : mNxQuiet;

  FillRect (Ui, X, Y, W, Ui->RowHeight - 2 * S, Bg);
  if (Selected) {
    FillRect (Ui, X, Y, 2 * S, Ui->RowHeight - 2 * S, mNxMint);
  }
  if (IsXnu) {
    FillRect (Ui, Ix, Iy + 2 * S, 18 * S, 14 * S, Fg);
    FillRect (Ui, Ix + S, Iy + 4 * S, 16 * S, 11 * S, Bg);
    DrawText (Ui, Ix + 3 * S, Iy + 6 * S, L">_", S, Fg, Bg, 14 * S);
  } else if (IsRecovery) {
    FillRect (Ui, Ix + 3 * S, Iy + S, 12 * S, 18 * S, Fg);
    FillRect (Ui, Ix + 5 * S, Iy + 3 * S, 8 * S, 14 * S, Bg);
    DrawText (Ui, Ix + 7 * S, Iy + 5 * S, L"R", S, Fg, Bg, 8 * S);
  } else if (IsEdl) {
    FillRect (Ui, Ix + 2 * S, Iy + 5 * S, 16 * S, 12 * S, Fg);
    DrawText (Ui, Ix + 3 * S, Iy + 6 * S, L"EDL", S, Bg, Fg, 14 * S);
  } else {
    FillRect (Ui, Ix + 3 * S, Iy, 11 * S, 20 * S, Fg);
    FillRect (Ui, Ix + 4 * S, Iy + 2 * S, 9 * S, 15 * S, Bg);
    FillRect (Ui, Ix + 7 * S, Iy + 18 * S, 3 * S, S, Bg);
  }
  DrawMenuText (Ui, X + 35 * S, Y + 3 * S, Entry->Title, 2 * S, mText, Bg, W - 40 * S);
  DrawBodyText (Ui, X + 35 * S, Y + 20 * S, Description, S, mNxQuiet, Bg, W - 40 * S);
  if (Selected) {
    Y = Ui->FooterTop + 80 * S;
    FillRect (Ui, X, Y, W, 17 * S, mNxInk);
    if (IsXnu) {
      UnicodeSPrint (Detail, sizeof (Detail), L"iOS 27.0.1  /  24A446 %s", Entry->Args ? Entry->Args : L"");
    } else {
      StrCpyS (Detail, ARRAY_SIZE (Detail), DetailText);
    }
    DrawBodyText (Ui, X, Y, Detail, S, mNxQuiet, mNxInk, W);
  }
}

STATIC VOID
NxStatus (UNIXNU_UI *Ui, UINTN Line, CONST CHAR16 *Text)
{
  UINTN S = mNxUnit, X = Ui->MenuLeft, W = Ui->MenuWidth;
  UINTN Y = Ui->FooterTop + Line * 16 * S;
  FillRect (Ui, X, Y, W, 16 * S, mNxInk);
  DrawBodyText (Ui, X, Y, Text, S, Line == 0 ? mNxMint : mText, mNxInk, W);
}
