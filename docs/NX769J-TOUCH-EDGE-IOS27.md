# NX769J bottom-edge gestures on iOS 27 (24A446)

## Symptom

The 24A446 RAM image delivered touch contacts and logged accepted report 3 submissions,
but bottom-to-top swipes did not invoke the SpringBoard home or switcher gesture.
The earlier CDC capture `out/sm8650-loop/hw-nmv2-1/final/cdc.raw` contains swipes
starting at y=2460..2479 and ending at y=513..1453 with `missed=0`, while the
digitizer HID service was active and registered.

## Cause

UIKit derives the touch edge type from the digitizer event mask. A contact that starts
within the panel edge must carry `kIOHIDDigitizerEventFromEdgeTip` (0x800) for its whole
life. The original IOHIDFamily dispatch path on this image does not set that bit, so
SpringBoard's screen-edge recognizers see edge type 0 and decline the gesture even when
coordinates and lift events are correct.

The 24A446 IOHIDFamily pin is `IOHIDFamily-2238.120.5`
(`e31e90a24c27ad6cbe981650d12a1a41240605b03`). Its `IOHIDEventDriver` dispatch is
IOHIDEventService vtable slot 198. The 24A446 class has 220 slots with the PAC
discriminators recorded in the UniXNU-houji iOS 27 reference; every slot is checked
before a copied vtable is installed.

## Change

`package/keys/NativeHidInput.cpp` now includes an arm64e vtable wrapper around
`IOHIDEventDriver::dispatchEvent` for this board's own driver only.

* A digitizer finger event is marked when its touch mask begins at a position within
  48 panel pixels of any edge. For the 1116 x 2480 NX769J panel and the driver's
  normalised 0..65535 coordinates the thresholds are
  `48*65536/1116` and `48*65536/2480`.
* The edge state is retained for the contact lifetime, including lift events, and is
  also stamped on the parent digitizer collection when any child is marked.
* The wrapper is installed only on `IOHIDEventDriver` or `AppleUserHIDEventService`
  after all 220 slot signatures verify. The copied table is signed for its new slot
  addresses with the 24A446 discriminators. Other classes and other OS builds keep
  their original table.
* Status heartbeats report `NX769J HID edge wrapper installed` and a changed
  `NX769J HID edge begun=N at_edge=N skipped=N` row.

The NX769J source does not include `IOKit/hid/IOHIDEvent.h`: the public IOHIDFamily
drop used by the build lacks the transitive `IOHIDEventTypes.h`. The adapter uses the
24A446 event vtable and `OSArray` child access instead, matching the reference
implementation's ABI assumptions.

## Build check

The D94AP GOP/input archive build compiles `kits/nx769j/keys/NativeHidInput.cpp`
with the XNU arm64e records and the pinned IOHIDFamily headers, then verifies the
owned `NativeHidInput` IOHIDDevice vtable against
`scripts/hid-device-24A446-d94ap.json`. The successful run reported:

```text
NX769J HID: 207 IOHIDDevice slots, 54 original bindings
```

## Hardware check

The [December 16 hardware cycle](NATIVEMETAL-IOS27-HARDWARE.md) reached the lock
screen. The 24A446 capture records `NX769J HID edge wrapper installed` at device
time 93.104054 seconds and the touch HID service reports
`driver=1 registered=1 active=1`.

No physical gesture was generated during the unattended run. The last report has
52500 polls, two frames, zero contacts and zero downs. Press and lift counters are
zero. Wrapper installation is verified. Edge classification and the SpringBoard
home/switcher response remain unverified. The controlled test remains two slow
bottom-edge swipes followed by the edge counters and UI response.
