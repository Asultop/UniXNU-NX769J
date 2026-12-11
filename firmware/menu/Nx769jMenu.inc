#ifndef NX_ANDROID_DESCRIPTION
#define NX_ANDROID_DESCRIPTION L"Restart to HyperOS"
#define NX_ANDROID_DETAIL L"Firmware reset  /  current boot slot"
#endif
// NX769J's one-shot selector uses the fonts and GOP primitives from UiOcLike.c.
// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <Protocol/UniXNULoader.h>

STATIC BOOLEAN mNxMenu;
STATIC UINTN mNxUnit;
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxInk = PIXEL (0x0E, 0x17, 0x20);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxCard = PIXEL (0x19, 0x27, 0x34);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxFocus = PIXEL (0x1A, 0x3B, 0x42);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxMint = PIXEL (0x83, 0xEA, 0xCB);
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL mNxQuiet = PIXEL (0xAE, 0xBF, 0xCE);

STATIC VOID
NxFrame (UNIXNU_UI *Ui)
{
  UINTN S = mNxUnit;
  UINTN X, Y, W;
  CHAR16 Info[96];
  UNIXNU_LOADER_PROTOCOL *Loader;
  EFI_STATUS Status;

  W = MIN (Ui->Width - 20*S, 330*S);
  X = (Ui->Width - W) / 2;
  Y = (Ui->Height - 215*S) / 2;
  Ui->MenuLeft = X;
  Ui->MenuWidth = W;
  Ui->MenuTop = Y + 37*S;
  Ui->RowHeight = 40*S;
  Ui->VisibleRows = 2;
  Ui->FooterTop = Y + 121*S;
  FillRect (Ui, 0, 0, Ui->Width, Ui->Height, mNxInk);
  DrawText (Ui, X, Y, L"NX769J  /  UEFI", S, mNxMint, mNxInk, W);
  DrawMenuText (Ui, X, Y + 11*S, L"Choose a system", 2*S, mText, mNxInk, W);
  Y = Ui->FooterTop + 50*S;
  FillRect (Ui, X, Y, W, S, mNxCard);
  DrawText (Ui, X, Y + 5*S, L"BOOT DETAILS", S, mNxMint, mNxInk, W);
  Status = gBS->LocateProtocol (&gUniXNULoaderProtocolGuid, NULL, (VOID **)&Loader);
  if (EFI_ERROR (Status)) {
    UnicodeSPrint (Info, sizeof (Info), L"GOP %ux%u  /  Loader unavailable", Ui->Width, Ui->Height);
  } else {
    UnicodeSPrint (Info, sizeof (Info), L"GOP %ux%u  /  Loader v%u", Ui->Width, Ui->Height,
                   (UINT32)(Loader->Revision >> 16));
  }
  UniXNULog ("selector: %s", Info);
  DrawBodyText (Ui, X, Y + 16*S, Info, S, mNxQuiet, mNxInk, W);
}

STATIC VOID
NxEntry (UNIXNU_UI *Ui, UNIXNU_CONFIG *Config, UINTN Index, BOOLEAN Selected)
{
  UNIXNU_ENTRY *Entry = &Config->Entries[Index];
  BOOLEAN IsXnu = Entry->Type == UniXNUEntryXnu;
  UINTN S = mNxUnit, X = Ui->MenuLeft, W = Ui->MenuWidth;
  UINTN Y = Ui->MenuTop + Index * Ui->RowHeight;
  UINTN Ix = X + 10*S, Iy = Y + 7*S;
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL Bg = Selected ? mNxFocus : mNxCard;
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL Fg = Selected ? mNxMint : mNxQuiet;
  CHAR16 Detail[128];

  FillRect (Ui, X, Y, W, Ui->RowHeight - 2*S, Bg);
  if (Selected) {
    FillRect (Ui, X, Y, 2*S, Ui->RowHeight - 2*S, mNxMint);
  }
  // A phone outline for Android and a terminal prompt for XNU.
  if (IsXnu) {
    FillRect (Ui, Ix, Iy+2*S, 18*S, 14*S, Fg);
    FillRect (Ui, Ix+S, Iy+4*S, 16*S, 11*S, Bg);
    DrawText (Ui, Ix+3*S, Iy+6*S, L">_", S, Fg, Bg, 14*S);
  } else {
    FillRect (Ui, Ix+3*S, Iy, 11*S, 20*S, Fg);
    FillRect (Ui, Ix+4*S, Iy+2*S, 9*S, 15*S, Bg);
    FillRect (Ui, Ix+7*S, Iy+18*S, 3*S, S, Bg);
  }
  DrawMenuText (Ui, X+35*S, Y+3*S, Entry->Title, 2*S, mText, Bg, W-40*S);
  DrawBodyText (Ui, X+35*S, Y+20*S,
                IsXnu ? L"iOS 16.5 / 20F66 kernel probe" : NX_ANDROID_DESCRIPTION,
                S, mNxQuiet, Bg, W-40*S);
  if (Selected) {
    Y = Ui->FooterTop + 80*S;
    FillRect (Ui, X, Y, W, 17*S, mNxInk);
    if (IsXnu) {
      UnicodeSPrint (Detail, sizeof (Detail), L"DarwinBoot  /  args: %s", Entry->Args ? Entry->Args : L"");
    } else {
      StrCpyS (Detail, ARRAY_SIZE (Detail), NX_ANDROID_DETAIL);
    }
    DrawBodyText (Ui, X, Y, Detail, S, mNxQuiet, mNxInk, W);
  }
}

STATIC VOID
NxStatus (UNIXNU_UI *Ui, UINTN Line, CONST CHAR16 *Text)
{
  UINTN S = mNxUnit, X = Ui->MenuLeft, W = Ui->MenuWidth;
  UINTN Y = Ui->FooterTop + Line*16*S;
  FillRect (Ui, X, Y, W, 16*S, mNxInk);
  DrawBodyText (Ui, X, Y, Text, S, Line == 0 ? mNxMint : mText, mNxInk, W);
}
