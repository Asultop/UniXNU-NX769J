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

## Development watchdog

For a tethered development image only, append `nx769j-cdc-wd=1` to the XNU
entry with `nx769j-cdc=1`. Leave the Android action intact. The normal menu
does not enable the watchdog. Start the reader before booting the handset:

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --watchdog --seconds 120 --require-xnu-marker --out boot.cdc
```

The time budget includes enumeration. Only one tool may own the port. Close
the reader and immediately run `python scripts/capture-nx769j-screen.py --watchdog
--out screen.png` to keep the lease during a screenshot, or run
`python scripts/request-nx769j-edl.py` for an immediate, confirmed EDL request.
Stopping the last reader, including at its time limit, lets the lease expire.

The host sends `NX769J WD FEED `, eight lowercase hex digits and LF every
three seconds. It allows one outstanding request and waits at most six seconds
for CRLF, `NX769J WD ACK `, the same digits and CRLF. Only the current console
can renew the lease. Neither log activity, DTR, a USB restart nor a screenshot
does this. The screenshot reader excludes RGB bytes from ACK matching.

The kernel arms a 45-second deadline at CDC startup, before USB initialization.
Each accepted FEED replaces it with a 15-second deadline. A separate thread
checks every 200 ms. The panic CPU checks the same deadline after saving panic
information. Expiry invokes the board EDL sequence without waiting for the USB
poller or trying a normal reboot. A returned reset is retried after five seconds.
This is a software timer. It cannot cover a hang before arming, a stopped system
counter, a total CPU lockup or firmware that never returns. Verify a new
`05c6:9008` attachment on the same cable, not just a disappearing console.

### NX769J checks, December 13, 2026

The macOS guest built 20F66 kernel `e612e27fb1bcbd9d9f264d0db7990482f9e69754967ebb6dbeba0d125eb4c35b`.
Both 96 MiB images passed the eight `scripts/test_power_on_image.py` cases,
including the original Tango entry. Each `boot_a` readback matched its image.
The selector kept UniXNU first, Android second and the eight-second timeout.
Both boots used RAM Data (`data-persist=0`). No other partition was programmed.

| Development image | Observation at USB 1-2.2 |
| --- | --- |
| `77c02837687fd8a37fdde4e576a90b6b9f25c844e877716134f8a23ff3ee4f5d` | 339,101 log bytes and 30 console ACKs in 90 seconds. After stopping feeds without requesting a reset, COM7 disappeared and COM10 returned as 05c6:9008 15.544 seconds after the last ACK. |
| `d3492b0b5eeef178c1c2a9185a10145b2132c4891ae498409af7d0a5f44e71b2` | 298,980 log bytes and 25 console ACKs. The manual EDL handshake returned REQUESTED and firmware call traces, followed by a new 05c6:9008 attachment. |
| Same second image, no CDC open | The host only watched enumeration. The console appeared after boot and 05c6:9008 returned 45.156 seconds after the console appeared. |

Both active sessions also acknowledged a feed on the screenshot link and
returned a verified 1116 x 2480 RGB console frame. The captures show the
console, not SpringBoard. XNU reported eight available CPUs, Goodix 9916R,
key initialization, the 20F66 system volume, SystemCryptex and RAM OwnerData.
Two synthetic HID events do not prove physical key or touch delivery.
Kernel IB fences 4 and 5 completed, but both `nx769j-gpu-ccu=0` and `=1`
reported `VKTEST: FAIL (4 failures)`. Do not infer user GPU rendering from
the kernel transfers. A fully wedged USB controller was not induced.

### Boot health is separate from USB liveness

The December 13 watchdog, ccu1, gpu-tail, ui, lockscreen and repeat-ui logs
all contain `AMFI: No PMGR?` at `ConfigurationSettings.cpp:152`. The panic
console duplicated each character. In gpu-tail another CPU also wrote text
inside the panic. The last two sessions still acknowledged 38 and 43 feeds,
returned CRC-checked console frames and accepted a manual EDL request.

`probe-usb-console.py` keeps saving raw bytes and feeding until the capture
ends, but returns 1 after a board or XNU panic header. Run
`python scripts/nx769j-milestone.py boot.cdc` to review the first failure.
The detector inspects at most 1024 bytes starting at the first panic header
for its reason. It never removes repeated bytes from the capture. Missing a
panic is still possible if the header was lost or interrupted.

Local artifacts are in `out/cdc-wd-20261213/` and its `ccu1/` directory:
`verified.json`, `boot.cdc`, `screen.png`, `trial.log` and `ccu1/no-feed.log`.
Keep the images, logs and personal screenshots off Git.

## Keep the console alive

The console is polled: one worker thread owns the controller, drains a ring in
`package/usb/Nx769jCdc.c` and re-arms it. Everything else only appends, so the
console goes silent whenever the poll owner stops being scheduled, even though
the host keeps a configured port. A boot that put a 20 ms SPMI sampler on a
thread call with a hundred-thousand-read bound lost the console at 66.35 s with
no panic line and a frame in flight; the sampler is now a kernel thread at
100 ms with a one-second backoff, and the worker has a guard for the same class
of failure from the host side:

- A pending console or screenshot transfer with no completed bytes for three
  seconds while DTR is up triggers `NX769J CDC stall`. Idle links do not stall.
- A failed poll or stall triggers up to eight restart attempts 250 ms apart.
  The driver checks HALT before reusing the DMA arena. It keeps unconfirmed
  log bytes and discards the screenshot and partial commands on session loss.
  A failed batch backs off two seconds without extending the watchdog lease.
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
