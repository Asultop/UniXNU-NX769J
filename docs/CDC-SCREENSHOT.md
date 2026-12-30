# Capture the NX769J panel over CDC

## 24A446 supervised previews

The diagnostic RAM image selects `nx769j-fb=1`. This sends screen content
to the connected host. The resident skip-prelink kernel uses the same
argument. After selected GOP copies it samples the 1116x2480 scanout.
The observer publishes V3 rows over CDC. Omit this argument and rebuild the
payload to disable it. Keep captures private. Use the normal [watchdog capture](EARLY-CDC.md)
and extract PNGs offline with Python and Pillow:

```sh
python scripts/nx769j-milestone.py out/ios27/ram08/boot.cdc
python scripts/nx769j_gop_preview.py out/ios27/ram08/boot.cdc --out out/ios27/ram08/previews
```

### Follow a Resident capture

Run the following command alongside the existing CDC collector. It only
reads the growing file. Use `--replay` to process an existing capture.

```sh
python -B scripts/nx769j_gop_live.py RUN/handset-cdc
```

`live/index.json` identifies the last complete GOP image. In R267,
`live/mini/index.json` tracks a separate 144 by 320 RGB565 preview of
the converted staging buffer. Its center samples come from the completed
GPU conversion. Neither feed proves the physical panel latched the frame.
Wait for `file` before opening an image. Check `sample_us` and `age` on
the device clock. The age can lag wall time during console gaps.

The staging sampler uses one independent slot at most every four seconds.
Touch, a stationary hold, the 250 ms release cooldown and scripted gestures
suspend sampling. Staging rows older than three seconds are discarded.
The worker can resume an interrupted full GOP image. Only a complete set
of 320 valid rows produces a staging PNG. Each `NX769J MINI V1` row carries
sequence, copy, microseconds, row, CRC32 and 288 bytes as lowercase hex.
The CRC covers eight little-endian 32-bit words followed by raw RGB565 data.
The words are sequence, copy, time low, time high, row, 1, 144 and 320.
Mini sequences are independent of V3 and never consume a GOP sample.

The callback timestamps CPU copies on the device with `mach_absolute_time`
converted to microseconds. After the store barrier and before the log
redraw, V3 samples 1116x2480 pixels. For a checked, single-plane BGRA
copy it borrows the source mapping until the callback returns. Use its
actual row pitch (4608 bytes on run 20), not the 4464-byte GOP stride.
Conversions and unsupported source layouts use the finished GOP mapping.
`cached` counts source samples, not panel readbacks. RGB565 retains the
pixel grid but not the full color depth. The log strip does not appear in
these PNGs. Use the [panel checks](EARLY-CDC.md#d94ap-panel-log-and-native-swipe)
and confirm the physical screen separately.

`GOP time=copy` measures the CPU transfer. `time=gap` includes time without
a submitted frame, even during boot. `time=probe` measures the callback.
Compare the counts and units, not USB arrival times. None measures GPU
execution or panel refresh rate.

The two-slot queue holds about 10.6 MiB and accepts up to twelve samples.
`capture_us` measures the time from the callback timestamp through sampling,
not USB delivery. If queue allocation or worker startup fails, the console
reports `preview=0 timing only`. After the logo and transition samples,
minimum intervals are 2, 10, 30, 25, 30 and then 40 seconds. Repeated
images are retried at most twice a second. The full queue is freed
after twelve accepted samples. A gap cannot establish a freeze or a later
unlock. `GOP timing` measures only the span between confirmed logo samples.
The `other` marker may still show a fading logo. Use the last clear image
and the first clear new image to bound a visual transition, not the CDC
receive time, swap number, overlay handoff or duration of the host run.

The D94AP observer also checks a narrow bright bar with dark margins near
the bottom of each CPU copy. The search uses the original half-scale grid
(top rows 1190 to 1228), including the lower resting position in run 14.
The separate `band` probe measures the region above it. It samples every
sixth native pixel at x=241..869 and y=2241..2375. It matches 32 to 800
samples with mean RGB of at least 64. This excludes the info button and
rejects a white screen. It is not an OCR or language detector. The probes
budget 16 bar and 48 band reports, plus the end of any open run. Both keep
working after the final preview. Each record identifies the current
copy and the preceding observation on the same device clock.

```text
NX769J GOP bar=1 copy=10 us=224005000 prev=9 prev_us=224001000
```

In this example the pattern appeared between two copies 4000 microseconds
apart. `GOP bar` reports that interval only for adjacent copies. A missing
baseline, repeated state change or skipped copy makes the result partial.
The bar can move, dim or appear on another screen. Check the nearest PNG for
context. Verify physical input and unlock independently. Once the log budget
is spent, a missing edge provides no information about later frames.

`GOP blank` is a separate timestamp for a completed GOP clear. The display
can blank without sending another surface. The first 16 clears use the form
`NX769J GOP blank=1 after_copy=947 us=253000123`. Compare `after_copy` with
the last captured surface and later totals. A clear is not a new PNG, proof
of panel power state or evidence of a process exit. A black image delivered
by the compositor as a regular copy is not a clear event either.

A `GOP span` record describes a closed run of matching copies. `first` and
`last` are inclusive. `observed` is `last_us - start_us`. `outer` is
`end_us - before_us`, from the preceding nonmatch to the following nonmatch
or clear. If the preceding sample is unknown, the upper bound is unknown.
A clear resets both baselines. A skipped copy discards the open interval.
Never add the intervals or treat them as the duration of a screen, a text
string or a completed gesture. In particular the bar can stay lit while the
text band fades. No final record means no closed interval was established.

The worker emits the following versioned line. No extra poller, host port
or feed channel is needed. A full queue never makes the copy path wait.

```text
NX769J FB V3 sequence copy device_us row repeats crc32 hex_payload
```

Each packet covers identical consecutive rows starting at zero-based `row`.
A 2232-byte payload is 1116 little-endian RGB565 pixels. A shorter payload
contains LE16 run length and LE16 pixel pairs totaling 1116 pixels. CRC-32
covers little-endian `u32 sequence, u32 copy, u64 device_us, u32 row,
u32 repeats, u32 width, u32 height` followed by the encoded bytes. The worker sleeps in proportion
to packet size. It retries a busy console at most seven times per packet.
Do not count a partial frame. Reject bad CRCs, mixed boots or versions,
conflicting timestamps, row overlaps and non-monotonic copy order. An
identical retransmission is harmless. The decoder also accepts V2 (558x1240,
CRC without width and height) and untimed 144x320 `NX769J FB` captures from
earlier images. It rejects mixed versions and never synthesizes times.

The milestone report separates transport, GOP retirement, HID registration,
physical input and user-visible results. `cdc frames PASS` checks row integrity,
not the picture or the panel. `PARTIAL` includes incomplete images and a run
without a new copy. A missing gauge or GPU trace is not a failed hardware test.

ram07 and ram08 each returned two complete previews. They show a white Apple logo with
horizontal gaps on black. No later UI or physical panel result was verified.

On ram09 the batch page-attribute update also synchronized dirty cache lines
when leaving write-back memory for a non-RT mode. With the same capture
code, all three GOP previews showed an intact white logo, with identical
RGB565 bytes across three independent copies. This does not establish that
the lock screen appeared or that the hardware display engine scanned out.

The following 20F66 sections preserve the earlier full-frame screenshot
implementation and handset captures. Current 24A446 preview instructions are
above.

## Historical 20F66 full-frame capture

The panel path is verified end to end on the 20F66 build. Boot image `c3cc4266` (boot_a readback matched the written image) boots the diagnostic kernel through the Apple logo into the iOS lock screen, and three capture runs returned 26 frames of 8,303,040 validated bytes each. The frames show the kernel console, the Apple logo on black and the lock-screen wallpaper, so the panel, the display copy workloop and the CDC transfer are all confirmed on hardware. Lock-screen input and GPU composition are still separate work.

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

## Historical 20F66 PMGR nub test on RAM boots

The RAM image used the prelinked kernel with `nx769j-pmgr=4 data-persist=0` on
the development XNU entry. Mode 3 released private objects and could not satisfy
a service lookup. See the
[PMGR checks](UEFI-FIRMWARE.md#20f66-ram-state-provider) for the ABI and limits.

On December 13, the first 115-second CDC session returned the Apple logo. The
second used the same image after a fresh readback and captured SpringBoard and
the lock screen. The later screenshot appeared at least 245 seconds after CDC
enumeration. The receiver consumed its own frames while the raw log retained
the console capture.

## Historical 20F66 capture procedure

1. Keep the successful image. Build both the board display and CDC archives into a separate diagnostic kernel. Add `nx769j-shot=1` alongside `nx769j-cdc=1` **only to its XNU entry**. Stock menus leave capture disabled. This command cannot be added to a running kernel from the PC. That kernel arms capture only when the panel geometry, row stride and scanout extent match, and allocates the 8,303,040-byte RGB buffer on the first request: an allocation of that size at display start returned NULL on the handset, so the first request pays for it. A boot whose panel does not match arms nothing and answers every request with `NOTREADY`.
2. Boot that diagnostic kernel when ready and leave a recognizable, non-sensitive screen visible. Close any serial monitor that owns the CDC port. Use a trusted USB host: the boot flag grants the connected host access to visible pixels for this boot. The request token identifies the transfer; it does not authenticate the host.
3. On the PC, from the board checkout, run:

   ```powershell
   py -m pip install pyserial
   py scripts/capture-nx769j-screen.py --out desktop.png
   ```

   The receiver selects `1209:316d` with identity `NX769J-20F66`; `--port COMx` further restricts that selection. It never opens `05c6:9008`, sends EDL, reads a partition or writes an image to the phone. A complete capture replaces the named **host** PNG. A timeout, bad CRC or missing chunk leaves an existing file intact.

## Record and replay a verified reply

Use a fresh directory for each boot. Close the raw console log before capture.
On a watchdog build, start the next reader within the 15-second lease.

```sh
python scripts/capture-nx769j-screen.py --watchdog --console-log boot.cdc --sidecar screen.cdcshot --out screen.png
python scripts/capture-nx769j-screen.py --replay --console-log boot.cdc --sidecar screen.cdcshot --out replay.png
python scripts/nx769j-milestone.py boot.cdc --sidecar screen.cdcshot
```

The first line of the new file is `NXSHOT1 <raw console SHA-256> <token>`
followed by LF and the received bytes. The hash ties a reply to the log the
operator selected. It does not authenticate the device. Never normalize the log.
The second and third commands work offline. Both check the token, consecutive
offsets and each CRC. A request or PNG alone cannot pass. An explicit invalid
sidecar makes the report exit nonzero. Other failed milestones remain diagnostic.
`nx769j-objective-evidence.py` checks `screen.cdcshot` beside each console log.
Keep these captures local. The sidecar contains both screen pixels and log text.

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

### Panel-owner watchdog recheck, December 13, 2026

The eight QEMU cases and full boot_a readback matched image
`5bbb3e0248c88d455a9e9ee81999a7209f48391aeccf1c3cf3a058ce2c1e9c20`.
Local artifacts are under `out/cdc-wd-20261213/panel-owner/`.

* `auto/`: 53 console ACKs, 1,186,524 console bytes and 2,703 validated
  records. The home screen had black margins in the first and last 22 rows.
  Replaying the RGB frame reproduced PNG SHA-256
  `e37d7f3b76b6189b5413d645406818fd4c8d1cd5063b5243636fed4bc7bce971`.
  Explicit CDC-EDL returned to 05c6:9008 on USB 1-2.2.
* `expiry/`: read the installed GPT and 96 MiB image again, then reset
  without programming. Keep DTR asserted after the 34th ACK and continue
  reading without FEED or an EDL request. COM7 detached and COM10 returned
  as 05c6:9008 on USB 1-2.2 after 15.619 seconds. No panic header appeared
  in 1,007,547 console bytes. This tests loss of FEED, not a CPU lockup.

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
