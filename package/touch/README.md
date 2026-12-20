# Touch screen

The touch controller is a Goodix GT9916R (`goodix,brl-d`, Berlin-D).

## D94AP (24A446)

The supervised RAM image requires `nx769j-hid=1` and `nx769j-touch=1`.
`build-gop-legacy-display-27.py` builds the bus, contact worker and HID adapter
against the retained IOHIDFamily. The SPI digitizer and SPMI side keys have
separate `NativeHidInput` instances, descriptors and work loops. Physical
input uses the unmodified sensor grid. Automated input requires a diagnostic
USB session and an explicit request for each swipe.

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

### Diagnostic swipe replay

The physical observer accepts `NX769J SWIPE <id> <preset>\n` on the 24A446
console. Send one line at a time and wait for a matching reply. Use a fresh
positive decimal ID of up to nine digits for each gesture. A successful
`ping` replies with `event=ready` and arms the idle worker for 60 seconds.
Each completed gesture restarts this interval. The trajectory presets
`left`, `right`, `up`, `down`, `nc`, `cc`, `close`, `home`, `prev` and `next`
follow the [K90 ui-fps scenes](https://github.com/iola1999/hackios-redmi-k90-annibale/blob/09b967f5b67a6d21e72a8bd71003bd19041f0f70/tools/k90auto/ui-fps.py).
`home` is a short swipe from the bottom edge. The interface has no tap,
arbitrary coordinate, key or repeat command.

On R71 the desktop runner defaults to `left360` and `right360`. They
cover the same 70% of the screen width at y=55% in 360 ms instead of
400 ms. The 8 ms sampler generates 47 reports including lift in a
delay-free run. Use `--horizontal-ms 400` for earlier firmware.

On the first desktop page, with the background CDC reader stopped, run

```sh
python scripts/nx769j_ui_run.py --scene desktop --compare --out RUN1
python scripts/nx769j_ui_run.py --scene desktop --compare --horizontal-ms 400 --out RUN2
python scripts/nx769j_ui_run.py --summarize RUN1 RUN2
```

Each session first warms up with a 400 ms pair. The two measured runs
use separate time windows on one connection. Renewing the handshake
does not insert or repeat a gesture. The offline command checks capture
hashes, rejects duplicates, replays the saved extents and sums panel
time before dividing total intervals by time. Incomplete speed groups
remain in the record but have no weight in the summary. Inspect the
screen before interpreting a preset name as a verified scene.

The touch worker samples a single linear motion every 8 ms using absolute
deadlines. A real contact, sensor reset, matching `cancel`, USB session reset
or EDL preparation interrupts playback and disarms it. Wait for `event=end`
before sending another gesture. Treat a timeout, `cancel`, `busy` or `refused`
as an incomplete test and check the displayed screen before retrying.
Only one command fits the observer mailbox. A second command before the
first has been consumed may overwrite it.

`NX769J TL p` uses Mach time in microseconds and coordinates in thousandths.
Phases 1 to 4 indicate down, move, lift and cancellation. Each successful
gesture enables the display timeline until two seconds after lift. The
physical observer writes only the 64-byte command extension advertised
by a matching kernel. The console ring, watchdog offsets, EDL handshake
and boot arguments stay unchanged.

Run `python scripts/test_nx769j_gesture.py` to check the command parser,
the ten trajectories, cancellation, rejection and lift recovery on the host.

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
