# Capture the NX769J panel over CDC

The panel path is verified end to end on the handset. Boot image `c3cc4266` (boot_a readback matched the written image) boots the diagnostic kernel through the Apple logo into the iOS lock screen, and three capture runs returned 26 frames of 8,303,040 validated bytes each. The frames show the kernel console, the Apple logo on black and the lock-screen wallpaper, so the panel, the display copy workloop and the CDC transfer are all confirmed on hardware. Lock-screen input and GPU composition are still separate work.

## Settings on the mode 11 image, December 12, 2026

The handset booted the image recorded in `852bf5b`. Its 96 MiB `boot_a` readback matched SHA-256 `c0b158e7885872587c7ef11f09878592f81c6b4b9d3a1103542a65142d9a968d`. The live GPT selected slot A. Both boot slots were backed up before programming A. The pre-test `boot_a` SHA-256 was `83cf4086f813d1735f5853b7ecc51e74d8764e15b80d9a4ae4acde32bfab208d`.

The 20F66 OS volume mounted on `disk5s1`. The diagnostic kernel printed `Darwin Kernel Version 22.4.0` and booted with `data-persist=0`. The host received two CRC-checked 1116 x 2480 RGB frames from COM7. The first shows the Apple logo. The second shows the iOS Settings list. The Goodix 9916R reported 14 downs and zero bad frames. The captures do not associate a particular gesture with a screen change.

In GPU mode 11 the driver reached stage `b5`. The boot log recorded an alignment fault at `_bzero + 0x44` (`dc zva, x3`, PC `0xfffffff007a943c4`, ESR `0x96000061`, FAR `0xfffffff90b377040`). The caller was `NativeAdrenoPwrupList::pack + 0xe0` (LR `0xfffffff0079df6ec`) from `buildPwrupA750`. The matching `trace.macho` SHA-256 is `ea341f0a0c9c2d6f8858be9b004d616050f6483b5489960a70f75c3508fb9afb`. CDC continued to report activity beyond 260 seconds. CP fence completion and Metal presentation have no result on this image.

Local evidence is under `out/deepseek-device-20261212-183830/`. Images and console logs stay on the test host.

| Artifact | SHA-256 |
| --- | --- |
| `boot.cdc` | `f1f7ffb0f5eee0bb5be95d7b2459d600872061d987a02603fde4602b1a1987ff` |
| `panel.png` (Apple logo) | `133871edca3199653cb650c3eedb08ab8ca0a31b4f0cac284ef558e8f3c794df` |
| `panel-followup.png` (Settings) | `6beb4dc32925aa204c9b12f9fe8a5d278cb59fb98d4775981f2478123f2e5de0` |
| `followup.cdc` | `39ac5b22f3a5d932ada508ba81bcf64464fd2990f09cd803da3d967dcb52a029` |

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
