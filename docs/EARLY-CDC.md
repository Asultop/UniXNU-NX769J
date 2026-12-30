# Early USB diagnostics on NX769J

## R115 native CDC migration, host stage

The current implementation order is CDC/USB, touch, display, memory, UFS, GPU
and power. Later modules require fresh implementations. Native CDC now builds
an observer-only bridge and a staged service adapter. Its actual XNU object
does not import controller, display, battery or SPMI providers. The existing
observer remains the sole USB/DMA/EDL owner.

USB telemetry is opt-in and occupies its own cache line after the old mailbox.
Legacy kernels retain their original layout. Reports separate listener,
configuration/DTR, completed TX, processed RX and watchdog/thermal observations;
acceptance=UNVERIFIED is explicit. Host fixtures and provider compilation do not
establish native handset USB. Native loader handoff, independent XNU
heartbeat/thermal integration and HOT migration remain open. No new image or
handset flash is part of R115. See `D:/Unixnu-build/out/r115-cdc/record.json`.

## RAM64, December 15, 2026

The complete RAM63 backup matched `03b4ba0f4e1c650bcf702f67af3b9954f3405b1db295c9a7eba4474cac40d3fb`.
The full boot_a readback matched `5e17427836b4f94cfd42f2c94ffc120081c280ac150611f23d27412ccbc8c1fe`.
CDC SHA256 `34dd1d0e2bc664f265e967b8cc515665cf49439886bdb0c152921c66d4996767`
covered 4,186,038 bytes and 116 ACKs. No panic or UI restart loop was detected.
BCL recorded 6,822 valid samples, no invalid samples and a minimum of 4,135 mV.
TSENS peaked at 64.8 C. Six complete CRC frames show lock digits at 290.099 s
and home at 330.134 s with app icons and blank widget areas. Frame 7 stopped
at row 2396 of 2480. No Preferences launch was observed. CDC-EDL GO preceded
fresh COM10 05c6:9008 on USB 1-2.2 by 0.439 s. See `out/ios27/ram64/hw.log`,
`observed.txt`, `milestone.txt` and `ram64-timeline.png` in the same run directory.

The 24A446 normal boot image starts the USB console after `ExitBootServices`
and before CPU0 branches to XNU. The first data a host can receive includes
DarwinBoot's kernel and video addresses, entry words, EL1 registers, boot
arguments and observer location. A green square alone only records the loader
handoff. The console cannot report an earlier UEFI failure.

## Build the loader

Use the [strict fileset build](../README.md#ios-2701-kernel-diagnostics) to
reach root selection. The standalone target tests `MH_EXECUTE` entry only.
The measured build used UniXNU `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff`,
DarwinBoot `59fcf5d493a579d1a8a81b758a06686ff23f3910` and LLVM from Android
NDK `28.2.13676358`. The test loader also carried the board's USB firmware
observation patch. From this checkout, use a private DarwinBoot source copy
and a new staging directory outside it.

```sh
PATCH="$PWD/patches/drivers/DarwinBoot/nx769j-usb-firmware-observation.patch"
git -C "$PRIVATE_DARWINBOOT" apply "$PATCH"
python3 scripts/build-nx769j-early-cdc.py --llvm-bin "$LLVM_BIN" \
  --binary "$WORK/observer.bin" --darwinboot "$PRIVATE_DARWINBOOT" \
  --stage "$WORK/loader-early"
```

Apply the observation patch once. The script stages `DarwinBootPkg`, applies
`nx769j-early-cdc.patch` and embeds the observer. Put `$WORK/loader-early`
before any other DarwinBoot checkout in EDK II `PACKAGES_PATH`. Rebuild the
normal board FD with `-D NX769J_POWER_ON_MENU=1 -D NX769J_CDC_HAL=1`. Check
that `FVMAIN.Fv` fits `0x410000` bytes, `SILICIUM_UEFI.fd` is `0x300000` bytes
and the extracted DarwinBoot EFI contains the observer binary. Follow the
[normal image procedure](UEFI-FIRMWARE.md#build-and-check-the-image-locally).
Use a separate output path for each candidate and run the entry and both
menu checks in QEMU before handset testing.

The normal menu supplies `nx769j-cdc=1 nx769j-cdc-wd=1 nx769j-cdc-early=1`.
Use the five [supervised SMP switches](../package/cpu/README.md#d94ap-observer-topology)
together. For a one-core fallback replace all five with `cpus=1`, then rebuild
and verify the payload. Never mix `cpumask` with `cpus`.
DarwinBoot allocates 48 low pages for code, stack and DMA, locates the unique
64-byte-aligned `NX27LOG1` mailbox in a writable kernel segment, then starts
MPIDR `0x100` with PSCI. The phone route uses a 2 GiB XNU window in high RAM
and the `0xe3940000` framebuffer. The Android action does not start CPU1.
The eight CPU nodes remain in the ADT. XNU must leave CPU1 and DWC3 to the
observer until an explicit ownership transfer exists.

CPU0 publishes ordered milestones and early exception registers. XNU writers
share a 64 KiB console ring. A busy writer never blocks another CPU or panic. The observer can run through a CPU0 panic. A CPU1 fault, an
unbounded MMIO stall or a SoC hang can still prevent the software watchdog
from running. The observer does not implement the 20F66 screenshot or key
injection commands. Record panel observations separately.

## Capture one attachment

Use Python with pyserial. Run `python scripts/probe-usb-console.py` to list
USB serial functions. Start capture before reset and give each run a new file.
The phone used USB `1-2.2` on this host. Match the actual port location on
other hosts. The legacy console uses `1209:316d` and serial `NX769J-24A446`.
The dual ACM observer uses `1209:316e` and serial `NX769J24A446`. `05c6:9008` is EDL.
COM numbers can change.

### Two USB functions on 24A446

Interface 0 carries CDC logs, diagnostic gestures and the EDL handshake.
Interface 2 accepts short HOT1 requests. The observer uses separate transfer
descriptors, data buffers and DTR state within the original 32 KiB DMA area.
It resets the partial request on a data port disconnect. The Windows selector
can recover a missing console location only from a unique sibling with the
same board serial and composite parent.

The existing capture selector also recognizes interface 0 on the dual device.
For a kernel-owned watchdog use passive capture. Leave that capture running
when using the second port.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --seconds 180 --out boot.cdc
python scripts/nx769j_hot.py ping
python scripts/nx769j_hot.py status
python scripts/nx769j_hot.py touch
python scripts/nx769j_hot.py base
```

The wire format uses the NX789J 20-byte little-endian HOT1/HOTR header
and payload CRC32. Supported requests are ping (1), status (0x7690) and
set profile (0x7691, one 32-bit value). The reply contains board version,
readiness, last applied sequence and profile. The client waits for XNU to
acknowledge the requested sequence and profile. A reboot restores `base`.
The port has no file transfer, process launch, tunnel or partition commands.

| Profile | Behavior |
| --- | --- |
| base | Original touch, latch and fence timers |
| touch | Keep 1 ms polling for 96 iterations after activity |
| desktop | Shorter interactive fallback and latch polls at 120 Hz |
| both | Combine both experiments |
| hold | R86 only. Keep the current GPU interactive vote for 650 ms after touch and check for two idle samples. The vote expires by 950 ms and thermal limits take priority. |

The automated comparison owns both serial ports. End a standalone capture
before starting it. Start on the main Home Screen and avoid physical touches
during the run. Use the measured panel rate and a new output directory.

```sh
python scripts/nx769j_ui_run.py --scene desktop --hot-compare desktop \
  --hz 120.7 --rounds 2 --out out/desktop-abba
```

One warm-up pair precedes four equal runs in A/B/B/A order. The runner
attempts to restore the prior profile even if capture fails. A missing
latch window invalidates the comparison. Touch-to-HID times cover the
sensor read and HID submission. First-latch measurements include subsequent
composition and display work.

### Capture through a kernel fault

For a 24A446 test boot, start this command before reset. It waits for CDC,
prints the DarwinBoot handoff and XNU checkpoints and saves the original
bytes. It does not open the 9008 port or reset a phone that is already in EDL.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --watchdog-until-fault --out boot-fault.cdc
python scripts/nx769j-milestone.py boot-fault.cdc
```

The host requires the 45/15 second banner and checks one new FEED after a
panic or early exception. A reply to an earlier FEED cannot satisfy that
check. The host then stops feeding but keeps reading through disconnect,
so the raw file retains the panic tail. It checks for a fresh `05c6:9008`
on the original USB path. An unexpected link loss leaves the last accepted
FEED unknown. The probe reports a reattachment separately in that case.

Add `--edl-on-fault` to the capture command to request EDL on the same
CDC handle. Use `--seconds 198` for a full 24A446 root boot. The probe
waits for the post-fault ACK, stops FEED and drains the console before
sending PREPARE. It sends GO only for the challenge returned on that link.
If the exchange fails, CPU1 still has its independent 15 second lease.
Leave the second serial client closed. A boot failure returns a nonzero
status even when the phone reached EDL.

`ram01` recorded a PID 1 panic followed by ACK 23 and GO. COM20 detached
and COM10 (`05c6:9008`) appeared on USB 1-2.2 after 0.479 s. `ufs03`
used expiry alone and returned in 15.460 s after the last ACK. Both runs
had the same CPU1 observer. Neither proves recovery if CPU1 itself stops.

The host records monotonic FEED, ACK, link loss, GO and enumeration times.
It distinguishes an explicit GO from lease expiry. GO can return in under a
second. Without GO, the nominal lease is 15 seconds after FEED, or 45 seconds
at boot without a FEED. An uncertain GO or FEED write leaves the cause unknown.
A failed PREPARE cannot send GO. Keep the failed capture even if EDL returns.
By default the probe observes USB for up to 60 seconds after capture
without reopening either serial function. See [reset history](#reset-history)
for an optional second capture. If the path goes empty and the same
24A446 console returns, it observes for up to 55 seconds from that new
attachment, once. It never feeds that attachment. A subsequent 9008 still
fails the original boot's direct-return check.

The default 145 seconds include enumeration and a 25-second recovery reserve.
Even without a fault, the probe stops feeding when it reaches the recovery
budget. This ends the test boot. Allow more time with `--seconds` for a
longer run. Do not combine this mode with `--watchdog-acks`. Exit status 1
can mean XNU failed even when the recovery check passed.

For an explicit return at the end of a healthy capture, add `--edl-at-end`.
It requires a pinned USB location and `--watchdog-until-fault`. It uses the
existing CDC handle only after the armed banner, XNU IRQ marker and a recent
completed FEED. A missing marker, late fault or stale ACK does not qualify.
Without a fresh READY response the host sends no GO and lets the lease expire.

For the D94AP RAM image with `nx769j-opp-ro=1`, add `--thermal-stop-c 90`
to a supervised `--edl-at-end` capture. The host accepts a whole-degree
test ceiling from 1 through 90. It stops FEED at the first reading at or
above the ceiling, an incomplete group, or 35 seconds without a new THERM
sequence from open or the previous sample. Duplicate messages do not renew
the deadline. It uses the same lease, IRQ and ACK checks for GO, then checks
the original USB path. A thermal stop returns 1 even after successful EDL.
This is an experiment stop condition, not thermal regulation. Sampling is
sparse and the host cannot observe a peak between reports.
The host still requires a new 9008 on the same physical path. Omitting the
flag preserves the watchdog-only expiry test.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --watchdog-until-fault --edl-on-fault \
  --edl-on-ui-loop --edl-at-end --thermal-stop-c 90 --seconds 317 --out boot-ui.cdc
```

### Distinguish process failures from a kernel panic

The 24A446 DEVELOPMENT build with `nx769j-cdc-early=1` prints exit status
and reason for PIDs 1 to 64. It skips exec shadow tasks. When the current
64-bit init task exits, the log includes its image addresses, shared cache
slide and up to 16 user frames. Use the binaries from the same build. Keep
raw captures local. The live probe and offline parser remove interleaved
watchdog replies before interpreting complete lines.

On December 14, 2026, `ram02` mounted the OS, SystemOS and volatile OwnerData.
`tzinit`, `launchd_cache_loader` and `init_exclavekit` exited normally.
PID 1 aborted. Frame 8 returned to the call site of `_os_lockdown_mode_enabled`.
The 24A446 library reads `security.mac.lockdown_mode_state_public`. The
`ram03` kernel exposes the existing state under that read-only name. It
does not change the state or the original interface.

`ram03` reported `Early boot complete. Continuing system boot.` and no kernel
panic during capture. SpringBoard PID 30 exited with reason `2/0x5`. Nine
SpringBoard PIDs appeared. There were 283 kqworkloop warnings. A process
start is not a presented frame. Display, HID and GPU remain unverified.

| Boot | CDC bytes | ACKs | Same-path 9008 return |
| --- | ---: | ---: | --- |
| ram02 | 114918 | 23 | 0.466 s after CDC-EDL GO following the panic |
| ram03 | 253483 | 46 | 15.474 s after the last ACK, no GO |

`ram03` full `boot_a` readback SHA-256: `550c9a0511b9929abd6f0180c288d78501753c1d8b4e04a90d80a45dcfcd341b`.
Raw CDC SHA-256: `2f751bc2eb4f991f2328aea1f906e5f6d294c03e54442307b1006b3cc030acae`.

### Capture UI restarts

With `--edl-on-fault --watchdog-until-fault --location 1-2.2`, add
`--edl-on-ui-loop` to request recovery after three distinct SpringBoard or
backboardd PIDs exit with the same nonzero status and reason. The three
records must name the same service. The normal capture does not reset on a
user process exit. Duplicate lines, launches and resource warnings do not
count. A UI loop is not a kernel panic.

The 24A446 exit probe covers these two services through PID 1024 and prints
at most one failing user stack per service when the current task can be
inspected. The host keeps the existing CDC connection, requires a new ACK
and drains output before PREPARE. A busy UI trace need not go silent: the
host starts the exchange after two seconds if the stream is still active.
No response leaves the CPU1 timeout in force. Check the same USB path and
keep failed captures even when recovery succeeds.

On `ram04` the Darwin 26 spawn attribute conversion removed the 283
kqworkloop warnings seen in `ram03`. SpringBoard PIDs 30, 150 and 164
still exited with `2/0x5`. The first stack had 11 entries. Subtracting the
shared cache slide `0x2324000` from PC `0x1aa09a584` puts frame 0 at
`FrontBoardServices+0x97584`, the assertion for `mainDisplay`. There was
no CPU0 panic. The host verified ACK 42 after the third exit, sent GO and
observed COM10 on USB 1-2.2 after 0.465 s. The probe correctly returned 1.

`ram04` full `boot_a` readback SHA-256: `67115049fb30404bc32d74e0df054f2395a3a909949e175f8c75f13bff17bf9d`.
The 162605 CDC bytes have SHA-256 `8c13e6bcec10b5a615d2e144e4f6480063fa64f6f5a287dd2921137c5e82dc74`.

### Check the two watchdog intervals

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --verify-watchdog-return \
  --seconds 95 --out boot-fed.cdc
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --verify-unfed-return --seconds 105 --out boot-unfed.cdc
```

Run these on separate boots. The fed test sends one token every three seconds,
requires its ACK within six seconds and stops after four ACKs. The second test
keeps DTR asserted without writing a FEED. It requires the observer's 45/15
second banner. The initial lease starts before enumeration, so opening late
can fail the timing check. Both tests require a fresh 9008 on the same USB
path. A serial error or a reset screen alone cannot establish this.

For a longer test, select the number of acknowledged feeds before the host
goes silent. Budget `--seconds` for enumeration, all feeds and the return to
9008. The following run kept the observer alive past the first 45 seconds
and captured the 60-second XNU root timeout. The probe reports the panic
and exits with status 1 even when it verifies the watchdog reset.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --verify-watchdog-return \
  --watchdog-acks 20 --seconds 150 --out boot-long.cdc
python scripts/nx769j-milestone.py boot-long.cdc
```

For continuous capture use `--watchdog` alone with the build and port options.
The default total time for `--build 24A446 --watchdog` is 120 seconds. The
measured 35-second enumeration and 60-second root wait exceeded the old
90-second limit. Captures without the 24A446 watchdog default to 90 seconds.
An explicit `--seconds` overrides the default. To request EDL immediately, close
the capture handle while the lease is live and run
`python scripts/request-nx769j-edl.py --port COM20` using the current CDC port.
Check for `NX769J EDL REQUESTED`, detachment and the new 9008 function.

`--early` accepts the DarwinBoot marker as evidence of handoff. Without it,
`--build 24A446` requires the XNU IRQ marker. The detector separates inserted
CPU1 checkpoint and ACK frames from XNU text while retaining every raw byte.
Live capture and `nx769j-milestone.py` share this decoder. Preserve CRLF in
raw captures. DarwinBoot reports the kernel and argument addresses, video
geometry, entry words, EL1 registers and observer locations. The raw file
also contains the boot arguments. These fields describe the loader state.

XNU checkpoints cover POST, AppleImage4, AMFI, external trust caches and
APFS module startup. When storage is enabled, check SourceStorage stages,
NativeUfs failures and each volume separately. The decoder compares the
requested IOMedia UUID with a ready OS volume in either order. SystemOS,
publication, missing media and `not ready` cannot satisfy that comparison.
BSD selection, the APFS mount call, the VFS mount result, authentication
and a running PID 1 each need their own evidence.
A panic or early exception always fails the boot check. The time to 9008
measures the independent recovery path.

## 24A446 RAM boot display and side keys

The RAM defconfig enables one CPU-presented GOP service and the side-key
sampler. `nx769j-hid=1` forwards physical transitions to IOHIDFamily. Use the [supervised SMP arguments](../package/cpu/README.md#d94ap-observer-topology) with CPU1 reserved. The console decoder
reports one example of each GOP stage and key state. Check the complete
capture for counter progression and failures; duplicate console lines are
not additional events. A loader geometry line alone is not a display test.

1. Require `GOP mapping=1`, `registered=1` and `disp0 match=1 attach=1 start=1`.
2. Check client status, accepted swaps, nonzero CPU copies and retirement.
   Count blanks and transfer errors separately. Check the visible content
   independently. These messages do not prove Adreno work or panel timing.
3. Check the PON and GPIO APIDs, released baseline, increasing poll count,
   faults and parked state. Wait for `HID interface=1 driver=1 registered=1
   active=1`, then press and release one key. Consumer report 2 uses 0x02
   for Power, 0x04 for Volume Up and 0x08 for Volume Down. The released mask
   is zero. `callback yes` means `handleReport` succeeded. It does not prove
   that iOS acted on a key. No synthetic input is generated.
4. Use the normal watchdog capture. Do not send GO from a second process.
   During a long boot the observer returns to 9008 when the feed budget ends.
   A timeout is not an acknowledged CDC-EDL command.

### First D94AP CPU presentation

On the same phone, ram05 reached client open but `backboardd` exited with
signal 10 in a vImage vector load. ram06 changed only the RT and write-combine
RAM attributes, following UniXNU-sheng 639d6a0. At 144.166 s XNU accepted
the first swap. The first three logged copies each transferred 11,070,720
bytes. The third retirement reported `copies=3 blanks=0 errors=0`. Neither
UI service exited during this capture. This verifies a CPU transfer, not
panel content, hardware vsync or GPU acceleration.

`out/ios27/ram06/boot.cdc` contains 193,271 bytes and 51 watchdog ACKs.
The last key sample reported 4,000 polls, no faults and no edges. Stopping
FEED returned COM10 on USB 1-2.2 after 15.463 s. No GO was sent.

### D94AP HID and post-copy diagnostics

On ram07 the original family reported a 0xd0-byte IOHIDDevice. The board
subclass started at 36.423 s. DriverKit started AppleUserHIDEventDriver on
its IOHIDInterface at 199.597 s. Registration was observed at 204.313 s.
No key transitions occurred in 5,125 polls. Allow time for DriverKit after
launchd starts. Use `--seconds 262` or longer to observe this phase.

The [preview decoder](CDC-SCREENSHOT.md) recovered two images from one
624,103-byte attachment with 67 ACKs and no reported ring drops. Stopping
FEED returned the phone to 9008 in 15.463 s without GO.

### D94AP physical input providers

ram08 read the GT9916R version and 18 by 40 IC record at 36.52 s.
AppleUserHIDEventDriver opened the SPMI keys and SPI digitizer at 178.33 s.
Both reported `interface=1 driver=1 registered=1 active=1` at 178.60 s.
The [touch worker](../package/touch/README.md) logged 77,500 polls, two
frames and no contacts, errors or resets. The keys logged 8,625 polls,
no faults and no edges. Neither result proves a physical action reached UI.

The three BGRA copies retired by 146.92 s. Totals were unchanged at 384.28 s.
The source stride was 4,608 bytes, the destination stride 4,464. All 640
preview rows passed CRC, but the white logo was fragmented in both images.
No lock screen or desktop was observed. SpringBoard and backboardd did not
log an exit. The 772,577-byte capture had 115 ACKs and no reported drops.
After the last ACK the phone returned to COM10 on USB 1-2.2 in 15.479 s.

With RAM diagnostics, `NX769J EDGE` summarizes up to 16 real contacts that
start in the bottom 160 pixels. `up` is maximum upward displacement in pixels,
`moves` counts updates, `ms` is elapsed time and `copy` is the last GOP copy
number. Reject a sequence with `missed` or `reset` nonzero. Compare against
the panel and later previews. These rows do not prove SpringBoard unlocked.

### D94AP panel log and native swipe

On `ram10` the operator saw no scrolling XNU text on the panel before or
while the Apple logo was visible. The phone reached a lock screen that
asked for Home. CDC captured 1,388,684 bytes and 143 watchdog ACKs. All five
post-copy previews showed the same logo. They missed the lock screen.

The payload already carries `-v serial=3`. The CDC hooks in
`patches/xnu-12377/nx769j-cdc.patch` run before `disableConsoleOutput`.
XNU selects graphics mode for `v_display = 1`. The D94AP GOP provider
checks that value in `package/display/LegacyDisplayProbe.cpp`. The 20F66
text-console patch changes it to zero, so recheck the graphics handoff
before reusing any part of that patch.

The supervised RAM build keeps graphics mode. With `nx769j-fb=1` and the
supervised boot arguments, a worker reads the published mailbox tail
at most four times a second. It uses XNU's ISO font and the existing video
mapping. The strip at (46,96) shows a header and ten 64-column lines. Long
lines are clipped. The worker skips preview packets and old bytes after a
long scheduling gap. Check `cdc_busy` for lost console chunks as well as observer ring gaps.

Before each full GOP copy the board blocks new panel writes and drains
the current scanline under a spin lock. The callback checks the original
144x320 grid even if the USB queue is full. Grey RGB565 samples are reduced
to black, dim and bright (green codes 0, 1..31 and 32..63). The measured
stencil has CRC-32 `d0ea7d82`. This recognizes all three ram11/12 variants
without accepting an arbitrary bright rectangle. Blank, coloured, unknown
or unavailable frames and transfer errors permanently stop the overlay.
Keep `fb-diff` off so the next frame fully replaces the log. The panic path
attempts a final redraw before handoff only.

`panel start=0 mapped=1` reports the thread and geometry checks. The panel
worker reads at most 32 KiB of recent console bytes per tick, skipping USB
image rows. `panel readback=0` is the pre-swap title check. Later values
count logo generations. `body` counts sampled lit glyph scanlines in the
latest text row, not characters or successful screen refreshes. `handoff`
means drawing stopped. The [timed GOP previews](CDC-SCREENSHOT.md) precede
the overlay; neither the mapping nor a preview proves physical visibility.

After QEMU screening:

1. Show recent kernel lines locally from the first safe framebuffer mapping.
   Keep a readable log area updating across logo redraws until the UI takes
   over. Check a storage milestone and a later line against the same CDC
   capture. Keep the last stage and any fault summary readable during a
   stall without waiting on USB or delaying watchdog recovery. Stop drawing
   over the lock screen. Confirm the panel directly and keep a preview slot
   for the first changed frame. Verify CDC and the return to 9008 separately.
2. Inspect the packed ADT for a single `/buttons` node with `home-button-type`
   set to 2 and no `menu` button. Use a real bottom-edge swipe. Check touch
   down, movement and lift against a visible transition to the Home Screen
   or the normal passcode prompt. Keep synthetic Home input off.

## Phone evidence

These local runs used the normal dual-boot image. Each changed image had
an independent backup, QEMU checks, a `boot_a`-only install and a full 96 MiB
readback. Repeated runs of image 04 only re-read the GPT and `boot_a`, then
reset. The hardware tests did not resize a partition or write `userdata`.

### Strict fileset on NX769J

The fileset built from `124ec90572024f59ffb5df348e17b620c4f938e7` resolved
38 closure entries with no missing targets or stubs. The resulting 93,667,328
bytes contained 32 fileset entries and one observer mailbox. All 11 QEMU
entry cases and both menu fixtures passed. The installed `boot_a` matched
the candidate. Each repeat used a GPT4 and full `boot_a` readback and reset
without reinstalling the image. The inspection run also read GPT0 and three
sectors from the [dedicated partition](IOS-ROOT-STORAGE.md#nx769j-24a446-root-wait).

| Capture under `out/ios27/fileset01/` | Bytes | ACKs | Last CPU0 observation | Same-path 9008 |
| --- | ---: | ---: | --- | ---: |
| `boot.cdc` | 30164 | 4 | IOMedia wait | 15.466 s after ACK |
| `unfed.cdc` | 30060 | 0 | IOMedia wait | 45.108 s from open |
| `explicit.cdc` | 30216 | 6 | IOMedia wait | 0.587 s from EDL request |
| `inspect.cdc` | 30554 | 19 | IOMedia wait | 0.574 s from EDL request |
| `long.cdc` | 30860 | 20 | root wait panic | 15.472 s after ACK |
| `postpanic.cdc` | 31002 | 25 | root wait panic | 0.583 s from EDL request |
| `until-fault.cdc` | 30886 | 21 | root wait panic | 15.472 s after ACK |
| `handoff-check.cdc` | 30883 | 21 | root wait panic | 15.463 s after ACK |

All eight boots passed corecrypto POST, loaded the AppleImage4 and AMFI
policies, loaded external trust caches 0 and 1 and started APFS. Four long
captures recorded the same failure. The decoder recovered the complete
line despite `NX769J EARLY panic` frames inside the doubled panic text.

```text
panic(cpu 0 caller 0xfffffff00b4cac6c): Failed to mount root device @IOKitBSDInit.cpp:1001
```

The two `--watchdog-until-fault` runs each verified ACK 21 after the
panic and returned to 9008 without an explicit EDL request. In the second
run all five live DarwinBoot lines and the XNU checkpoints matched offline
replay. The fileset entry was `0x8C3D85488` and the arguments were at
`0x8C5958000`. The first standalone capture had entry `0x8C0525488`.

The `postpanic.cdc` run kept feeding for five ACKs after the panic. The phone
acknowledged `NX769J EDL REQUESTED`. COM20 detached and COM10 appeared at
USB `1-2.2`. CPU1 can answer while CPU0 has stopped. A heartbeat measures
the observer's health only. Without a feed, the observer requests EDL even
if XNU is progressing.

The kernel reported missing nonce data, `/chosen/asmb`, the interrupt
controller, CPU debug interface, panic region and manifest information.
AMFI reported a VM and skipped the PMGRAON latch on the AVP path. Policy
loading alone does not qualify these services or hardware PMGR. These captures
ended before a root mount or launchd and contain no display, input, SMP or GPU
checkpoint. Later 24A446 observations are recorded in
[`docs/HOST-VERIFY.md`](HOST-VERIFY.md) and `porting.toml`.

The PMGR shim and `patches/xnu/nx769j-pmgr.patch` have since been removed from
the active target. This section remains a record of the earlier strict-fileset
run.

| Artifact | SHA-256 |
| --- | --- |
| Strict kernel | `0169d68c060d082576b8432d407202bb9877ec9587f6567683d70ca1a709c857` |
| Installed `boot_a` | `ac02c901c1d18a9440bc370f8bb7dcf1a951404a6fd29f929646cbe8979070ee` |
| `long.cdc` | `176da129c523efcf0b943d6f19802c80f34a520dc8a24236678317fb5b488c9c` |
| `postpanic.cdc` | `203d5c1463e324d190666496f30a244ec9bc3a310460ecf9b13168dc2bcf7982` |
| `until-fault.cdc` | `88a687ed28bb99a00470719c1a97d07999427ac604dd3e297cf2917e102e2f09` |
| `handoff-check.cdc` | `3435725295ea46e241261172392bf85c309434bb200eb50681f2bccc5e3bb824` |

### Standalone kernel runs

| Local run under `out/ios27/` | Raw bytes | ACKs | Last observation | Same-path 9008 |
| --- | ---: | ---: | --- | ---: |
| `hw-early-01` | 1223 | 4 | image rebased | 15.283 s after ACK |
| `hw-early-02` | 1421 | 4 | static_if fault | 15.474 s after ACK |
| `hw-early-03` | 12716 | 4 | corecrypto POST panic | 15.464 s after ACK |
| `hw-early-04` | 14678 | 4 | Image4 panic | 15.478 s after ACK |
| `hw-early-04-manual` | 14657 | 3 | Image4 panic | 0.571 s from EDL request |
| `hw-early-04-no-feed` | 14574 | 0 | Image4 panic | 45.094 s from open |
| `hw-early-04-lease` | 14574 | 0 | Image4 panic | 45.087 s from open |
| `hw-early-04-recheck` | 14692 | 4 | Image4 panic | 15.474 s after ACK |

In the second unfed run the observer inserted `NX769J EARLY panic` inside
the IRQ marker. A raw substring assertion failed after the verified return.
Offline replay recovered the complete marker. The final fed run reported
both markers and the panic on the live attachment.

The fault in run 02 had `ESR=0x96000004`, `ELR=0xfffffff007358bec` and
`FAR=0x002000000019a230`. Standalone XNU had chained fixups and an empty
`__thread_starts`. The native defconfig restored threaded starts. Run 03 used
`.unstripped.noctf` and failed POST with `-2074`. Run 04 used the sealed
`.unstripped`, passed all POST tests and reached `kernel_bootstrap_thread`
with interrupts enabled. USB then recorded the following failure.

```text
panic(cpu 0 caller 0xfffffff007c20478): image4 interface not available @kern_trustcache.c:592
```

This diagnostic kernel contains no IPSW drivers. The Image4 interface was
absent when `trust_cache_init` ran. That native-only test did not cover the system root, user space, UFS,
touch, physical keys, iOS display, SMP or GPU.

| Local artifact | SHA-256 |
| --- | --- |
| `hw-early-04/after/boot_a.img` | `0ba4785d30d2d04c02f68ae4dda2d30bccb2e11b8897383ae6fb02df09a94d39` |
| `early04/kernel.macho` | `64cf11ea74b224368cd763e578035cbc35a7624c61faf9d2963388344e5f886d` |
| `early04/dual.fd` | `0defc6086caa7d39f2945bd3a24f7171c0731cb4eb99700acb20219e144ce497` |
| `early04/observer.bin` | `6c69d0196d40dcaab4f110d5fffc9a3acd534645a1e18b9bba3f3ef73a94a6ce` |
| `hw-early-04-recheck/boot.cdc` | `b52c507648b03a6f3214db52ef7fd385bc4fd2aa15533e0d6edeee075a3b8595` |

Preserve the pre-24A446 dual-boot backup at `out/ios27/hw-native-01/before/boot_a.img`
(`50ad50182b5dec09ccdaee5b47f28613db6a3f4084caba292f0488274ea494f7`) and
Tango Android at `out/android-restore-20261211-080401/after/boot_a.img`
(`5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110`).
These files and USB captures stay outside Git.

## D94AP RAM run 11

The supervised run on December 14, 2026 captured 1,470,737 bytes and 181
watchdog ACKs. CDC SHA-256 was
`8ff3fc951644b516159598d24f05ed3209d1960c069b6e03cf8829361f69103d`.
No kernel panic was recorded. The explicit EDL command returned COM10 on
USB 1-2.2 in 0.509 seconds. This run did not exercise the timeout.

The panel title read back before GOP and after copies 1 through 4. Copy 5
was a second logo variant (RGB565 CRC `5d7c2c28`), which ended logging.
Copies 110 and 278 showed the gesture bar. A sampled HID line reported 1280
accepted and zero refused. The counters do not establish a successful swipe.
At 444.16 seconds backboardd exited with SIGABRT. Its unslid QuartzCore PC
`0x1844642ac` maps to the `push_surface` assertion `found != slist->end ()`
in `ogl-context.cpp` at line 1309. SpringBoard exited at 459.41 seconds.
A new backboardd appeared. The last totals included 2292 CPU copies, zero
refusals and zero transfer errors. The surface failure remains unexplained.

## D94AP RAM run 12

The December 14 image at `72b2ab1` passed the eleven entry tests and both
QEMU menus. Only `boot_a` was written. The full readback was
`5bd007556e94bbef93053cc823949e108c4aad2ba7de21ba937f542968276ba0`.
The CDC capture was 10,026,856 bytes with SHA-256
`3141abd5ea96df84387ea58987f33292fbe58085b0b1fd85f6301304fcba1de0`.
179 FEED acknowledgements and a 0.493 s CDC-EDL return to COM10 on USB
1-2.2 were observed. The observer reported no ring gap, but the last
`cdc_busy` counter was 12899. No panic was captured.

All six secondary targets reached step 7. Seven logical CPUs reported
`ready=0x7f timer=0x7f ipi=0x7f` repeatedly. Both HID drivers registered,
with no key edges or touch downs. GOP reported 1052 CPU copies, four blanks
and zero errors. Copy 7 ended the panel log but still showed the logo. Copy
332 showed a gesture bar. Neither preview has a device capture time.

At 187.008 s `Initiating vnode jetsam` reported 1024 desired vnodes,
1942 allocated and none free. XNU reads `kern.maxvnodes` from ADT defaults
before applying the smaller build limit. For 2 GiB, the unclipped sizing
rule is 32768 + 1024. Require 33792 in the packed tree and check the next
capture past the previous failure point. This is not a partition resize.

## D94AP RAM run 13

On December 14, 2026, `8a4d412` passed the 11 QEMU entry cases and both menu
checks. The only write was `boot_a`. The saved 96 MiB image matched run 12.
The full readback matched `1a6eef1fad29835bbab5270c7acc06323942df721626d7002da1d710684d9232`.
The strict kernel SHA-256 was `33713ff976f7078f9f9ea1443e37a1a3e3ce940f9bb6f4953dc5175741b81462`.

All three attachments used COM20 for CDC and returned to COM10, `05c6:9008`,
on USB 1-2.2. For the two reset trials we verified the installed image again
and left the flash unchanged. Times below use the host clock.

| Trial | CDC bytes | ACKs | Return to EDL | Boot result |
| --- | ---: | ---: | --- | --- |
| Normal | 816852 | 177 | 0.524 s after GO | SpringBoard exited, no kernel panic observed |
| Stop FEED | 28095 | 4 | 15.337 s after the last ACK | Logical CPU 1 panicked before FEED stopped |
| Never feed | 112016 | 0 | 45.176 s after open | Reached SpringBoard and backboardd startup |

The stop-FEED trial failed boot validation. XNU hit `cpu_common.c:946` with
`cpu_signal=0x8` (`SIGPast`) while expecting `SIGPdisabled`. The observer
still acknowledged feeds 2 through 4 after panic detection. Logical CPU 1
uses MPIDR `0x200`. The observer runs on physical CPU1 at `0x100`.

### Timed samples

Each row is a complete CRC-checked 558x1240 RGB565 sample from the normal
trial. The device clock records the start of the post-copy callback.

| Copy | Device seconds | Visible content in GOP |
| ---: | ---: | --- |
| 1 | 128.544238 | Bright logo |
| 8 | 224.236134 | Dim logo, even though the console released the panel |
| 67 | 226.250085 | Chinese swipe prompt and gesture bar |
| 392 | 236.278393 | Japanese swipe prompt and gesture bar |
| 1293 | 266.299008 | Spinner |

The first two different images around the prompt are 2.013951 seconds apart.
The onset lies somewhere in that interval. A frame alone gives no duration.
SpringBoard PID 30 exited with SIGABRT at 260.271604 seconds. The last image
leaves the subsequent screen state unknown. No unlock was observed. Before
the handoff, panel readback 6 reported 427 body pixels. Physical visibility
requires a separate check.

Seven logical CPUs repeatedly reported `ready=0x7f timer=0x7f ipi=0x7f`.
OS, SystemOS and RAM OwnerData mounted. The previous vnode jetsam message
was absent. GOP retired 4726 swaps with 4723 CPU copies, three blanks and
zero refusals or errors. Both HID drivers registered. There were 13250 key
polls without an edge and 125000 Goodix polls with two frames, no contacts,
errors or resets. This run provides no physical swipe or Adreno result.

| Local capture | SHA-256 |
| --- | --- |
| `hw-ram13/boot.cdc` | `cf4a5b4b3941dd913ccaa1b28efac1191ba532414979e746ab878a50bf93db7f` |
| `hw-ram13-expiry/boot.cdc` | `06f445e4ace3c951c300c5f1cee493c25d103b4c52796aefa58d5617b35ca3b7` |
| `hw-ram13-unfed/boot.cdc` | `a77274d312b8cdb531d59de97fab5144e7241afe10a2583bf2d723632446d879` |

## D94AP RAM run 14

On December 14, 2026, `6ea179e` kept the XNU startup assertions and removed
peer signal recovery. The strict kernel SHA-256 was
`5b56cf75c8da1f5a19a6c31b66033b199e9394724d8f49b3f60ab9b29c25d86c`.
The 11 entry checks and both QEMU menu checks passed. The only write was
`boot_a`. The backup matched run 13. The 96 MiB readback matched
`8aea6c706cc0399a885260ff32e540edbf2da58b963cb8316b6e933e6c566119`.
Both reset-only runs first verified the installed image again. All three
captures returned COM20 to COM10 on USB 1-2.2 without a recorded panic.

| Trial | CDC bytes | ACKs | Host elapsed to fresh 9008 |
| --- | ---: | ---: | --- |
| Normal | 500366 | 96 | 0.492 s after GO |
| Stop FEED | 63792 | 4 | 15.511 s after the last ACK |
| Never feed | 112048 | 0 | 45.029 s after open |

The normal run recorded 18 full `ready=0x7f timer=0x7f ipi=0x7f` samples,
counting only unprefixed lines. OS, SystemOS and volatile OwnerData mounted.
Both HID drivers registered. No key edge or touch contact appeared in 7125
key and 67500 Goodix polls. No SpringBoard exit was captured. This is not
proof that the issue in run 13 is fixed.

The four verified GOP samples showed the logo at 127.369473 s, black at
222.858664 s, the Chinese swipe prompt at 224.860266 s and a lower gesture
bar at 234.940202 s. The first match of the fixed bar stencil was between
copies 28 and 29, 223.903178 to 223.927054 s. This 23876 us gap bounds a
pixel change, not the onset or duration of the prompt. The bar moved from
rows 1203-1210 to 1220-1227. The fixed stencil missed the second position
and used all 16 reports by copy 530. Do not interpret those edges as unlocks.

At 257.772526 s the GOP counters showed 949 retired swaps, 947 CPU copies,
two blanks and no errors or refusals. The same counters appeared at
328.189487 s. No fifth copy was available at the next sampling deadline.
The last PNG cannot tell whether the display was still showing the bar.
Adreno remained disabled. Physical display and input still require a check.

| Local capture | SHA-256 |
| --- | --- |
| `hw-ram14/boot.cdc` | `5176222226b908e17c090c504170ea7f308b95c1bcba536a47ae4f5e93ea628a` |
| `hw-ram14-expiry/boot.cdc` | `6abbc1ac1d146a7043d1463502906bf6b98c70a512317357fce3cafa5cb05a11` |
| `hw-ram14-unfed/boot.cdc` | `f1260d73c5a8c5b7b27c8edb41f755ed95edd9f1819304812bc14717cc5b87d3` |

## D94AP RAM run 15

On December 14, 2026, `20e9b46` tracked the moving indicator and logged
GOP clears separately. The strict kernel SHA-256 was
`8e7621aa65b24d77f14dae9ca16ddf0da0b8d5731368f84b58470a9ca96de0df`.
Eleven QEMU entry checks and both menu fixtures passed. The `boot_a` backup
matched run 14. The only write was `boot_a`. Its 96 MiB readback matched
`59890fdb3a7c8433f6b1957bede509044c2f91fca2bbf09df56d84cb8795280f`.
The single COM20 capture contained 515677 bytes and 96 watchdog ACKs.
`hw-ram15/boot.cdc` SHA-256 was
`703b88b8b2dd6af0586b7b2cfa93934afc6fab7bac3dafe4490c6220a07a8e10`.
COM10 reappeared as `05c6:9008` on USB 1-2.2 0.330 s after CDC-EDL GO.

| Copy | Device seconds | Observation |
| ---: | ---: | --- |
| 1 | 124.666276 | Bright logo in the first CRC-checked PNG |
| 8 | 264.291650 | Dim logo at handoff, not a prompt |
| 12 to 13 | 264.604130 to 264.639162 | First bright bar match, 35032 us between observations |
| 75 | 266.301407 | Bar and info button, very faint text |
| 393 | 276.332948 | Japanese swipe prompt and bar |
| 1395 | 306.354854 | Portuguese swipe prompt and bar, last PNG |
| After 1968 | 322.727269 and 322.757097 | Two GOP clears, not surface copies |

The first match preceded the first clear by 58.088107 s. This is a gap
between device events, not the duration of a prompt. The last PNG preceded
the clear by 16.372415 s. No further bar edge appeared. The last totals
showed 1970 retired swaps, 1968 CPU copies, two clears, no refusals and no
errors. No later copy, panic or SpringBoard or backboardd exit was captured.
The log does not identify the reason for the clear or the panel power state.

OS, SystemOS and RAM OwnerData mounted. All 21 unprefixed SMP reports had
seven available CPUs and `ready=0x7f`. Nineteen had both activity masks at
`0x7f`. Both HID drivers registered. There were 7125 key polls without an
event and 67500 Goodix polls with two frames and no contacts, faults or
resets. No physical gesture, unlock or Adreno rendering was verified.

## D94AP RAM run 16

On December 14, 2026, `bc49da2` passed the two QEMU menus, 11 entry cases
and 76 host tests. The strict kernel SHA-256 was
`25c3bef6d83360b4591b81813e937510ee6c2532527dd941f6715dab2cb1ec88`.
The backup matched run 15. Only `boot_a` was written. Its 96 MiB readback
matched `7e86ad527edf43fb707f8281400b711c8581071c847df66b013929ab334f1740`.
The COM20 capture `hw-ram16/boot.cdc` contained 629863 bytes and 112 ACKs.
SHA-256 was `ef05a5907dc3efb7fa44e8c6722bc0b602c33c80bdd8489ec77e54b5eb79f725`.
The host observed COM10 `05c6:9008` on USB 1-2.2 0.360 s after GO.

All five V3 images passed the native 1116x2480 CRC checks. Capture work
below includes pixel sampling but excludes queueing and USB delivery.

| Copy | Device seconds | Capture ms | GOP image |
| ---: | ---: | ---: | --- |
| 1 | 127.295934 | 34.685 | Logo |
| 8 | 200.971210 | 35.143 | Dimmer logo |
| 24 | 203.425795 | 104.661 | Bar and info button |
| 364 | 213.438526 | 224.850 | Bar and info button |
| 702 | 266.983071 | 213.257 | Spinner |

Both bar images missed the bright text band. During the first bar run
(copies 18 to 505), the band matched copies 51 to 147, 218 to 321 and
388 to 476. The first band was sampled for 2.356636 s within an outer
window of 2.406475 s. The first bar was sampled for 16.828149 s within
16.968261 s. A later clear closed both probes after copy 3053. The 11
band runs measure pixel contrast, not text identity or user actions.

Goodix reported 77500 polls, 283 frames, 266 contacts, five downs, no
bad frames and no resets. Two bottom-edge strokes rose 701 and 1548 pixels
in 373 and 448 ms. Both ended without missed samples or resets. The last
sampled HID report 3 had 256 accepted and none refused. Two power down/up
pairs reached the callback. No volume-key pair appeared in 8375 polls.

At 229.976491 s backboardd PID 65 exited with status `0x6`, reason `2/0x6`.
Subtracting the reported shared-cache slide `0x14e0000` from frame 3
(`0x1859442ac`) gives the same QuartzCore `push_surface` assertion site as
[run 11](#d94ap-ram-run-11). At 230.308724 s SpringBoard PID 29 exited
with status `0x9`, reason `15/0x0`. The log later recorded backboardd PID
433 and SpringBoard PID 438. The input samples do not establish the cause
of either exit or prove that the screen unlocked.

OS, SystemOS and RAM OwnerData mounted. The capture contained 24 unprefixed
SMP reports, 21 with all three masks at `0x7f`. The final counters showed
3057 retired swaps, 3053 CPU copies, four clears, no refusals and no transfer
errors. No kernel panic appeared. Native Adreno was off.

## D94AP RAM run 17

On December 14, 2026, `ab45ed8` passed 77 host tests, 11 QEMU entry cases
and both menus. The strict kernel SHA-256 was
`efd7a3c8118b49e828c8558b5daa89cea5aa508a017ec561804042efd406f8c3`.
Only `boot_a` was written. Its backup matched run 16 and its full 96 MiB
readback matched `dd573f840b9b3b1e109aed444fb5117f5bc8d56eb3326c6c13ca87672585228d`.
COM20 returned 735815 bytes and 112 ACKs in `hw-ram17/boot.cdc`, SHA-256
`d584d61866dab8b196b492989a8b4b9a50e46d3f17bed405c7473bdf53331dc2`.
After GO, COM10 enumerated as `05c6:9008` on USB 1-2.2 in 0.527 s.

Four V3 frames passed the 1116x2480 CRC checks. Copies 1 and 8 show a bright
and a fading logo. Copies 60 and 376 show the Chinese and Japanese swipe
prompts, respectively. Those samples are 10.030733 s apart. They are **not**
one continuous prompt. The [pixel runs](CDC-SCREENSHOT.md) use device time:

| Pattern | Copies | Observed span (s) | Outer window (s) |
| --- | --- | ---: | ---: |
| Gesture bar | 17-956 | 29.515239 | 31.030567 |
| Text band, including copy 60 | 29-111 | 2.343862 | 2.390026 |
| Text band | 185-278 | 2.335290 | 2.399026 |
| Text band, including copy 376 | 345-426 | 2.398090 | 2.435924 |
| Text band | 491-588 | 2.374042 | 2.429929 |
| Text band | 657-745 | 2.369388 | 2.432067 |
| Text band | 812-902 | 2.361756 | 2.408945 |

The last bar match was at 242.347913 s and the first clear at 243.806044 s.
Capture work took 101011 to 224611 us before USB delivery. Do not count it
as a measured panel frame time. GOP retired 958 swaps with 956 CPU copies,
two clears, zero refusals and zero errors. Adreno was disabled.

All 24 unprefixed SMP samples reported seven available CPUs and ready mask
0x7f. Both activity masks reached 0x7f in 21 samples. All 23 complete OPP
sets reported one request slot per domain. The values are hardware indices,
not indices in the filtered LUT. The state is not a clock measurement.

| Domain | Non-boost rows | Request | Observed state (kHz) | Max sample (C) |
| --- | ---: | ---: | --- | ---: |
| 0 | 18 | 12 | 1689600 | 83.8 |
| 1 | 29 | 28 | 499200, 2841600, 2956800 | 95.0 |
| 2 | 31 | 36 | 480000, 2937600, 3052800 | 91.1 |
| 3 | 32 | 31 | 2764800, 3072000, 3148800 | 96.1 |

Domain 3 reached 90.3 C at sample 6 and 95.0 and 96.1 C at 22 and 23.
The GPU sensor group reached 63.6 C. The roughly 15 s cadence cannot
exclude hotter intervals. No performance requests were written. The log
contains `memorystatus` idle exits and a high-water kill near the end, not
evidence of thermal shutdown. Neither UI service exited in the capture.
OS, SystemOS and RAM OwnerData mounted. Both HID drivers registered. There
were 8375 key polls without an edge and 77500 Goodix polls with three
frames, no contacts, errors or resets. No panic or unlock was observed.

## D94AP RAM runs 18 and 19

On December 14, 2026 both 24A446 candidates reused run 17's strict kernel.
Each passed the two QEMU menu checks and 11 entry cases. Each backup matched
the previous candidate. The full 96 MiB `boot_a` readbacks matched the table.
OS, SystemOS and volatile OwnerData mounted on each boot. UFS remained read-only.

| Run | Input | SHA-256 |
| --- | --- | --- |
| 18 | boot | `51f132347c0cb71dff04da03c4b653c208e5273571e1665f463e6019e519548e` |
| 18 | packed Data | `e9f213776c114ae94ce7989572d71bf88fdc737e868252be44bf5150f90c47c1` |
| 18 | CDC | `a11c59f78c706ff3086a5933920a162f9871981c030b54c563545bcb02ab1621` |
| 19 | boot | `b762fb4fcb4b14dad74cce0e2b89c35c92ba984060e75e829ab4f61295b189c9` |
| 19 | packed Data | `1061744ea4dbf2324a9ec16fa295850a861458e9c0498331c26390fff6fb7ca1` |
| 19 | CDC | `423cf6db83eafe6168def857df1d1716b1c89c32f07963d3c6f3e0a681cd1f91` |

Run 18 used the first-run preferences alone. The host stopped at TSENS
sample 8 (92.3 C) during the logo, after 305303 bytes and 37 ACKs. Capture
returned 1. COM10 returned on USB 1-2.2 in 0.469 s after GO.

Run 19 added `--lite` to `scripts/build-nx769j-storage-desktop.py` on the
build Mac. It adds 16 launchd overrides on the private copy. Check the
`disabled` array in the output report and keep thermalmonitord, watchdogd,
lsd, installd, both UI services and iconservicesagent. Never install this
bring-up profile on a daily system. Eight distinct locationd PIDs logged a
fatal exception in run 18 and none did in run 19. Peak sampled temperature
was 86.9 C. COM20 returned 907181 bytes and 88 ACKs. The capture ended
normally and COM10 returned on USB 1-2.2 in 0.485 s after GO.

SpringBoard (30) and backboardd (61) started without an observed exit.
Five native frames decoded. Copy 65 shows the clock and swipe prompt on
black. Copy 448 shows Settings opening. The operator saw only Settings on
the home screen and Phone in the Dock, with slow interaction. The last
Goodix report counted 2229 contacts and 21 downs. HID reported 2176 accepted
and zero refused. The last GOP report counted 920 copies, one clear, 921
retirements and zero errors. Native sampling took 27632 to 214724 us on the
copy path. This is the CPU renderer. Adreno acceleration remains unverified.

## D94AP RAM runs 20 to 22

On December 14, 2026 all three images used the same packed 1 GiB volatile
OwnerData seed, SHA-256 `ac37c25070fda5c3ae24776a28de61cefe6c93beee10c994b12d0dc02348dbf2`.
A read-only check on the Mac found 100 wallpaper files, 34 distinct files,
10 CAML layers and 65 PNG paths for 13 unique PNGs. There was no prebuilt
LaunchServices cache, IconState plist or PosterBoard store in the seed.
Do not remove a user database to reproduce this test.

| Run | Complete 96 MiB boot_a readback SHA-256 | CDC bytes | ACKs |
| --- | --- | ---: | ---: |
| 20 | `a7016e6ca1266ce03890a4dbc850bf2992fb7a3a7a1cc9b09f1be7b6af61a5cb` | 685127 | 75 |
| 21 | `46765bbe7f8ef7ddd90ddd605676b46e7ef22873cdbb950498e5907c28183c96` | 104025 | 12 |
| 22 | `4bc08f140da00e290b955cb97bb586350990dc5542a26630edf780047adb12c8` | 335570 | 48 |

Run 20 exposed the sealed app union. Weather, Photos and MobileSafari plist
lookups passed. The trace includes application extensions. It does not show
which icons SpringBoard placed. Four previews still showed no wallpaper.
At copy 600 the mean CPU copy took 6194 us and the maximum took 9410 us.
The link failed before GO. No new 9008 appeared in the old 25-second window.

Runs 21 and 22 passed strict prelink, 11 QEMU entry cases and both menu
paths. Each backup matched the previous readback. Only `boot_a` was written.
The GPT and root manifest checks passed. OS, SystemOS and OwnerData mounted.
Both runs reported `apps root_id=0 bundle_id=0` for the union root and
Weather directory and `wallpaper layers=0x3ff expected=0x3ff` for the ten
animation mounts. Require `wallpaper open=caml` and `open=png` separately,
then check actual pixels. A successful path lookup is not an asset open.

Run 21 stopped after 35 seconds without a temperature sample. The seven
CPUs were ready but the timer and IPI masks never both reached `0x7f` in
one interval. No GOP copy completed. GO returned COM10 on USB 1-2.2 after
0.485 seconds. This was an explicit request, not a watchdog expiry.

Run 22 started THERM at `timer=0xd ipi=0x7f`. All 29 samples were complete.
The median interval was 5.182 seconds, maximum 5.309 seconds. EPSS started
at sample 8 and reported all four domains in 22 sets. Peak TSENS was 79.9 C.
Both HID drivers registered. Three CPU copies retired without error. One
CRC-checked frame showed the logo. No touch was recorded. CDC disconnected
2.223 seconds after ACK 48 without GO or a recorded panic. Device timestamps
ended at 179.961194 seconds. This does not establish the cause of reset.

Windows recorded a new COM20 at 18:13:10 local time. A separate, late
read-only capture contained a new handoff, XNU timestamps starting at
34.049799 seconds and no ACK. At 18:13:55 COM20 disappeared and COM10
returned on the original path. The observed attachment lasted about 45
seconds. The late capture alone did not cover a whole boot lease. Neither
capture qualifies as a direct watchdog return from the first boot.

The repeat checked GPT, the manifest and the complete run 22 image again,
then reset without writing. There were 202222 bytes, 26 ACKs, 15 complete
THERM samples (peak 82.6 C) and 14 four-domain OPP sets. Neither a GOP copy
nor a panic appeared before link loss, 1.410 seconds after the last ACK.
The host observed the empty path and a fresh 24A446 CDC 45.718 seconds later.
It left this attachment unopened. COM10 (05c6:9008, USB 1-2.2) returned
45.016 seconds after the second CDC appeared. The test correctly failed
with exit 1. The operator reported no manual reset. The cause is open.

| Capture | SHA-256 |
| --- | --- |
| 20 | `f23a9a25c16576f3c1ce47daa19d41b3783ff5d7b208e1097a3eab25f662d4b9` |
| 21 | `86a6c9f098f2748d8b2bac5adb0bfd524970e65d063e2608fe30dc48306c0005` |
| 22 | `61f68b183fb0e36e31ae2513a2edd2ec081175dc1693181fdcb27e4abfd8eb46` |
| 22 late | `3e8891fd98187da2661657a9772dc1aad872e529f4e1b4c2caac71e15d7c3375` |
| 22 repeat | `246fe1be5428ac7b22e9bcfcdb0c8f8865c82f852930d3e7a93a8770d4287c29` |

## Reset history

Use separate new files for the supervised boot and any fresh CDC that
appears before EDL. The first file retains the complete supervised stream.

```sh
python scripts/probe-usb-console.py --usb-id 1209:316d --location 1-2.2 \
  --build 24A446 --early --watchdog --watchdog-until-fault \
  --edl-on-fault --edl-on-ui-loop --edl-at-end --thermal-stop-c 90 \
  --seconds 317 --out boot.cdc --reboot-out reboot.cdc
```

Without `--reboot-out` the port stays closed after a disconnect. With it,
the host waits for an empty path followed by a fresh 24A446 CDC and reads
up to 12 seconds once. It sends no FEED or GO to that attachment. It still
reports failure for the first boot. Check for a new DarwinBoot handoff and
compare the [PMK8550 FIFO](PMIC-ARBITER.md#d94ap-reset-history) with the
previous capture. XNU prints `NX769J reboot` at the BSD reboot request and
`NX769J halt` at a normal platform shutdown request. A missing line cannot
rule out a request that never reached the host.

The D94AP command line uses `validation_disables=0x10040`. The two bits in
XNU 12377 `osfmk/kern/debug.h` select preemption and IRQ timing. This is
the timing subset of the sheng DEVELOPMENT profile. The board keeps the
madvise debug path, machine assertions, thermal limits and watchdogs.

## D94AP RAM run 23

On December 14, 2026 the 96 MiB readback matched the boot candidate
`d7872efe399adce9271976fc9e817e813812f6493c380778a14aac177ba03887`.
The backup matched run 22. The supervised capture contained 26 ACKs,
15 THERM samples (peak 78.7 C) and 14 complete four-domain EPSS sets.
Both HID drivers registered. No GOP copy completed. The final X4 sample
reported 26% busy and request 36. The link failed 0.123 s after the last
ACK. A fresh handoff followed. The host sent no FEED to that attachment.
COM10 returned on USB 1-2.2 after 45.169 s, not directly from the first boot.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| boot.cdc | 222568 | `648c3b7f3ee3044607c5eb38e3a5b2edd8d6b346eab3125070eca574a2614060` |
| reboot.cdc | 68309 | `ebaae1444383888e17dcfe728541435785eba0cafc4faa6dd471ce0e8f1e2a8f` |

Run `python scripts/nx769j_pon.py boot.cdc reboot.cdc` for the delta.
The two banks advanced from byte 6 to 102. All 34 surviving entries
matched. The 24 new entries included SID0 PMIC_RB, SID1 UVLO and PMIC_RB
(`10:0440`), then SMPL, RTC_ALARM and USB_CHARGER. This records an
undervoltage event, not battery state of charge or its cause. The comparison
assumes consecutive captures with less than one ring of new entries.

## D94AP RAM run 24

The December 14, 2026 boot used `3ca304f` with the seven-core EPSS policy.
The backup matched run 23. The complete 96 MiB `boot_a` readback matched
`6ec70a64a3f00fbb223ce80206c6849eff3c72cb3f16e18006234f7f1c4a2c30`.
The supervised COM20 stream contained 308233 bytes and 40 watchdog ACKs.
Its SHA-256 was `7d1e41e571eb42a0f9efd955e326d911f927e086f5e3f2113157b9f729a505b2`.
CDC-EDL GO returned COM10 on USB 1-2.2 in 0.485 s. No panic was seen.
This run ended by command. It did not exercise feed expiry.

The final sample had seven online CPUs and full timer and IPI masks. Domain
0 stayed at request 12. Domains 1, 2 and 3 reported 300, 111 and 413 votes
and zero failures. The host peak was 54.4 C during this shorter capture.
The different workload and observation time leave the earlier UVLO open.

Both signed root volumes verified. RAM OwnerData mounted. Goodix found
`ldob14` at `0x41600` in 356 reads and identified 9916R. Both HID services
registered. SMEM returned a 32-byte GLINK descriptor and 16384-byte TX FIFO,
with no RX FIFO or SMP2P pair. Command DB returned 8 LCX, 5 LMX and 4 XO
levels. There was no charger reading.

The first GOP preview showed the logo. The last totals were four swaps,
four copies, four retires and zero errors. Five application lookups and all
ten wallpaper layer checks passed. The 174 s host budget included time
reserved for EDL. It ended before any desktop preview or interaction test.

## D94AP RAM desktop checks

With `owner-staged-apps=1` and no GPU add-on, the power-on packer keeps a
valid `chosen/mac-address-wifi0` or appends a stable local unicast identity
to the RAM image. This avoids depending on an unavailable Wi-Fi interface
for an identity lookup. It does not enable Wi-Fi.

Check `NX769J Cryptex` for stage 5 and both `NX769J WebKit` paths for
status 0. `NX769J LS` reports the number of real container roots, cache
folders, matching files and exclusive renames in RAM. `ready=1` means the
runtime views and application checks passed. Zero hits are possible on a
new seed. None of these counters proves LaunchServices registered an app.
Check a post-unlock preview and open a staged app separately.

## D94AP RAM run 25

On December 14, 2026, `47b9032` produced the 24A446 fileset
`23ea9fa07bcfd642a74e964970bf02d61e381c4b18451d48957649818458449e`.
The QEMU menu test recovered the original Android entry and all 775 bytes
of XNU arguments. The handset backup matched run 24. All 96 MiB of `boot_a`
read back as `c8ec10b4a39963fcca04cb3c10b165a18ad289cb84155e8c71869f4c13eec0a7`.
No other partition was programmed. The COM20 capture had 531184 bytes,
SHA-256 `f2a6ccee9c68d4ced6520a17987c30afb025e18b51db84d6c61b961263a9796f`,
84 watchdog ACKs and no detected panic. The host sent GO at the capture
limit. COM10 returned on USB 1-2.2 after 0.511 s. This did not test expiry.

The seven cores reported full timer and IPI masks. The 51 thermal samples
peaked at 62.1 C. Both root policies verified and RAM Data mounted. The
ADSP modem reader reached step 6 with family 2 in 18 reads and 46 callbacks.
This identifies HyperOS4 metadata, not every firmware piece. SMEM still
had no RX FIFO or SMP2P pair. The Goodix 9916R and both HID providers
started. No contact was recorded.

ARC matched 10 CX, 10 MX and 15 GFX levels. The inherited clock probe
stopped at stage 2 (`valid=0x1f`), with GCC `80000003 80000003 80000001`,
CX `0022f801` and HW control `2800010a`. The zeros for AHB, SMMU and GMU
were unread fields. The 20F66 power run on this handset recorded the same
GCC values and cold CX, followed by CX `f822f800`, AHB 0, SMMU vote 1
and GR0 IDs `4c017e18 40000016 5511` (see [GPU results](GPU-NATIVE-METAL.md)).

The Cryptex WebKit lookup changed from ENOENT to success. Both public
paths resolved and LS reported one container root, zero caches and no
errors. The log named 34 distinct application paths including extensions.
It did not prove icon placement. The two previews at 135855603 and
287363331 device microseconds showed a bright then dim logo. The last
sample reported 17 swaps, 15 copies, 16 retires, one blank and no errors.
No wallpaper open or desktop preview was captured before the host deadline.

## D94AP RAM run 26

On December 14, 2026, `da4a566` built the 24A446 fileset
`b48db3342607ec1847575a717c2a294573a7b9186f673a59c9397456b73aca8a`.
QEMU checked the Android action and all 775 bytes of kernel arguments.
The backup matched run 25. The full 96 MiB `boot_a` readback matched
`9570e3fa1f782538532f61dda98b5a6b938221fdc402a03d18049aaba207d2c7`.
Only `boot_a` was programmed.

Both root policies verified. Data mounted in RAM. Cryptex reached stage 5,
both WebKit lookups succeeded and the LS scan found no cache. The ADSP
reader identified family 2. The 55 load segments cover 24231064 file
bytes and 43396913 zero-fill bytes. This was a plan only. SMEM still
lacked RX and the SMP2P pair. Goodix identified 9916R. Both HID interfaces
registered. No physical contact was recorded.

Seven CPUs reported full timer and IPI masks. The final d1/d2/d3 counts
were 669/229/912 confirmed votes with no failures. The A750 ARC tables
matched. From cold CX, three writes and 3 us of polling reached `f822f800`,
AHB 0 and SMMU vote 1. GR0 returned `4c017e18 40000016 5511` and GFSR 0.
No GPU queue ran. The sole complete GOP capture at 136494799 device us
showed the logo. The last totals were four swaps, copies and retires each,
zero blanks and zero errors. There was no desktop evidence.

The first session failed. The last of 81 ACKs preceded link loss by 1.604 s.
No GO or panic was captured. A second, unfed CDC appeared before COM10
returned on USB 1-2.2. The [two captures and PMIC FIFO delta](official-reset-evidence.md)
record another SID1 UVLO. Do not count this as a direct return or infer
state of charge from the USB_CHARGER trigger.

## D94AP RAM run 27

On December 14, 2026, `7024d3b` built the 24A446 fileset
`b445cc1ac85061bb701d62231a00e3da537246baa402f2084b75699df154c984`.
QEMU checked the Android action and 788 argument bytes. The `boot_a`
backup matched run 26. Only this partition was written. Its complete
96 MiB readback matched
`43036fa8a2e123264399c250314ef39a4ebc3b810f7a6cad3067e5f326435d27`.

Both root policies verified and Data mounted in RAM. The ADSP reader
recognized the family 2 layout. Seven XNU CPUs reported timer and IPI masks
`0x7f`. The last d1/d2/d3 totals were 679/351/796 confirmed requests with
zero failures. TSENS peaked at 50.5 C. The read-only GPU survey found CX
off. Goodix reported 1452 frames, 1440 contact samples, three downs and
zero checksum failures or resets. HID accepted at least 1408 reports and
refused none. These counts alone cannot confirm UI response.

SpringBoard and backboardd ran. The last GOP counters were five swaps,
copies and retires, with no reported errors. The only complete screenshot
at 143093324 device us showed the logo. Desktop presentation remains open.

The raw CDC capture had 493507 bytes and 88 watchdog ACKs. SHA-256 was
`bbec27dc00fe9d908dc58640d5aaa990581be4401009f3b0e1fa1fb3e1f03c62`.
No panic was captured. SID7 fell from 3537 to 3089 mV without a comparator
trip. Capture was interrupted manually. The trial exited with capture code
4294967295 and no 9008. A separate request on COM20 received `NX769J EDL
REQUESTED`, followed by a fresh `05c6:9008` on COM10 at USB 1-2.2. This
verified a manual early return only. Preserve both `hw.log` and
`early-return.log` under `out/ios27/ram27/`.

## D94AP RAM run 28

On December 14, 2026, `3d45503` plus the display sources committed in
`4d77f02` produced fileset
`cc59446217caa944f9c53a1367e9a1bace8d6dd680df28d515bce19c0b509e29`.
The host summary changed after the capture. QEMU checked the Android
entry, all 806 argument bytes and 11 image cases. The verified run 27
backup preceded the only write to `boot_a`. The complete 96 MiB readback
matched `6310e31e910e0b7933aa60cedc38f0e6539394e438696569d78ccecbd53bfb73`.

Both OS policies verified. XNU started 1 GiB RAM Data and seven CPUs with
both masks at `0x7f`. At the last report d1/d2/d3 had 169/28/251 votes
and zero failures. Peak TSENS was 49.4 C. SID1 reported `no-adc` and SID7
ranged from 3388 to 3537 mV. The boot snapshot returned `rc=-2 reads=76`.
The ADSP survey saw items 478 and 479 only. The private GMU image staged
77808 external bytes and 540 TCM bytes with 17 rings. CX was off and
nothing was mapped. No GPU execution was tested.

The side key and digitizer HID drivers reported registered and active.
Goodix had three frames and no contacts at 20000 polls. At device time
127.028 s the display reported four client entries and no prepare, swap,
copy or retirement. The first entry and successful open were at 112348826
and 112348881 device us. No screenshot or UI result was available within
this capture. This window ends before run 27's first logo frame.

`hw-ram28/boot.cdc` contained 217468 bytes with SHA-256
`8ac55252e90ad81f15887e362b78f1d486653609898e8c6225fe22e9f55c5165`.
There were 32 watchdog ACKs and no captured panic. The host ended capture
on budget and explicitly requested EDL on COM20. USB 1-2.2 enumerated
COM10 `05c6:9008` 0.502 s after GO. This verifies a commanded return only.
See [9008 power limits](official-edl-power.md) before another long trial.

## D94AP RAM run 29

On December 14, 2026, the RAM29 kernel sources in `bdc672c` produced
`0e7ce23209175772d7699ee956bc33ab9c6b778550eda14c159c3cad1d6a15ec`.
The native fileset had zero missing or stubbed bindings. QEMU checked the
Android action, the full 806 bytes of arguments and eleven image cases.
A short read-only boot of run 28 found SID7 readings of 3487, 3537 and
3537 mV. The normal trial backed up run 28, wrote `boot_a` alone and
verified its complete 96 MiB readback against
`0b052295a72ef1d10533ab39e658d739a0384b22d7d481611dd618d7f8a2fa09`.

OS and SystemOS verified. XNU started 1 GiB RAM Data. Seven CPUs reported
both masks `0x7f` and 104/21/217 successful EPSS requests. Peak TSENS
was 52.1 C. All 14 logged SID7 samples were 3487 or 3537 mV. The global
SMEM partition at offset `0x1000` contained 15 uncached headers and zero
cached headers. The observer returned `item81-missing` after 81 reads.
The ADSP descriptor and TX FIFO were present. No RX FIFO was observed.

The private GMU stage had 17 rings. Its software walk returned
`GPU GMU tables=0 pages=139 pt=6 ias=39 oas=36 mapped=0`.
CX was deferred and skipped after 12 reports. No live SMMU survey ran.
The last display sample had no clients or swaps. At 15000 polls Goodix
had three frames and no contacts. This short capture covered neither
UI presentation nor gestures.

The host received 155734 bytes with SHA-256
`2f98f9d1dfc00d3ad6b297fbfa68e3a43485d134b0c79c55cd34fc8da4198719`,
24 watchdog ACKs and no captured panic. At the capture budget it sent GO
on COM20. COM10 `05c6:9008` returned on USB 1-2.2 after 0.451 s. This
was a commanded return. See `out/ios27/ram29/hw.log` and `hw-ram29/`.

## D94AP RAM run 30

On December 14, 2026, the sources in `16fe773` produced fileset
`e525efccf257f029d241408827b5be11f2f6fb087cf25cdf47a70b8a10390fc1`.
Strict prelink had zero missing or stubbed bindings. QEMU checked 822
argument bytes, the Android entry and 11 image cases. A full run 29 backup
preceded the only write to `boot_a`. The 96 MiB readback matched
`7e1a8f789d471c06c2f308f0228773dc91422f00e95c5b11d8ad2bc7dc5fe5d2`.

OS and SystemOS verified. Seven XNU CPUs reached timer and IPI masks
`0x7f`. The last EPSS vote counts were 93/26/183 without failures. Peak
TSENS was 49.0 C. SID7 reported 3487 or 3537 mV. SMEM item 81 was absent.
[QBG](official-qbg-current.md) on APID 521 reported `489f,46a7` for all
eight OCV samples (3618 and 3520 mV at power-on). In order, IBAT words were
`c07b c07c c07b c07d c07d c079 c07a c07c`. The paired read worked. Cell
capacity, current calibration and net charging remain unresolved.

The private GMU audit passed with 139 pages, six tables and 17 rings.
CX stayed deferred through 12 reports. No live stream inventory ran.
Goodix reported two frames and no contacts or errors after 12500 polls.
The keys had 1500 polls without faults or events. HID interfaces were
active, with registration still zero in the captured report. SpringBoard
and backboardd started. GOP reported no opens or swaps by 96.967 device
seconds. No desktop or screenshot was observed in this short run.

`hw-ram30/boot.cdc` contained 152759 bytes with SHA-256
`2d9568ab4f74ecae9b14f99d2be1f826fa4f5dd9201bf86a0d2c4b3e6d61c904`.
The host received 22 watchdog ACKs and no panic. It explicitly requested
EDL on COM20. COM10 `05c6:9008` returned on USB 1-2.2 after 0.449 s.
See `out/ios27/ram30/hw.log` and `hw-ram30/verified.json`.

## D94AP RAM run 31

On December 14, 2026, `061b51e` produced the strict fileset
`8266ec36b497960b4023f50daf2167e67f171dacb9c24af7ee3507cb7f5e16e3`.
There were no missing or stubbed bindings. QEMU checked 839 argument
bytes, the Android entry and 11 image cases. A short boot of the installed
run 30 image gave SID7 readings of 3487, 3537 and 3537 mV. After a full
backup, the host wrote only `boot_a`. Its 96 MiB readback matched
`920ecf6f797e9f3e7d07c60eb79a35627744ac1b793457dfbaca0fc678a95f24`.

The [SCPQ reader](official-qbg-current.md) resolved APIDs 505, 506, 507,
510, 511 and 487. All eight pairs showed USB valid, DC invalid, the USB
path and selector 1. Through sample 6 at 49.054597 device seconds, status
was `1983` (FULLON, check 1). Samples 7 and 8 at 54.179255 and 59.308066
seconds showed `0087` (DISABLED, check 0). The short interval bounds the
transition. It does not identify its cause. QBG reported power-on values
of 3620 and 3517 mV with raw current words `c07f c079 c07b c07a c07b c07a
c07c c07a`. The codes overlap across charger states. Do not infer current
direction or capacity from them.

OS and SystemOS verified with RAM Data active. Seven XNU CPUs reached
both masks `0x7f`. EPSS reported 108/28/195 requests and no failures.
The peak was 49.8 C. SID7 reported 3487 or 3537 mV across 15 readings.
The GMU worker checked the [TCM transfer plan](official-gmu-tcm.md) in
memory with `words=119,10,6 dst=1b400,1d3e6,1d3f7 written=0`, 17 queues,
139 private pages and six tables. CX was skipped after 12 reports.
No live GPU mapping or command execution occurred.

The keys had 1750 polls with zero faults or events. Goodix reported three
frames and zero contacts at 15000 polls. SpringBoard and backboardd started.
By 93.928 device seconds GOP had no opens or swaps. No preview frame was
captured. See the [desktop evidence](ios27-desktop-analysis.md).

The 162903-byte `hw-ram31/boot.cdc` had SHA-256
`5566370f4134f18269c8caa12793b23e310236b6c3f3959d7dda5b54dd0692eb`.
The host saw 26 ACKs and no panic. GO on COM20 preceded a fresh COM10
`05c6:9008` on USB 1-2.2 by 0.496 s. This measured a commanded return.
See `out/ios27/ram31/hw.log` and `hw-ram31/verified.json`.

## D94AP RAM run 32

On December 15, 2026 (Shanghai), `44e6d27` produced strict MH_FILESET
`07250cf33e4a3ccc6d10d0e79bdcdf2faa019d5a0e3e0e2955a279dca5d66dad`.
No bindings were missing or stubbed. QEMU checked both menu paths, 839
argument bytes and 11 image cases. The installed run 31 gave three final
3537 mV readings. The host backed up `boot_a` and wrote only that partition.
The complete 96 MiB readback matched
`96d0c759dee76956c699cf82e5dda89da3f28ca756a9dedbf6156abe1b730e0a`.

Both read-only volumes verified and 1 GiB RAM Data started. The reader
identified family 2 in 18 FAT sector reads and 46 callbacks. The plan had
55 loads, 24231064 file bytes, 43396913 BSS bytes and 56464 config bytes.
SMEM showed only the descriptor and TX FIFO. Seven CPUs reached `0x7f`
for both timer and IPI. EPSS had 93/15/174 votes without a reported failure.
TSENS peaked at 45.1 C. SID7 reported 3487 or 3537 mV in 13 samples.
[USB remained valid](official-charger-watchdog.md) across eight DISABLED
samples. The [secondary current slot](official-qbg-validity.md) was absent.

All 17 queues, the three TCM ranges, 139 backing pages and six page tables
passed the in-memory checks. The 64-byte cache clean succeeded. The worker
held the private allocation from 35.415 to 89.492 device seconds, released
it with `mapped=0` and skipped CX after 12 reports. No TCM write or GPU
submission occurred. The first deferral reported SMP. Later reports show
both masks ready but the supply never reached the existing threshold.

The side keys reported zero faults or events in 1500 polls. Goodix saw two
frames and no contacts or errors in 12500 polls. SpringBoard (30) and
backboardd (61) started. GOP had zero opens or swaps at 96.766 seconds.
No panel frame was captured. The 155688-byte `hw-ram32/boot.cdc` has hash
`2521bddb8a70704cc00084689334a41e4e65caa34df145e0f57a6112b5f81e3b`.
The host counted 22 ACKs and no panic. COM20 GO preceded a fresh COM10
`05c6:9008` on USB 1-2.2 by 0.506 s. This was a commanded return. See
`out/ios27/ram32/hw.log` and `hw-ram32/verified.json`.

## D94AP RAM run 33

On December 15, 2026 (Shanghai), `aa1a296` produced strict MH_FILESET
`bb8f5d407db59d09615c5cfd584da9f42052edaafd22d16300ffb5ac8b008bef`
with no missing or stubbed bindings. QEMU checked both menu entries, 857
argument bytes and 11 image cases. The installed run 32 gave eight valid
3537 mV readings. The host saved the complete run 32 image, wrote only
`boot_a` and compared all 96 MiB. The readback SHA-256 was
`7dabf24b1197eab33f5eafecdcc53d30c1db1a50f3acccf9a1c1c776cf349d69`.

OS and SystemOS verified. 1 GiB RAM Data started. The [ADSP split audit](official-adsp-plan.md)
passed on family 2. All 12 SMEM snapshots had only descriptor and TX.
Seven CPUs reached timer and IPI masks `0x7f`. EPSS ended at 64/17/147 votes
with zero failures. TSENS peaked at 49.4 C. All eight [charger samples](official-charger-status.md)
showed DISABLED with `cmd_en=1`. All 46 [GPU waits](gpu-cx-eligibility.md)
reported `supply=0`. The worker cleaned and released the 139 private pages
and six table pages without mapping them or writing TCM.

Side keys had zero events or faults in 1500 polls. Goodix recorded three
frames with no contacts or errors in 12500 polls. SpringBoard (30) and
backboardd (61) started. GOP still had zero opens and swaps at 96.869 s.
The trial has no panel image. The 167350-byte `hw-ram33/boot.cdc` has SHA-256
`332b8715b4a8ec0923bc27e15713e096c1794838faf32e46b478753cd5704c28`.
The capture had 22 ACKs and no panic. COM20 GO preceded fresh COM10
`05c6:9008` on USB 1-2.2 by 0.476 s. This was a commanded return. See
`out/ios27/ram33/hw.log` and `hw-ram33/verified.json`.

## D94AP RAM run 34

On December 15, 2026 (Shanghai), `013d31a` produced strict MH_FILESET
`01c07f7fd73ad9a166f45c2c840e7d7d34dd270d247e31e25202d0d4b4ba34f6`.
There were no missing or stubbed bindings. QEMU passed 11 image cases,
both menu entries and 877 argument bytes. Run 33 ended its supply check
with three 3537 mV samples. The host saved all 96 MiB of run 33, wrote
only `boot_a` and verified the full readback SHA-256
`c68f548732734a5aac1e2fe264e019c2092bcb9f23cfb6693befc485bd5fbfcd`.

Both OS volumes verified. RAM Data started. All 56 [ADSP loads](official-adsp-loading.md)
passed private staging. The [AP endpoint](official-glink-adapter.md)
had a descriptor and TX region but no RX in 12 reports. The proxy levels
resolved. The AP QMP channel was closed. All 14 SID7 rows showed 3537 mV.
[Charging](official-charger-inhibit.md) switched from FULLON to DISABLED
between device times 56.264 and 61.392 seconds. Seven CPUs reached both
`0x7f` masks. EPSS ended at 91/16/194 votes without failures. TSENS peaked
at 49.0 C. The [GMU binding](official-gmu-runtime.md) passed, then CX
skipped after 12 reports. All 51 blocked rows reported `supply=0`.

The keys had zero faults or events in 1625 polls. Goodix saw three frames
with zero contacts or errors in 15000 polls. SpringBoard (30) and
backboardd (61) started. GOP had zero opens or swaps at 91.012 seconds.
The capture has no panel image. `hw-ram34/boot.cdc` contains 174263 bytes
with SHA-256 `472b40a3d1ed6f15149ac601779adfba1e9f33a0ae899e3916671d2679e1d2af`.
The host counted 24 ACKs and no panic. COM20 GO preceded fresh COM10
`05c6:9008` on USB 1-2.2 by 0.394 s. See `out/ios27/ram34/hw.log` and
`hw-ram34/verified.json`.

## D94AP RAM run 35

On December 15, 2026 (Shanghai), `3d140c6` produced MH_FILESET
`e7383f5ba252fceabf4d116e9659096f42c6e821414a515bbe1c335149f1e722`
with no missing or stubbed bindings. The host passed 97 tests, 265 branch
checks, 11 QEMU image cases, both menu entries and 895 argument bytes.
RAM34 supply preflight ended at 3537, 3537 and 3587 mV. The host saved
all 96 MiB of RAM34 and wrote only `boot_a`. The full readback matched
`0dfbacda53245840828a8515728c049a9a4dd881d241cba02a0b1e7548ef7bbf`.

OS and SystemOS verified and 1 GiB RAM Data started. Both ADSP images
passed staging. The [AOP channel](official-aop-link.md) acknowledged one
doorbell. The [SMP2P scan](official-smp2p.md) found room for the AP item.
The driver left the partition unmodified. All 12 reports showed a GLINK
descriptor and TX, no RX and no ready bit. The [charger](official-charger-transition.md)
reported input current limiting in eight DISABLED samples. SID7 returned
3487 mV once and 3537 mV 12 times. All 51 CX checks lacked supply clearance.
The GMU image passed initial staging. The deferred context path did not run.

Seven CPUs reached both cumulative `0x7f` masks. EPSS ended at 77/15/186
votes with no failures. TSENS peaked at 51.3 C. The keys had no events or
faults in 1500 polls. Goodix had three frames in 12500 polls, no contacts
and no errors. SpringBoard (30) and backboardd (61) started. At 96.842 s
GOP had zero opens and swaps. This trial has no panel image.

The 171353-byte `hw-ram35/boot.cdc` has SHA-256
`0694a62b52ecf647affb0cd8693df20ad3a673d00120a65920dcabea4afb017a`.
The capture contained 22 watchdog ACKs and no panic. COM20 GO preceded
fresh COM10 `05c6:9008` on USB 1-2.2 by 0.486 s. This was a commanded
return. See `out/ios27/ram35/hw.log` and `hw-ram35/verified.json`.

## D94AP RAM run 36

On December 15, 2026 (Shanghai), `b56dcf5` produced MH_FILESET
`c01abd355c6acfaa31fbbbb6ad55c8a7a26874f6ca859be4f3d4504731de473c`
with no missing or stubbed bindings. The host passed 99 tests, 265 branch
checks, 11 QEMU image cases, both menu entries and 910 argument bytes.
RAM35 preflight ended at 3537 mV for all three samples. The host saved
all 96 MiB of RAM35 and wrote only `boot_a`. The full readback matched
`4d749677384e493048d80f077c325a5f0de8a53de566ca2d42a657d6a0b5f314`.

OS and SystemOS verified. RAM Data started. Both private metadata buffers
passed preparation. The AOP acknowledged the channel in two polls. The
[AP owner](official-smp2p.md#d94ap-pre-start-publication) acquired and
released [mutex 3](official-smem-mutex.md) and rang the SMP2P doorbell.
Samples 3 to 12 showed mask `0xe`. Item 443, RX and ready remained absent.
All eight DISABLED samples showed [both limits](official-input-current.md)
at 500 mA. SID7 returned six readings each at 3537 and 3587 mV. All 46
CX checks lacked supply clearance. No GPU mapping or command ran.

Seven XNU CPUs reached both `0x7f` masks. EPSS ended at 83/13/168 votes
without failures. Peak TSENS was 43.6 C. Goodix had two frames in 12500
polls, no contacts and no errors. The keys had no faults or events in
1500 polls. SpringBoard (30) and backboardd (61) started. GOP still had
zero opens or swaps at 96.863 s. There was no panel capture.

The 170772-byte `hw-ram36/boot.cdc` has SHA-256
`8d9bfb73a4a7f7cfe66132a6d2915804cd9fb3cae47ebb59072128f4b512b44f`.
CDC received 22 watchdog ACKs without a panic. COM20 GO preceded fresh
COM10 `05c6:9008` on USB 1-2.2 by 0.487 s. See `out/ios27/ram36/hw.log`
and `hw-ram36/verified.json`.

## D94AP RAM run 37

On December 15, 2026 (Shanghai), `7989dc8` built the D94AP fileset
`b82c648c3f9a2588819108bda679d8efbf67b7aa83fac9fb62220b9d86b5d465`.
The binding report had no missing or stubbed entries. All 100 host tests,
265 branch checks, 11 QEMU image cases, both menu paths and 930 argument
bytes passed. RAM36 preflight ended at 3537, 3587 and 3587 mV. The host
saved all 96 MiB of RAM36, updated only `boot_a` and verified the readback
`98ea23111fb79b36773893572451459759b85ad090a140241e566fddd626ab73`.

OS and SystemOS verified. RAM Data mounted. The 56 private loads passed.
The paired grant confirmed XNU base `0x8c0004000`, size `0x80000000` and
both metadata PAs above 4 GiB. The AP confirmed AOP in two polls, published
item 429 and retained mask `0xe` through sample 12. The slave stayed absent.

All three [DRV2 reads](official-adsp-rails.md) completed. The raw AP responses
for LCX, LMX and XO were zero. The last command had address `0x300d0`,
status `0x10101` and response zero. The AP released its reservation. The
SCM availability and PAS 36 and 1 support queries each returned `(0,1)`.
The 64-byte on and off messages each reached zero length in four polls.
Voltage clearance deferred all increases. No firmware was submitted.
These observations leave the eight interconnect requests unknown.

All eight SCPQ samples had `batif_rt=0 missing=0`, USB selected, both limits
at 500 mA and phase DISABLED. SID7 ranged from 3537 to 3587 mV and blocked
51 CX checks. TSENS peaked at 50.5 C. Seven CPUs reached both masks `0x7f`.
EPSS reached 100/28/162 votes without a failure. Goodix saw three frames in
12500 polls without errors or contacts. The key worker saw no faults or events
in 1500 polls. SpringBoard PID 30 appeared. GOP had no opens or swaps at
96.843 seconds. The capture contains no panel frame.

`hw-ram37/boot.cdc` contains 173454 bytes with SHA-256
`13e98932a1d831eee76cfe435b9d19fbd452cbfc05577c1824f94635a3e9a58d`.
The host saw 22 watchdog ACKs and no panic. COM10 returned on USB `1-2.2`
0.464 seconds after CDC-EDL GO. This measured a commanded return.

## D94AP RAM run 38

On December 15, 2026 (Shanghai), `d892bfc` produced the fileset
`7c2e09fcd41c41854476beb182c32ebf8d1ecb86a21e42fbd83f1bb92d00102c`.
The host passed 103 tests, 265 branch checks, 11 QEMU image cases,
both menu paths and 946 bytes of boot arguments. The last three RAM37
preflight samples read 3587 mV. The host backed up all 96 MiB of `boot_a`,
wrote only that partition and verified the full readback against
`a9dd9de6526cd499688428051020fcf612f01e92f9c596066c59edbb6277805e`.

Both root volumes verified and RAM Data mounted. All 56 private loads and
both metadata buffers passed staging. LCX, LMX and XO each returned zero.
All eight [BCM records](official-adsp-bandwidth.md) matched. The AP saw 16
completions across two passes, all raw responses zero, and released DRV2.
These values alone cannot establish bandwidth. The SCM and both PAS support
queries returned `(0,1)`. AOP consumed each 64-byte message in five polls.
The supply gate deferred rail increases. No PAS image was submitted.
Sample 12 still had mask `0xe`, no slave, no RX and no Ready.

Goodix used TCS0 for L14B with three `0x10101` completions in 180 us.
Both HID interfaces registered. Goodix saw three frames in 27500 polls
without contacts or errors. The keys saw no events or errors in 3250 polls.
Seven CPUs reached timer and IPI masks `0x7f`. TSENS peaked at 51.3 C.
Supply blocked all 51 GPU CX checks. No GMU work ran.

SpringBoard (30) and backboardd (61) started. GOP opened at 115.081097 s,
accepted the first surface at 149.330549 s, copied it at 149.352972 s and
retired it at 149.384120 s. Three swaps completed without rejection or error.
`hw-ram38/panel/gop-1-copy-1.png` shows the Apple logo at 1116 by 2480.
The capture ends before a confirmed desktop or physical input test.

All eight SCPQ samples selected USB, reported DISABLED with `missing=0`
and showed both input limits at 500 mA. SID7 read 3338 mV at 153.999291 s
and 159.017530 s. At 155.516 s the performance domains still requested
1401600, 1478400 and 1497600 kHz. At 164.031795 and 169.060767 s SID7
read 3288 mV. All three requests reached the lowest rows by 165.664 s.

`hw-ram38/boot.cdc` contains 365059 bytes with SHA-256
`7f0d874806c9e11a42ba3e6d350a66ef942722af0a7d1dddaf27ca858f3f3247`.
The host received 45 watchdog ACKs and saw no panic. Sustained low voltage
ended capture with exit 1. COM10 returned on USB `1-2.2` 0.467 seconds
after CDC-EDL GO. This run measured a commanded return only.

## D94AP RAM run 39

On December 15, 2026 (Shanghai), `d20b462` produced the 24A446 fileset
`0da561244acf871d49c81ce5ccf72db1c9859119b7a4cb295abc52586d579e09`.
Strict prelink, 104 host tests, 265 branch targets, 11 QEMU image cases,
both menu paths and 946 argument bytes passed. The last five RAM38 readings
were 3537 mV. The host backed up all 96 MiB, wrote only `boot_a` and verified
`207f7ebf8aa08e5bf5a17b6ed09de034d16de08af1959246a5fec643f8d8f773`.

OS and SystemOS verified. RAM Data mounted. All 56 private loads passed.
All eight BCM descriptions and sixteen reads passed. The four PAS operation
queries returned `checked=66 available=66 failed=0` in hex. AOP consumed
both messages in four polls. Supply blocked the rail increase. PAS received
no firmware. The twelfth link sample still had mask `0xe` and no Ready.
The GPU released its private GMU pages after 51 blocked CX checks.

All 29 [USBIN](official-scpq-faults.md) samples had `rt=17` (hex `11`),
no input fault, 500 mA limits, `missing=0` and phase DISABLED. The separate
BCL current byte remained zero throughout. Seven CPUs reached both `0x7f`
masks. The TSENS reports peaked at 50.5 C. The [BCL](official-bcl.md)
windows covered 2764 ticks with no invalid pair and 185 minimum-band ticks.
The lowest window reading was 3388 mV. The intermediate ceilings were
960000/1017600/960000 kHz. DVFS report 27 showed the minimum rows
499200/480000/499200 before the intermediate ceilings returned. The last
vote counts were 219/137/269 without failure. No voltage trip occurred.

Both HID paths registered. The key worker recorded no events or faults in
3500 polls. Touch returned three frames in 30000 polls with no contact or
error. GOP opened at 111265230 device us, accepted a surface at 148713223,
copied at 148735443 and retired at 148748466. Three swaps completed without
error. `hw-ram39/panel/gop-1-copy-1.png` shows an Apple logo. Its RGB565
hash matches RAM38. No desktop or physical interaction was confirmed.

Use one unprefixed copy of each BCL window for totals. Some timestamps
were interleaved with other logs. The host SID7 parser also skipped
`[  158.1002880]` because its microsecond field exceeded six digits.
`hw-ram39/boot.cdc` contains 414833 bytes with SHA-256
`cb814699466466002bc708f8e9df34472170935639273113b54d0f41222a3058`.
The host received 48 watchdog ACKs, observed no panic and exited 0. COM10
returned on USB `1-2.2` 0.463 seconds after the commanded CDC-EDL GO.

## D94AP RAM runs 42 and 43

On December 15, 2026 (Shanghai), RAM42 reported seven available CPUs.
Logical CPUs 1 through 6 reached step 7 with the expected MPIDRs and zero
PSCI errors. The shared secondary count stayed at five. ArmCpu `7620b651`
increments this diagnostic with a load, add and store. The old observer
suppressed TSENS. The host stopped after 35 seconds without a reading.
`hw-ram42/boot.cdc` has SHA-256
`4651c5e4c8153a8797839aceb81a3444e360631579ec5d62b1e968692166f8b6`.
COM10 returned on USB `1-2.2` 0.495 seconds after CDC-EDL GO.

RAM43 keeps read-only temperature sampling on a verified topology. A
positive undercount requires timer and IPI progress on every logical CPU
before control. Host tests cover the mismatch. RAM43 itself reported six
secondaries. Of 64 unprefixed SMP reports, 57 had all three masks at `0x7f`.
The 62 thermal reports peaked at 61.4 C. BCL windows covered 5935 ticks,
zero invalid pairs and a minimum of 4285 mV. The final DVFS vote counts
were 808, 391 and 998 with no failure.

Strict prelink, 149 host tests, 265 branch targets, 11 QEMU image cases
and both menu paths passed. The guest, a second transfer, the FAT payload
and the unpacked boot image agreed on kernel SHA-256
`41d1cb5c9683cdca6ef69f4b3a6b67200de1f0159e91b872f44e40a944cd9d31`.
The first standalone copy later differed by two bytes. Its cause is unknown.
Keep `ram43/kernel.macho.discrepancy` and `out/ios27/ram43/guest-recheck.log`.
After a full backup, only `boot_a` changed. The 96 MiB readback matched
`e211f731b4d56809b3728477497953b6a3e347f1394f8d18698eeb0eec9e2bbd`.

DarwinBoot handed off to XNU. OS and SystemOS verified. D94OS,
SystemCryptex and RAM OwnerData mounted. The log records launchd PID 1,
SpringBoard PID 30 and backboardd PID 61. Goodix reported 533 frames,
498 contact samples and 11 downs in 70000 polls without errors or resets.
HID accepted 384 reports and refused none. The key worker saw no events
or faults in 7500 polls. Physical keys remain unverified. GPU CX returned
zero after three writes. The SMMU scan found no active mapping. The GMU
scratch pages were released. ADSP still reported `items=0xe ready=0`.
Fan APID 566 returned status 4. None of this demonstrates GPU rendering,
audio or fan control.

GOP reported 1008 swaps, 1007 copies, 1008 retirements, one blank and no
refusals or errors. At copy 960 the average copy was 5916 us and the maximum
was 9056 us. Of 959 inter-copy gaps, 181 exceeded 100 ms. Copy time alone
does not measure responsiveness. The five CRC-checked CPU-side previews in
`hw-ram43/panel` show the logo at 132.047 s, its fade at 246.822 s, lock
screen at 249.695 s, Home at 260.031 s and a white opening surface at
294.591 s. The Weather and Calendar widgets were white. More app icons
appeared later. These previews do not verify physical scanout.

Preferences PID 488 logged 45076 wakeups over about 13 seconds at 296.034 s.
At 315.355 s XNU reported a crash and a full corpse queue. Neither message
identifies the exit reason. The early PID filter skipped this application.
`hw-ram43/boot.cdc` contains 3318254 bytes with SHA-256
`852f15c09d8d594288bc13af68299651687ffc4995bbbb8fd4d26576863b7481`.
The host received 101 watchdog ACKs, saw no kernel panic and exited 0.
COM10 returned on USB `1-2.2` 0.430 seconds after commanded CDC-EDL GO.

## D94AP RAM run 44 (host only)

RAM44 added a read-only log of stable LPG fields when decoding fails. It
passed strict prelink, 150 host tests and the QEMU checks. Image SHA-256
`5cd17a2527161eaf7b03c0fd6342392347559477f38d77d0cbccc8b9409b4f7c`
was not installed. RAM43 remained the baseline for RAM45.

## D94AP RAM runs 45 to 50

The local evidence root is `D:/UniXNU-NX769J/24A446`. Each run uses
`hw-ramN/boot.cdc` and `hw-ramN/after/boot_a.img` (96 MiB). The second
RAM45 capture used the installed image. Return times measure CDC-EDL GO
to a fresh `05c6:9008` on USB `1-2.2`, not a watchdog timeout.

| Run | Readback SHA-256 | CDC SHA-256 | Bytes | ACKs | Return (s) |
| --- | --- | --- | ---: | ---: | ---: |
| 45 | `29e18553fa0771481da67e5da5371e4e2b4f5f801e2e98ea4f0cd6fab766ed66` | `4f876c3cdc9ca3fec805e5d24e8305997c2747ed3062015e239144b3c302e750` | 1942079 | 117 | 0.421 |
| 45-settings | `same RAM45` | `b2220882ee9e890e5a5228cd608d1235116d397d3b6224ea4961ff4cd303e968` | 1306710 | 162 | 0.454 |
| 46 | `0fe249c66b345bb19da4de0ea345d27ce855fbd932f68e541554654a3d5cebf1` | `a45fd14eaa1816707c1b4228dd859255fcad402d09ae24e9ca812e87fd93b6f1` | 1536073 | 149 | 0.489 |
| 47 | `61ac186ad601aab8d817c0dc95c60ddc1267ec4d1bdb75f89e66ae8d2cd7caa6` | `a76987cc9368cca7c56895666ef3ef5e39be4514050a6e457734629ed54d1fbe` | 1705218 | 150 | 0.438 |
| 48 | `91aec2bdb46c87165f700768916054b751d52082bdaea3b46f3629f1592a122b` | `824d065fc7f54e26b5671ed540fe81a4c7296af1fc66d664a6b5df252fe37fd0` | 1258992 | 116 | 0.447 |
| 49 | `5a44218485e38123ae0b59ee84d5a585be830fd71e4d70835d953c0f81893f76` | `837abe501eefd96c4fb35540d50ed1380c9e252fef6a9c0d26f5dcc9647adcdd` | 1306310 | 116 | 0.439 |
| 50 | `3040c0f5787ce9d9278625134d5e6e89efb4a70ebd3b15b9022fef0d9ffae7c5` | `3550f022e7d64b139ea893c558c78cb4a28bb776262edc8b22a707eaa9e604a6` | 1329856 | 116 | 0.439 |

RAM45 captured Preferences PID 559 activation at 352.311404 s, a wakeup
report (45015 over about 17 s) and exit at 376.988193 s with status `0x9`
and reason `10/0x8badf00d`. This identifies the application watchdog, not
the blocking operation. Retain the 16 frames in the second capture. Track
white Weather and Calendar widgets independently from slow application
launch. The user reports that application icons are present.

RAM46 logged 184205266 us for 1966080 UFS reads. RAM47 added a bounded
fast poll before the paced wait and logged 171776757 us. RAM48 and RAM49
logged 177057439 and 172706150 us at the same read count. Block counts
differ. These observations do not establish an application speedup.

RAM48 through RAM50 found no active GPU mapping. The SMR sample was zero,
but CB2 through CB21 retained nonzero SCTLR state (`all=2102 any=3fffe71e`).
Do not reclaim these contexts. RAM49 and RAM50 repeated the same PCIe0 GCC
snapshot (`off=3f`). RAM50 saw UART14 SE6 `80004000`, `off=1` and matched
eight WCN command DB keys. Only timestamped copies survived for BT and WCN.
Replay `scripts/nx769j-milestone.py` on the raw capture. These rows do not
establish voltage, PCIe link, UART activity or radio firmware readiness.

The two stock trees in `out/ios27/ram50/handoff.log` agree on DWC3, MPSS
and IPA routing. Native USB remains off while early CDC owns the controller.
Reading the modem FAT volume does not start MPSS. DTC still reports missing
`reg` or `ranges` on `/soc/hwlock` and `/soc/display`. Resolve those from
provider bindings rather than adding guessed registers.

RAM50 verified OS and SystemOS and mounted volatile Data. Of 71 plain SMP
reports, 64 had all three masks at `0x7f`. The peak was 62.5 C. All 6824
BCL pairs were valid, minimum 4285 mV. Goodix recorded no contacts in 77500
polls. The key worker recorded no events or faults in 8625 polls. Six
CRC-checked previews in `hw-ram50/timeline.png` show the logo at 127.779 s
and the lock screen from 309.448 to 386.371 s. GOP retired 2400 copies
without a blank or error. These are CPU images, not physical scanout or
GPU evidence. ADSP completed the proxy exercise with `submitted=0` and
ended at `items=0xe ready=0`. No audio or charging service is established.

## D94AP RAM runs 51 to 54

All four runs used volatile Data. The evidence root and return-time definition
are the same as for runs 45 to 50. Each `hw-ramN` directory contains the full
before and after images, `verified.json`, `boot.cdc`, `milestone.txt`, the
CRC-checked previews in `panel` and the contact sheet `timeline.png`.

| Run | Readback SHA-256 | CDC SHA-256 | Bytes | ACKs | Return (s) |
| --- | --- | --- | ---: | ---: | ---: |
| 51 | `8b4f160eb9f44edec4fb3f18a7847849d3dc524e51c8ec1fd9e0e12ee73ce744` | `00bd3d1ab6b9b490d7ef8d120cd5cec8f8729dd62ba04ee2f50532a7a593bbb3` | 1258459 | 116 | 0.443 |
| 52 | `24747f61ba528f5912ae155b96190ffb3701b4a1665cc01f9435b24dd6fb0e0d` | `cfc7d6decd2ad79729c8c03516d0d04caf94e7a98e7f285e439a915c5e952150` | 1429025 | 116 | 0.438 |
| 53 | `749a34db951b08694f6d4a2f9dd2394579aeb8a87904b25a46bd304937482422` | `8ff6322e25a9ec1045f354178113d6840b7eb1e75d6c274b2a82dfeba804eeda` | 1142940 | 116 | 0.455 |
| 54 | `e71db126b73a255c803e8ac70407c0ebec4e90a4fc75e8bceb0a27fadbf57989` | `15262dfb01a50b7a4cdbce5a0209256ac4093f929d977f3af8bfb6ee531953c5` | 1136180 | 116 | 0.438 |

| Run | SMP full / plain | Peak C | Valid BCL pairs | Minimum mV | Frames | First captured lock screen (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 51 | 67/74 | 64.8 | 6824 | 4285 | 6 | 300.062 |
| 52 | 65/71 | 64.8 | 6924 | 4285 | 7 | 278.227 |
| 53 | 64/71 | 63.7 | 6726 | 4285 | 5 | 335.916 |
| 54 | 64/70 | 65.2 | 6725 | 4235 | 5 | 338.480 |

Full means ready, timer and IPI were all `0x7f`. BCL minima use the window
records, not the less frequent serial voltage lines. No invalid pairs or
kernel panics were observed. Frame times are samples, not transition times.
RAM53 logged a blank after copy 11 at 331.847879 s. RAM54 logged two after
copy 13 at 326.130049 and 326.135929 s, with no transfer errors. These do
not identify the cause of white widgets. RAM54 recorded 77500 Goodix polls
and 8625 key polls without contacts, events, resets or key faults. Both HID
interfaces registered. No unattended capture tests a physical gesture.

The [DRV2 control](official-adsp-rails.md#board-result-and-production-limit)
failed. RAM54 still reported `items=0xe ready=0`. The GPU survey found no
active SMR and retained nonzero CB2 through CB21 state. Neither an ADSP
launch nor GPU rendering is established.

Run `python3 scripts/nx769j_audio.py` with the ABL and live Android DTBs.
`out/ios27/ram52/audio.log` records both hashes and the GPR, GENI/AW882XX
and WCD939X checks. The [GPR fixture](../package/tests/gpr_host.c) tests
an owner-assigned port, token, connection generation, timeout, retry and
malformed replies. It has no GLINK endpoint. Require DSP power, PAS, Ready
and crash handling before testing SPF, graph creation, routes and DMA.

The last RAM54 shadow record covers 2523136 physical reads, 4464919 blocks
and 223571882 us in the transport. Of the requests, 2373310 were single blocks
(94.06%). A 4096-tag direct map found 303416 full requests (12.03%) and
306580 matching blocks (6.87%). No reads were skipped. Do not equate this
with launch latency. The read-only RAM53 voltage refresh before RAM54 is in
`hw-ram53-supply-1445`, separate from the main capture.

## RAM55 verified root cache

The full 96 MiB backup matched RAM54. The strict fileset had complete
mappings and no missing or stubbed symbols. QEMU read all 1000 argument
bytes and the firmware suffix. The Android menu check passed.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `57bed0967f63c75dc7953fde2d071057f4ef677d9d9b96798368beb711c06f37` |
| Kernel | `5036328e318789e3216d46e0eda646d46401b8fbf4113159238ec8629ba33255` |
| Payload | `6c203866715622e9193532c58c19b15fba1621c03ec27e0c45bc1bc37a75cd85` |
| Candidate and full boot_a readback | `be2c7ed9adb6395d4e28bce09a7db397a44e22e4254734fa11a9563fe03f4837` |
| hw-ram55/boot.cdc | `4cc309fa3b85f4a50c3bb9b6eda83d4b784b5e4990887e70a43c5ad0917d59ba` |

Both root policies passed. The [read cache](IOS-ROOT-STORAGE.md#verified-ram-data-read-cache)
allocated 16777216 bytes. The last sample recorded 2359296 physical commands,
4352750 blocks and 210238421 us of transport time. Of 2700557 logical reads,
341261 hit (12.64%). The single-block rate was 341261/2544162 (13.41%).
No rejects or root read failures appeared. RAM54 and RAM55 handled different
workloads. Neither capture measures application launch latency.

The 1308164-byte capture contained 116 ACKs and no detected panic. All 6821
BCL pairs were valid. The minimum was 4235 mV and TSENS peaked at 63.3 C.
The complete SMP masks appeared in 64 of 70 plain rows. Six CRC-checked
frames showed the logo at 123.997 s, a dim logo at 297.801 s and the lock
screen at 301.244, 311.264, 341.278 and 366.296 s. One blank and zero errors
appeared in the last GOP totals. No contacts or key presses were recorded.
The settings watchdog, slow launches and white widgets remain separate open
issues. The user confirmed the application icons are present.

GPU CB2 through CB21 retained state. The GMU release reported `mapped=0`.
L14B again returned three zeros and the ADSP worker kept submission inhibited.
CDC-EDL GO preceded fresh COM10 `05c6:9008` on USB `1-2.2` by 0.438 s.

## RAM56 radio pin handoff

The 96 MiB backup matched RAM55. Strict prelink, the 1000-byte QEMU argument
check, the Android menu check and the full boot_a readback passed.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `86801ddfd564b0ec34ee8b5064d250fa21214b068ee43392e89df8f47dd7e43b` |
| Kernel | `0b52d8ffcc0fc7453c0ade268fb89844cc5df85852577f3693fb416a5a067ac8` |
| Payload | `a09180fe2427d4ef7531862a11f5feeeaab099c53c843cd23b858a6640570e32` |
| Candidate and full boot_a readback | `032e4ab411e3f370af3e26fa6ac2e214333043eddbc05d60114ec6fc7609cab3` |
| hw-ram56/boot.cdc | `e04f716a5584585d6a87c90e7cd4261b5378819119f73172148be08dd37e7b8f` |

The 1428138-byte capture contained 116 ACKs and no detected panic. All 6824
BCL samples were valid. The minimum was 4235 mV and TSENS peaked at 62.9 C.
The three complete SMP masks appeared in 64 of 70 samples. Both root policies
passed. The last cache sample counted 2424832 physical reads, 4450024 blocks
and 217104744 us in transport. Hits covered 352095 of 2776927 logical reads
(12.68%) and 352095 of 2612488 single reads (13.48%). No hit was rejected.

Seven CRC frames showed the logo at 121.486 s, a dim logo at 281.366 s and
the lock screen at 285.522, 295.539, 325.555, 350.562 and 380.583 s. The
last GOP totals showed 3911 copies, one blank and zero errors. Goodix and key
polls saw no contacts or presses. The lock screen clock and low battery icon
remain unverified against the host time and BCL samples. No application was
launched from the lock screen.

The paired GCC snapshots showed CLK_OFF masks `3f` and `1`. Command DB
resolved eight distinct providers in 2848 reads. The seven TLMM pins matched
on both passes (`reads=28 mux=0 oe=0 in=60 latch=0 writes=0`). Only GPIO95
and GPIO96 read high. No clock, enable, reset or rail was changed by this
probe. GPU CB2 through CB21 retained state. The L14B control still returned
three zeros. DSP submission remained inhibited. CDC-EDL GO preceded fresh
COM10 `05c6:9008` on USB `1-2.2` by 0.431 s.

## RAM57 early panic and RAM56 recovery

Do not boot RAM57 again. Prelink, QEMU and the full boot_a readback passed.
UFS reported slot 106 and bank 70. GCC, rail and pin snapshots completed.
The observer then reported `NX769J EARLY panic` without a WCN stream result
or a backtrace. The failing instruction is unknown. Treat the early marker
as a failure even when the console has no panic string. The capture ended
with two ACKs including a fresh post-fault ACK. CDC-EDL returned in 0.431 s.

| Artifact | SHA-256 |
| --- | --- |
| RAM57 source archive | `8552d3b8386f0c8dffad628cac4eda3ea3edd63ab5aa54ef90ddcd915ea6afc4` |
| Failed boot_a and saved readback | `147e49c396660d5e523efc9aca32ea6110d4b49fffdc882645cf2a66c4ac77d9` |
| hw-ram57/boot.cdc | `45e23a70fb9a07d428738f1c60a41e24901dbe1930f230dfdcf3ab006a45704e` |
| Restored boot_a and full readback | `032e4ab411e3f370af3e26fa6ac2e214333043eddbc05d60114ec6fc7609cab3` |
| hw-ram56-recovery-after-57/boot.cdc | `7793f5324feec3a3af0513968c78bddfb6e29d80ce3eefe2d8a48bed1d28b5e0` |

After restoring the 96 MiB backup, both root policies passed. The capture
contained 1366579 bytes, 115 ACKs and no detected panic. All 6821 BCL samples
were valid. Minimum supply was 4235 mV and peak temperature was 62.1 C.
The three SMP masks were complete in 64 of 70 samples. The cache had 344340
hits and zero rejections at 2375680 physical reads. Seven CRC frames showed
two logo states and five lock screens from 290.888 to 387.707 s. GOP counted
3617 copies and zero errors. No physical input occurred. GPU CB2 through CB21
retained state and L14B still returned zeros. CDC-EDL returned in 0.444 s.
Independent enumeration confirmed COM10 `05c6:9008` on USB `1-2.2`.

## RAM58 passive radio survey

The full 96 MiB backup matched RAM56. The 24A446 RAM build passed strict
prelink and 14 QEMU checks including Android entry restoration. The signed
OS and SystemOS windows passed. The last UFS sample counted 2392064 physical
reads, 4403697 blocks and 213911523 us in transport. Of 2738702 logical
reads, 346638 hit the cache. There were zero rejections.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `e2d992e5bd43452c68f2cb954d0bbfaddafb7453d1d0647dac9232948ef4d6ff` |
| boot_a and full readback | `22ab16cd65830bd4b23d1f36fc7810c8cace9094805f1fad0f4f17814c1a4873` |
| hw-ram58/boot.cdc | `8ac9d85ac2220fe3a3eaf1b0e5da78f88032e6b04396a3e9c5d4a757e3eb68c3` |

The 1342891-byte capture had 116 watchdog ACKs and no detected panic. All
6726 BCL samples were valid. Supply reached a minimum of 4185 mV and TSENS
peaked at 63.7 C. The three SMP masks were complete in 65 of 71 samples.
GOP reported 2795 copies, zero blanks and zero errors. Six CRC frames showed
the logo at 120.098 s, a dim logo at 308.444 s and the lock screen from
310.641 to 375.670 s. No physical input or Settings launch occurred.

ShengUfs observed 107 groups, two valid entries and no match for the three
WCN streams. The UFS owner selected slot 106 and bank 70 without reuse. USB
and IPA were outside this survey. GPU CB2 through CB21 retained state. L14B
returned zeros and DSP submission stayed inhibited. CDC-EDL GO preceded
fresh COM10 `05c6:9008` on USB `1-2.2` by 0.432 s.

Keep the user reports separate. App icons are present. Apps launch slowly.
Weather and Calendar widgets show white blocks. Settings responds late,
shows a white screen and closes. RAM45 confirmed a Preferences watchdog
exit with `0x8badf00d`. The blocking operation and any link between chronod
and the widgets remain unknown. Revisit with process and UI evidence after
hardware bring-up. The lock screen clock, battery icon and fan subtype `b`
also remain open.

## RAM59 USB and IPA stream survey

The signed 24A446 OS and SystemOS windows passed after strict prelink, 14
QEMU checks, a complete RAM58 backup and a matching 96 MiB boot_a readback.
The separate RAM58 supply refresh had 198 valid samples, 4285 mV minimum,
50.9 C peak and 13 ACKs. No partition was programmed during that refresh.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `288d8faf5d680cf964a17de6351619881066572886a275a9442952b451529cd6` |
| Kernel | `5a047fa72ce51a12d2e23d19168ec79dc8a620422a58102b29e4c86742b11c3c` |
| Payload | `f32df66c8ba72bdbd3531fded4f50a8a13db63ad2e497687f7d9ce3704e49cdd` |
| boot_a and full readback | `60d90432ded62d70dfda0d6ade1693c440f1a223a9dadde745dab6152305f7ba` |
| hw-ram59/boot.cdc | `93d34774cbdffba754e4bc86a985b650127c019ecfd1d6bf52a9e539ae0da97e` |

The 1295345-byte capture had 116 ACKs and no detected panic. All 6823 BCL
samples were valid, with a 4185 mV minimum and 61.0 C peak. The three SMP
masks were complete in 66 of 72 plain samples. No contacts or key presses
occurred in 77500 Goodix and 8625 key polls. Six CRC frames showed logos at
122.562 and 308.993 s, then the lock screen at 312.603 through 377.619 s.
GOP recorded one blank after copy 11 at 309.139 s, 2851 copies and zero
errors. One chronod PID had corpse records. No Preferences launch was tested.

The [USB and IPA walk](official-usb-network.md) found USB slot 0, bank 0,
no IPA or WCN matches, and UFS slot 106, bank 70 without reuse. GPU CB2
through CB21 retained state. GMU memory was released unmapped. L14B returned
three zeros, so no DSP image was submitted. The final cache sample showed
341595 hits in 2700891 requests, 2540829 verified singles, zero rejects,
2359296 physical reads, 4364452 blocks and 212169963 us in transport. This
is not an app launch measurement. COM20 detached after CDC-EDL GO. Fresh
COM10 `05c6:9008` appeared on `1-2.2` 0.447 s after GO. Independent host
enumeration saw the same port and no CDC device.

## RAM60 verified sequential UFS reads

The D94AP 24A446 RAM configuration used `nrc=2`. The 623 checked inputs
matched the build archive. All 185 host tests and 14 QEMU checks passed.
The full RAM59 backup and RAM60 readback matched their boot images. The
separate RAM59 supply boot peaked at 43.6 C and returned to the same port.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `59ea09a0115b9efe7f63aff6fdd3edbc3988d754f0e9a3fd3152df38159d8c21` |
| Kernel | `75f59dbb3cb6c231ccfc21680776c0cdac218a9dfd170c37a5382e1934e4b944` |
| Payload | `2d29f9939bf75323dce9690acbdc8f7a7914c1af6beea70053cc2171ee66f80a` |
| boot_a and full readback | `35feb08ed5be3ef61b92a9371a4bbf6d6a089e31d4b369318542d81eaddda5e9` |
| hw-ram60/boot.cdc | `c01c1e67cee9593094377cbe712e2d1a56084dfcc0d5eb9f5921352db8368095` |

Both root policies verified. APFS mounted D94OS, D94SystemCryptex and
volatile OwnerData. See the [read comparison](IOS-ROOT-STORAGE.md#ram60-read-comparison).
The capture had 1243699 bytes and 116 ACKs. No panic or UI loop was detected.
All 6822 BCL samples were valid. The minimum was 4185 mV and the peak
sensor reading was 62.5 C. The three SMP masks were complete in 64 of 70
plain reports. CDC-EDL GO was followed by CDC loss and a fresh COM10 on USB
`1-2.2` after 0.416 s. Independent enumeration confirmed only 9008 there.

Six CRC frames show two logos and four lock screens. The first sampled
lock screen was copy 15 at 307.351 s. GOP retired 2815 swaps with one blank
and zero errors. In 80000 polls Goodix saw 298 frames, 280 contact samples,
five downs, zero bad checksums and zero resets. The last sampled HID report
showed 256 accepted and zero refused. The origin of these contacts is unknown.
No bottom-edge summary, physical key event or Preferences activation was
observed. The capture cannot establish release delivery or app latency.

## RAM61 HID delivery and GPU contexts

The full 96 MiB backup matched RAM60. The strict D94AP build passed both
POST seals, 187 host tests and 14 QEMU checks. The diagnostic replay passed
188 tests. The 1000 argument bytes included `nrc=2`. Both root policies
verified. D94OS, D94SystemCryptex and RAM OwnerData mounted.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `9b187ff402cd83e63b9d1cb3b6d5eac4adbb2efe2e03530615cbbe9b1b219baa` |
| Kernel | `bb70af14f0295415c489eba9532aceb571ecb417a4d3a50bb5801ff8164e9d42` |
| Payload | `355f316cae195b96ea7acc21a96bb0d00836d5150322fb1b99d79f918ad2b9ff` |
| boot_a and full readback | `b1ba56bbdde5b8db632ffc26da0f62696ed7aec6de965aab97a126df3219482f` |
| hw-ram61/boot.cdc | `73ec8a158533c487417bd710bfbd47162122aa71e8c6bb6313eeb2765fc6b9d1` |

The capture had 2129801 bytes and 116 ACKs. No panic or UI restart loop
was detected. The minimum of 6922 valid BCL samples was 4185 mV with zero
invalid samples. TSENS peaked at 63.7 C. All three SMP masks were complete
in 64 of 70 plain samples. CDC detached and COM10 returned on `1-2.2`
0.408 s after GO. Separate enumeration confirmed 9008.

Six CRC frames show two logos, the lock screen at 311.484 s, a transition,
home at 351.535 s and a white foreground view at 376.635 s. GOP retired 986
swaps with one blank and no errors. The home frame has app icons and blank
Weather and Calendar widgets. A chronod process had a corpse record. The
relationship to the widgets is unknown. App load latency remains open.
Preferences PID 584 activated at 353.021579 s and exited at 378.413580 s
with status 9 and reason `10/0x8badf00d`. The SpringBoard watchdog interval
was 25.392001 s. The capture includes 16 frames and slide `0x618000`.
The exit reason alone does not establish the cause of the stall.

Goodix recorded 1112 frames and 1091 contacts in 80000 polls with no bad
checksums or resets. HID accepted six presses and six lifts. No contacts
were active or pending at the last sample. No refusals, retries or physical
key events were recorded. The source of the touches is unknown. No gesture
was injected. Two copies of the cache row at physical count 901120 were
interleaved with other output. Neither was a complete standalone row.
The read-ahead history remains partial even with zero reported rejections.

Across 140 GPU ownership reads, all 20 disabled candidate banks had nonzero
controls with 18 distinct values. No route was active. Private GMU storage
was released unmapped. The same RAM61 image booted for a supply check
before RAM62. CB2, CB5 and CB18 changed by XOR `8200`, `40000` and `80000`
respectively. The supply run peaked at 52.9 C and returned 0.456 s after GO.
Neither run granted a context lease. ADSP still reported three zero L14B
responses and no submitted image. USB retained slot 0 bank 0. UFS used slot
106 bank 70. No IPA or WCN stream matched.

## RAM62 interleaved root reads

The D94AP RAM build passed 189 host tests, strict prelink, both POST seals
and 14 QEMU checks. The 1000 argument bytes included `nrc=3`. The saved
96 MiB `boot_a` matched RAM61. Only `boot_a` was programmed. Both root
policies verified and D94OS, D94SystemCryptex and RAM OwnerData mounted.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `911dd4817b1185cee60df7765e8478d1946aa8ed20bf66bd7a1e4aaf0abbe1f8` |
| Kernel | `ccd38288025b787546cfe57367587bb43c0077d79d77a7a1a8009d4b0f17ee09` |
| Payload | `abf5f6e7654c6db53740c4f6638f2d37dba643abac6522b1e9b6d9fb3dd0adb9` |
| boot_a and full readback | `bfb45e85be2f859ac1f91dec269bc432cf1762da24c10f67c75c69cd320544c0` |
| hw-ram62/boot.cdc | `0fc0715b7044ba2442f50bf2a8fd2cb08acfc8f01caacf6e9b72938565a38cc2` |

The 1445188-byte capture has 116 ACKs, no detected panic or UI restart loop,
6823 valid BCL samples, zero invalid samples, a 4185 mV minimum and a
64.1 C peak. All SMP masks were complete in 66 of 71 plain samples.
COM20 detached and COM10 returned on USB `1-2.2` 0.450 s after CDC-EDL GO.

GOP retired all 3344 copies without blanks or errors. Six frames passed CRC.
The third shows the lock screen at 286.609 s. Goodix saw no contacts in
77500 polls. Keys reported no events or faults in 8625 polls. No Preferences
activation was captured. SpringBoard and chronod exceeded wake limits.
chronod PID 262 recorded 45005 wakes in about 253 s and a corpse record.
Keep widget rendering, wake sources and the RAM61 launch timeout open.

USB retained slot 0 bank 0 and UFS used slot 106 bank 70. No WCN or IPA
route matched. GPU controls were retained in all 20 candidate banks.
The GMU buffer was released unmapped. L14B returned three zeros with rc=5
and ADSP submitted no image. See [storage results](IOS-ROOT-STORAGE.md#ram62-interleaved-reads).

## RAM63 local link measurement

RAM63 passed 190 tests, strict prelink, both POST seals, all 14 QEMU checks
and the 624-file input replay. The saved 96 MiB matched RAM62. Only `boot_a`
was programmed. The full readback matched the QEMU candidate.

| Artifact | SHA-256 |
| --- | --- |
| Source archive | `24623f95ece4e04431b986c2a8c820513030529e4605c242268e6a5d04d62227` |
| Kernel | `a132da60d08559ade847f4874cce284e15fb977c2330f629c74ee7df98805506` |
| Payload | `246b17641011aa71b2c6189402c52fa414db2c7c2ebbca600ac809bdebed18c2` |
| boot_a and full readback | `03b4ba0f4e1c650bcf702f67af3b9954f3405b1db295c9a7eba4474cac40d3fb` |
| hw-ram63/boot.cdc | `e18a79f3aa3d84e0bf3c98f81ec888573d19376d4b414f7f7084467083046e4a` |

All six UFS attributes matched Android. Both policies verified. The last
cache pair covered 1818624 reads and 1430509 hits without rejections.
The 5559167-byte capture recorded 116 ACKs, no panic or UI restart loop,
6922 valid BCL samples with no invalid readings, 4135 mV minimum, 62.1 C
peak and full SMP masks in 67 of 73 plain samples. COM10 returned on USB
`1-2.2` 0.418 s after GO. A separate enumeration confirmed 9008.

GOP retired 1012 copies without blanks or errors. Seven CRC frames show
lock screen digits at 281.529 s and home at 324.420 s with app icons, white
Weather and Calendar widgets and the Settings launch transition. The next
home frame at 350.928 s shows both labels on black. Goodix recorded 1275
contacts in 80000 polls, no bad frames or resets, five HID presses and
five lifts with no pending work or retry. Their origin is unknown. No
physical key event appeared in 8625 polls. No gesture was injected.

Preferences PID 581 activated at 315.618068 s and exited at 345.572649 s
with status 9 and reason `10/0x8badf00d`. The interval was 29.954581 s.
The 16 recorded frames have slide `0x194c000`. The two launch failures
have different sampled stacks. No single cause has been established.
GPU bank controls remained nonzero, no stream was claimed, and private
staging was released unmapped. USB and UFS retained slots 0 and 106.
The L14B comparison failed again. ADSP remained unsubmitted.

## 24A446 SM8650 shared-kernel loop and final boot, 2026-12-16

The shared `UniXNU-sm8650-common` tree at commit
`c385d9ce97b2ba3b72735e52c4622289f16c2572` was cross-built on the macOS
container with `NX769J_GMU_IMAGE=.cache/gpu-firmware/gmu_gen70900.bin` and
packed into the 96 MiB Android v4 `boot-24A446.img` candidate (SHA-256
`d59615b105997452999b3195095d9b038efc6c1a89b0c7a4b7a54f0ea3c969e1`). The
kernel used by the candidate has SHA-256
`5e36f81f012d5006f4dffbb4e7a69e7eaac3def94f7676766521b015fc6f99ea`, and the
128 MiB payload has SHA-256
`6ba64e844db4277023519780816ffa96a1ab960ff18e9777fda4edf55e542c2e`.

Two hardware rounds ran the full loop through the live GPT-selected `boot_a`:
backup, write, full readback, reset, UEFI, UniXNU, CDC, host capture, CDC-EDL
and fresh 9008. `out/sm8650-loop/hw-run1/summary.json` records `passed=true`.
Round 1 backed up original `boot_a` (SHA-256
`0ab7636153420dfecaefd0374eaf0497449104da7509e41b3622fec91d50e0c9`) and
returned to COM10 at USB `1-2.2` 0.449 s after CDC-EDL GO; round 2 backed up
the verified candidate and returned in 0.440 s. Both rounds logged handoff,
XNU IRQ, SpringBoard, backboardd, 116 watchdog ACKs, and no fault or UI loop.
Their finalized CDC captures are
`hw-run1/round-01/cdc.raw` (1488474 bytes, SHA-256
`30f41cf70ae220faed206a69bcd652f7be2ac7f1bc2975787a3965c9145e1340`) and
`hw-run1/round-02/cdc.raw` (1443278 bytes, SHA-256
`087a3751f219025648d65149258bbf78b4271841c09eeefbe3db3227f781ca69`).

Both rounds recorded ADSP requests completing (`NX769J ADSP modem ok=1 step=6
family=2 reads=18 calls=46`; `plan status=0 loads=55 bytes=24231064
zero=43396913 config=56464`; `split status=0 image=0 program=0 files=58
hashed=56 bytes=24299936 reads=6183 calls=1462`; `stage alloc=1 loads=56
copied=24287528 zero=43396913 sealed=1 meta=1,1 submitted=0`) and GMU
staging (`GMU plan=0 ext=77808 tcm=540 queues=17 first=60002350
last=60012350 mapped=0`; `GMU clean=1 line=64 held=1`; `GPU CX status=0
writes=3 wait_us=3 off=7000 value=1 mask=1f7f cx=f822f800 hw=80000202
ahb=0 vote=1`).

Final boot used the same verified candidate and was left running with a
detached watchdog feeder. `out/sm8650-loop/hw-final3/final/final.json` records
`handoff=true`, `xnu_irq=true`, `springboard=true`, `backboardd=true`,
`fault=null`, `ui_loop=null`, `probe_alive=true` (PID 261292) and
`cdc_edl_sent=false`. The device remained enumerated as CDC `1209:316d`
(COM20) with serial `NX769J-24A446` after the run. See also
`docs/SM8650-COMMON-EVIDENCE.md`.
