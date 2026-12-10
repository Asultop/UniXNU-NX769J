/** @file
  NX769J PMIC side keys for the Silicium console keypad driver.
  SPDX-License-Identifier: BSD-2-Clause-Patent
**/
#include <Uefi.h>
#include <Configuration/BootDevices.h>
#include <Guid/ConsoleInDevice.h>
#include <Guid/EventGroup.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DebugLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/EfiKeypadDevice.h>

#include "ShengSpmiKeys.h"

// SPMI bus 0, EE 0, from the NX769J vendor_boot device tree.
STATIC CONST struct sk_arbiter mBus = {
  (volatile UINT32 *)0x0C400000, (volatile UINT32 *)0x0C440000, 0
};
STATIC struct sk_keys    mKeys;
STATIC struct sk_filter  mFilter;
STATIC BOOLEAN           mStopped;
STATIC UINTN             mRetryTicks;

STATIC EFI_STATUS EFIAPI
ResetKeys (KEYPAD_DEVICE_PROTOCOL *This)
{
  ZeroMem (&mFilter, sizeof (mFilter));
  mRetryTicks = 0;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
GetKeys (KEYPAD_DEVICE_PROTOCOL *This, KEYPAD_RETURN_API *Queue, UINT64 Delta)
{
  UINT8         Pressed;
  UINT8         Events;
  EFI_KEY_DATA  Key = { 0 };

  if (mStopped) {
    return EFI_NOT_READY;
  }
  if (mRetryTicks != 0) {
    --mRetryTicks;
    return EFI_NOT_READY;
  }
  if (sk_sample (&mBus, &mKeys, &Pressed) != 0) {
    // A busy observer channel can recover. Retry after one second.
    mRetryTicks = 50;
    return EFI_DEVICE_ERROR;
  }
  // KeypadDxe polls every 20 ms. Debounce both edges and repeat volume only.
  Events = sk_step (&mFilter, Pressed, 25, 7);
  if (Events & SK_KEY_VOLUP) {
    Key.Key.ScanCode = SCAN_UP;
    Queue->PushEfikeyBufTail (Queue, &Key);
  }
  if (Events & SK_KEY_VOLDOWN) {
    Key.Key.ScanCode = SCAN_DOWN;
    Queue->PushEfikeyBufTail (Queue, &Key);
  }
  if (Events & SK_KEY_POWER) {
    Key.Key.ScanCode = SCAN_NULL;
    Key.Key.UnicodeChar = CHAR_CARRIAGE_RETURN;
    Queue->PushEfikeyBufTail (Queue, &Key);
  }
  return EFI_SUCCESS;
}

STATIC KEYPAD_DEVICE_PROTOCOL mDevice = { ResetKeys, GetKeys };

STATIC VOID EFIAPI
StopKeys (EFI_EVENT Event, VOID *Context)
{
  mStopped = TRUE;
}

EFI_STATUS EFIAPI
Nx769jKeysEntry (EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable)
{
  EFI_HANDLE  Controller = NULL;
  EFI_EVENT   ExitEvent;
  EFI_STATUS  Status;
  int         Result;

  Result = sk_open (&mBus, &mKeys);
  if (Result != 0) {
    DEBUG ((DEBUG_ERROR, "NX769J keys: SPMI PON lookup failed %d\n", Result));
    return EFI_UNSUPPORTED;
  }
  DEBUG ((DEBUG_INFO, "NX769J keys: PON APID %d, GPIO6 APID %d\n", mKeys.pon, mKeys.gpio));
  Status = gBS->CreateEventEx (EVT_NOTIFY_SIGNAL, TPL_NOTIFY, StopKeys, NULL,
                               &gEfiEventExitBootServicesGuid, &ExitEvent);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  // Mark the built-in controller as console input. ConnectAll binds KeypadDxe
  // and ConSplitter on this handle, alongside any attached USB keyboard.
  Status = gBS->InstallMultipleProtocolInterfaces (
                  &Controller, &gEfiDevicePathProtocolGuid, &KeypadDevicePath,
                  &gKeypadDeviceProtocolGuid, &mDevice, &gEfiConsoleInDeviceGuid, NULL, NULL);
  if (EFI_ERROR (Status)) {
    gBS->CloseEvent (ExitEvent);
  }
  return Status;
}
