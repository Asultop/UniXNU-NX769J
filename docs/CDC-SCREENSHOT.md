# Capture the NX769J panel over CDC

The panel path is verified end to end on the handset. Boot image `c3cc4266` (boot_a readback matched the written image) boots the diagnostic kernel through the Apple logo into the iOS lock screen, and three capture runs returned 26 frames of 8,303,040 validated bytes each. The frames show the kernel console, the Apple logo on black and the lock-screen wallpaper, so the panel, the display copy workloop and the CDC transfer are all confirmed on hardware. Lock-screen input and GPU composition are still separate work.

## Remove the AMFI latch before expecting a screen

The 20F66 kernel waits about 30 seconds for an `ApplePMGRNub` service that this platform never publishes, then panics with `AMFI: No PMGR?` at `ConfigurationSettings.cpp:152`. On the handset that panic lands roughly 100 seconds into a boot, after the panel has already drawn the lock screen, so a boot without the patch looks like console text and then a stopped system. Build the diagnostic kernel from a patched copy:

```sh
python3 scripts/patch-amfi-no-pmgr.py kernel.macho kernel.no-pmgr.macho
```

The patch replaces the service-name lookup at `0xfffffff004701750` in `__PLK_TEXT_EXEC` with `b +0x88` (`0x14000022`), which skips the latch and leaves the rest of AMFI running. Check the word at that virtual address in the emitted kernel before booting, and drop the step to restore the stock behaviour. With the patch the same image stays up past 284 seconds with 212 processes and SpringBoard presenting.

## Use

1. Keep the successful image. Build both the board display and CDC archives into a separate diagnostic kernel. Add `nx769j-shot=1` alongside `nx769j-cdc=1` **only to its XNU entry**. Stock menus leave capture disabled. This command cannot be added to a running kernel from the PC. That kernel arms capture only when the panel geometry, row stride and scanout extent match, and allocates the 8,303,040-byte RGB buffer on the first request: an allocation of that size at display start returned NULL on the handset, so the first request pays for it. A boot whose panel does not match arms nothing and answers every request with `NOTREADY`.
2. Boot that diagnostic kernel when ready and leave a recognizable, non-sensitive screen visible. Close any serial monitor that owns the CDC port. Use a trusted USB host: the boot flag grants the connected host access to visible pixels for this boot. The request token identifies the transfer; it does not authenticate the host.
3. On the PC, from the board checkout, run:

   ```powershell
   py -m pip install pyserial
   py scripts/capture-nx769j-screen.py --out desktop.png
   ```

   The receiver selects `1209:316d` with identity `NX769J-20F66`; `--port COMx` further restricts that selection. It never opens `05c6:9008`, sends EDL, reads a partition or writes an image to the phone. A complete capture replaces the named **host** PNG. A timeout, bad CRC or missing chunk leaves an existing file intact.

## Wire format, version 1

| Direction | Record |
| --- | --- |
| Host to normal XNU worker | `NX769J SHOT1 <token>\n`; the token is eight lowercase hex digits |
| Device to host | `\r\nNXSHOT1 <token> <offset> <crc>\r\n`, immediately followed by `min(3072, remaining)` raw RGB bytes |
| Unsupported geometry or no capture memory | `\r\nNXSHOT1 <token> NOTREADY\r\n` |

Offset (from byte zero) and IEEE CRC-32 of the chunk are eight lowercase hex digits. V1 is fixed at 1116 x 2480, RGB888, top row first, with no alpha or row padding. Completion requires exactly 8,303,040 validated bytes at consecutive offsets. The panel copy runs under the display copy workloop gate, including when the desktop is idle, and it reads the scanout directly, so a panel that still shows the firmware console is captured as it appears. The USB worker sends the resulting immutable RAM snapshot without holding the display gate. Console text may appear **between** records. Session records do not enter the replayable log ring. Disconnect, bus reset or DTR drop invalidates the request. An idle transfer releases its snapshot after 15 seconds without progress. One request per second is accepted, and a request that arrives while a snapshot is still copying, or whose snapshot was released mid-copy, answers `NOTREADY` instead of being queued; repeat it. Panic still uses its own EDL interpreter; a panic or interrupted capture is not a PNG.

## Keep the console alive

The console is polled: one worker thread owns the controller, drains a ring in
`package/usb/Nx769jCdc.c` and re-arms it. Everything else only appends, so the
console goes silent whenever the poll owner stops being scheduled, even though
the host keeps a configured port. A boot that put a 20 ms SPMI sampler on a
thread call with a hundred-thousand-read bound lost the console at 66.35 s with
no panic line and a frame in flight; the sampler is now a kernel thread at
100 ms with a one-second backoff, and the worker has a guard for the same class
of failure from the host side:

- A queued byte that does not move for three seconds means the host stopped
  consuming while DTR stayed up. The worker logs
  `NX769J CDC transmit queue stalled at N bytes`, re-arms with eight 250 ms
  retries, and counts both events.
- A failed `dwc3_start()` is retried rather than logged once, so a controller
  that refuses a re-arm is retried every two seconds instead of staying dead.
- The EDL handover window is five idle seconds with a thirty-second absolute
  cap, so a host that asks and stops talking cannot hold the controller.
- The heartbeat prints `NX769J CDC rx N dropped M stalls S rearms R`, which is
  the line to read when a capture stops on its own.

`out/cdc-shot-host/keepalive.py` holds a run to the same standard from the host
side: it matches the console by device descriptor instead of a port name,
reconnects with a two-second backoff, keeps draining so the device ring never
fills, asks for a frame at a fixed interval and writes one CSV row per event.

## Acceptance

Host tests exercise the board RGB conversion and wire encoder against the Python decoder, and exercise session cancellation against the DWC3 event simulator. For hardware acceptance, compare the PNG with the visible panel (orientation, colors and top/bottom edges); then change pages and request another frame. Record the tested boot-image SHA-256 and which UI action was visible. Do not commit personal screenshots.
