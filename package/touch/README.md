# Touch screen

The touch controller is a Goodix GT9916R (`goodix,brl-d`, Berlin-D).

## D94AP (24A446)

The supervised RAM image requires `nx769j-hid=1` and `nx769j-touch=1`.
`build-gop-legacy-display-27.py` builds the bus, contact worker and HID adapter
against the retained IOHIDFamily. The SPI digitizer and SPMI side keys have
separate `NativeHidInput` instances, descriptors and work loops. No synthetic
press, Home event or 20F66 canvas correction is used.

The driver checks the RSC version, L14B vote, Berlin identity and checksums.
Only the measured 18 by 40 grid with event buffer `0x10308` starts polling.
`GoodixDigitizer.h` converts the 17856 by 39680 grid to 0..32767 per axis.
Report 3 has ten six-byte slots (tip/confidence, ID, little-endian X/Y) and
a count. A lift retains the last position and clears tip. An empty frame
releases all previous contacts once.

`DigitizerDelivery` tracks the contacts that HID accepted. A refused lift
keeps the last accepted coordinates. The polling worker retries the lift
up to three times between sensor reports. A reused ID must finish the old
lift first. Rejected presses and moves are never replayed. Check `TOUCH
delivery` for accepted presses, lifts, active count, pending ID mask,
refused reports and retry attempts. At rest, require equal press and lift
counts with no active or pending contacts.

On USB check `TOUCH chip`, `ic info`, `running` and advancing `polls` first.
Then wait for `HID touch interface=1 driver=1 registered=1 active=1`. With
a real finger, check `downs`, `contacts` and `HID report=3` status. A clean
report only proves kernel acceptance. Check the panel response separately.

## Shared controller and 20F66 integration

- **`GoodixBus.cpp`**: the bus and power side.
  - The controller's SPI pins (GPIO 48–51) are run by hand as GPIOs. QUP1 SE4 has SPI firmware 0x102 with its FIFO interface disabled, which leaves only GSI DMA.
  - It votes L14B (3.2 V) on through the apps RSC, after checking the `ldob14` entry in the command DB.
  - It drives the reset pin (GPIO 161) and the IO supply switch (GPIO 28).
  - It latches falling edges on the interrupt pin (GPIO 162) in TLMM.
- **`GoodixTouch.cpp`**: the controller side.
  - It runs the Berlin handshake and reads the version and the IC info.
  - On 20F66 a kernel thread reads contacts after each interrupt and passes them to `sweet_hid_touch()` (package/hid) in canvas pixels. The conversion is panel = raw / 16, then canvas = panel + (4, -22).
  - `GoodixContacts.h` checks each complete frame before changing active contacts. Invalid counts, IDs, duplicates and bad checksums keep the previous contacts. A valid empty frame or a controller reset releases them at their last coordinates.

On 20F66 `bsd_init` starts the driver through `patches/xnu/nx769j-probes.patch`. To turn it off, boot with `nx769j-touch=0`. The heartbeat prints the status lines and the frame counters.

Run `python scripts/test_nx769j_touch_contacts.py` for the contact parser and tracker fixture.
