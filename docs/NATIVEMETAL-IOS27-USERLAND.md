# NativeMetal user-space bring-up

This investigation targets NX769J / SM8650 / Adreno 750, iOS 27.0.1
`24A446`, D94AP and XNU `12377.121.6`. Runs 13 through 18 use separately
identified kernels and images; run 18 is the current device checkpoint.
All changes described here are uncommitted on base revision
`2303ce7be3dee7a17016fcf041bd2b8b8fa89fca`.

## Reused sources

Both `3rd/` and `3rds/` were searched again. GitHub repository searches for
SM8650 Metal, Adreno750 Metal and NativeMetal, plus the selected repositories'
current commits, were refreshed on December 16, 2026.

| Source | Reused evidence or implementation |
| --- | --- |
| `UniXNU/NativeMetal` at `aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9` | The selected source is still the current upstream head. Its A750 PM4, compiler and frontend remain selected. |
| `UniXNU/UniXNU` at `0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff` | Existing `scripts/rust-pac-rewrite.py` and its tests on the build host |
| `limingerf/UniXNU-tb710fu` at `2ce678dbdbb8f03245ecf314974767bce957d94c` | arm64e builder, Rust callback import renaming and PAC rewrite sequence. Its PAC rewriter is byte-identical to the selected official copy. |
| `gdsjzh/SnapMetal` at `d181bb6957f6918f802ef61dfc66a107d37178bb` | iOS arm64e build and `_MTLDevice` factory implementation |
| `VeloXNU/metal2adreno` at `3060954be3ac012cf36ae99281feca6af5db629e` | iOS arm64e build and factory implementation |
| `3rds/UniXNU-sheng/package/OfflineMetalPluginProbe.mm` | Per-file executable sandbox extension for an owner plugin, followed by NSBundle loading |
| `3rd/UniXNU-NX769J` | Earlier Metal discovery tests and addon mount integration |
| `Fearless109/hakios-sm8650` at `533439fd9be267aa0614098e59939644c001a17f` | Additional SM8650 GPU reference source retained under `3rds/` |
| `HExplorers-Smx/OnePlus12-XNU-Port` at `6438b28cd784a34f3f779a696252011603ffdac6` | Additional Adreno 750 staged GPU bring-up reference retained under `3rds/` |

The official PAC rewriter SHA-256 is
`80e375d50fc85c5c07b0cd69c91d9d7bee99829e678752309445985703c6a9f9`.
The builder checks this identity and invokes the existing script. No additional
PAC rewriter or shader compiler was introduced.

## ABI and probe changes

The plugin, probe, Rust static library and nine Mesa compiler archives now use
arm64e. Clang uses `arm64e-apple-ios26.5`. Cargo uses `arm64e-apple-ios`
with `build-std=std,panic_abort`. Release ThinLTO remains disabled for the
installed Rust and Xcode LLVM versions. Existing Mesa build commands and
generated headers were reused for the 401 compiler units.

The builder compiles the upstream `RustPacBoundary.c`, applies the established
Rust callback import renames, and runs the official linked-image rewrite and
independent audit before signing with 4096-byte code pages. The linked image
audit reports 589 indirect calls and 55 tail-calls routed through the existing
boundary, with 50 local jump-table branches preserved. The official rewriter's
unit tests passed. Architecture checks reject mixed arm64 archives.

Ordered probe patch `0004-probe-metal-stages.patch` adds startup markers,
explicit NSBundle loading and a real Metal 16x16 render-pass clear with pixel
readback. The original nm-gpubench then continues through shader compilation
and its benchmark scenarios. An explicit `NXNM_FACTORY` diagnostic mode can
select the plugin factory. The normal mode uses `MTLCreateSystemDefaultDevice`.

Ordered patch `0005-probe-executable-extension.patch` reuses Sheng's file-scoped
executable extension for the exact plugin path. Its consumed handle remains
valid for the diagnostic process lifetime. It does not change global sandbox
policy. The kernel and GPU power sequence are unchanged.

## Device run 4

The full 96 MiB image and readback SHA-256 is
`46fb335a7b71400fa657dbd11576eaa056214a7a1ecf43b6c323915a973e7249`.
The owner trust bundle is
`d8140742b84b2165a19b2775f281c1ae2cc877e2582d64191d15ecb5862f87ef`.
This candidate includes probe patch 0004.

Eleven physical-entry QEMU cases and the menu, Android fallback, DarwinBoot
input and complete 895-byte argument checks passed before flashing. Active
`boot_a` was backed up and programmed. Its entire readback matched.
The handset reached UEFI, UniXNU, IRQ entry, user space and the lock screen.
Explicit CDC-EDL returned to fresh COM10 `05c6:9008` on USB `1-2.2` after
0.458 seconds at `2026-12-16T04:55:19.205Z`. Peak TSENS was 67.2 degrees C.

The complete capture has zero vktest PAC violations and zero vktest fatal
exceptions. The probe reaches `stage=entry`, `stage=foundation` and
`stage=plugin-load`. NSBundle then fails with NSCocoaErrorDomain 3588 and
`file system sandbox blocked mmap()` for the addon plugin executable.
This establishes the next failing boundary. It does not establish Metal
rendering. Vktest submissions and retirements remain zero.

Local evidence is retained under `out/nmv2-abi/` and
`out/sm8650-loop/hw-nmv2-4/`. The raw CDC SHA-256 is
`a7ea11e2cda5d38e9c819f3c948b4c2df4a88f5c6722fc37e322ad9d714b55f2`.

## Device run 5

The next image includes the file-scoped executable-extension patch. Its
SHA-256 is `3c4e3ac09d5d840cf17dad11b1b49bc39dab8f8b93e8f62ab7501c93bbbd0204`.
The matching owner trust bundle is
`eba6e86b47a99179923f6d0d0156e4528f6a46942ff75814158abfcf9e528812`.
It passed the same QEMU checks and its full boot_a readback matched. The token
was issued and consumed with handle 0 and errno 0, but loading the addon through
its original `/private/var/ngpu/addons` path still failed the mmap policy.
Explicit CDC-EDL returned to same-path COM10 9008 in 0.446 seconds at
`2026-12-16T05:04:17.907Z`. Evidence remains under `out/sm8650-loop/hw-nmv2-5/`.

## Device run 6

Image `08b4d45c8b125b7bb18dc042d0e1eaad9e63fb4eaedc7adb4fa1f8db618bef17`
changes only the probe's plugin path and executable-extension path to the existing
read-only `/System/Library/Extensions/NativeAdrenoMetal.bundle` view. It uses
trust bundle `9d86db1d509573a60782a967ffb078f9cc9423dd5c7489ad3db826a5e14a3a82`.
The same QEMU cases passed and the full boot_a readback matched.

The standard system path loads successfully. `MTLCreateSystemDefaultDevice`
returns a device. The probe submits a Metal render-pass clear, waits for command
completion and reads all 256 pixels back correctly. The first RGBA pixel is
`64,128,191,255`. The complete capture has ten vktest submissions, ten retirements,
zero drops and ten IBs. There are no vktest PAC or fatal-exception messages.
The replay command succeeds for actual user Metal work and fails independently
when `--require-benchmark` is selected.

```sh
python scripts/nx769j-metal-replay.py out/sm8650-loop/hw-nmv2-6/round-01/cdc.raw
python scripts/nx769j-metal-replay.py out/sm8650-loop/hw-nmv2-6/round-01/cdc.raw --require-benchmark
```

The probe then enters online MSL compilation. The in-process Apple MTLCompiler
service initializes from version 32023. The complete log identifies why the
process exits. It inherits bluetoothd's fatal 24 MiB InactiveHard limit and is
killed by memorystatus after reaching 24580 KiB. The launchd job then restarts.
The original nm-gpubench timing and correctness report has not completed.

The current patch 0004 gives the signed diagnostic process the existing
`com.apple.private.memorystatus` entitlement and sets only its own active and
inactive limits to 256 MiB, retaining fatal enforcement. It reads both limits
back and refuses to continue if admission fails. Command IDs 7 and 8 and the
16-byte properties layout were verified against the selected XNU 12377 header
and authorization check. One reference's GET command number differs from this
target and was not copied. No other process limit or kernel policy changes.
Temporary signal and compiler-boundary diagnostics were removed before hardware.

Explicit CDC-EDL returned to fresh COM10 `05c6:9008` on USB `1-2.2` in
0.443 seconds at `2026-12-16T05:11:19.412Z`. Evidence remains under
`out/sm8650-loop/hw-nmv2-6/` and `out/nmv2-system/`.

## Cache completion and repeated device runs

The selected GPU builder stages Adreno740 revision
`c6cb924f630e3ce5e173192e29b132400fe9f828`. This differs from the newer root
reference checkout. NativeMetal and Mesa retain their original pins.

The probe inherited bluetoothd's fatal 24 MiB inactive limit. The signed probe
now sets and reads back its own fatal 256 MiB active and inactive limits.
Online MSL compilation then succeeds. It uses standard Metal discovery through
the system Extensions view. There is no manual NSBundle loader or factory fallback.

Intermittent pixel errors persisted when the existing fast-sync path was
disabled. That diagnostic change was removed. The staged VM only acquired
GPU writes for imported buffers. Cacheable writable system BOs could retain
stale CPU cache lines after GPU completion. The device patch
`nx769j-ios27-system-acquire.patch` uses existing cache maintenance before
retirement. It excludes readonly, coherent and write-combined mappings. The
old ABI has no per-job write ranges, so clean-and-invalidate preserves dirty
CPU lines in unrelated buffers. An extracted production-loop regression fails
against the original source and passes after this patch.

Kernel `8341d49a8ee63b876488340b5d4bb3473c5f85d0af73a8d195e61b2670752422`
and image `fa8ec2d9a2c9f7229fcddd0ada98ec7ba5a968ac46bf5bf6172f58a44db666ce`
passed all seven original cases in cold boots 10, 11 and 12. Each boot records
one benchmark start, 60 timed iterations and five warmups, 229 submissions,
229 retirements, zero drops and zero fence timeouts. Launchd restarts exit
through the existing once-per-boot claim.

Run 10 completed its hardware cycle with peak TSENS 69.1 C. Run 11 completed
the benchmark but the cycle failed at the unchanged 70 C thermal stop, with
sampled peak 71.4 C. After idle cooling in 9008, run 12 completed at peak
57.9 C. Run 12 read back the installed image and booted it without a write.
It returned through explicit CDC-EDL in 0.452 seconds at
`2026-12-16T06:30:08.824Z`.

## Device run 13 with system clients

The existing XNU `NativeSandboxGrantProcess` helper compares comma-separated
process names and does not expand `*`. The board now supplies the actual
probe, compositor and widget renderer names. This preserves the existing
service-specific interface.

| Artifact | SHA-256 |
| --- | --- |
| Boot image and full boot_a readback | `6498303b350f07d7f3162f34684167703a0dc5d6ec4f72585bd29743edbd0d92` |
| Kernel | `b46a23d0cca64fb361db834eeba6ddc0fa403c0b488db3be82125dbec35c50b8` |
| Owner trust | `6e27f116b07a2e9a3f740fffa5902ab0c39f8b85b5a2846d83816aac220e002d` |
| System-client addon | `88ff341cea9de8fec3e1ca4fe064ce5834195a9148a3a1c6d00290b357f68f17` |
| Payload | `dd49e6cf9a3b0fe0dec2011b56bc939405cfea90cd20087cc3350cf9d7acd85e` |
| Raw CDC | `54b1c4c417bfee128b52c7e33b32dab634af6c35a493ddf28afe8fb235824b4b` |

The candidate passed eleven physical-entry QEMU cases, the Android menu and
restored Android kernel action, DarwinBoot validation and inspection of all
895 command-line bytes. The active boot_a backup matches the retained
`fa8ec2d9` image. Only boot_a was programmed. The full 96 MiB readback matches.

The hardware command was

```sh
python scripts/nx769j-9008-loop.py --image out/nmv2-final/boot-24A446.img \
  --expected-sha256 6498303b350f07d7f3162f34684167703a0dc5d6ec4f72585bd29743edbd0d92 \
  --rounds 1 --capture-seconds 280 --thermal-stop-c 70 \
  --out out/sm8650-loop/hw-nmv2-13
```

| Check | Device observation |
| --- | --- |
| Default GPU | Qualcomm Adreno 750 NativeMetal V2 through `MTLCreateSystemDefaultDevice` |
| Clear | 256 correct pixels, first RGBA 64,128,191,255 |
| Compute | 4096 words match `i * 3 + 0x1000`, both 64-word guards intact |
| Original render cases | Seven PASS results at unchanged iterations and tolerance |
| Probe jobs | 230 submitted, 230 retired, zero dropped |
| Backboardd | Device created, 484 submitted, 484 retired, zero dropped |
| SpringBoard | Device created, zero submitted jobs |
| Fatal probe results | No PAC exception, fatal exception or memorystatus kill |
| Display | Five CRC-checked frames include lock screen and Home Screen |
| Widgets | Calendar text is visible, Weather remains white |
| Copy timing | At 480 copies, mean 49031 us and maximum 71646 us |
| Recovery | 75 watchdog ACKs, explicit CDC-EDL, fresh COM10 9008 on USB 1-2.2 |
| Temperature | Peak 52.5 C with the unchanged 70 C stop |

CDC-EDL returned in 0.466 seconds at `2026-12-16T08:04:37.138Z`.
The guest screen displays an older date. The host UTC timestamps identify the run.

The global core fence counter reports seven timeouts. Source inspection shows
that the outer wait passes a zero-deadline poll to the core. An unfinished poll
increments this counter. This capture does not distinguish such polling from
an expired final request. The strict `--require-api` gate therefore rejects
run 13. The next driver patch adds final completed, pending, expired and failed
wait counters without changing any deadline. Pending polls remain visible.

Evidence is retained under `out/sm8650-loop/hw-nmv2-13/round-01/`, including
`round.json`, `console.decoded.txt`, `cdc.raw` and `panel-final/`. Captured
benchmark JSON can contain interleaved kernel text. The replay verifies the
scenario rows and counters without claiming complete JSON extraction.

## Application admission follow-up

The existing `@ios-apps` frontend selector initially covered installed app
containers and two system graphics extensions. Built-in apps and their widget
extensions live under `/Applications/`. Ordered patch 0008 adds that root,
`/System/Applications/` and the OS Cryptex application root.

The device's ordered XNU patch extends the same service-specific grant for
those paths. It resolves the executable vnode into a bounded 1024-byte path,
releases the vnode on every acquired path and requires an application bundle.
Only AGXAccelerator open/filter checks enable the path selector. Existing
exact-name grants and registry property checks retain their prior behavior.
The extracted helper test includes missing vnodes, resolution errors,
unterminated paths, root boundary failures and non-GPU services.

Patch 0008 also mirrors the existing bounded driver error channel to the
console where the sandbox permits it. Patch 0009 adds an optional Settings
launch after the original benchmark completes and uptime reaches 240 seconds.
The packer's `--open-settings` flag supplies a read-only marker and launchd
flag. The probe uses the system SpringBoardServices entry point and its own
launch entitlement. A return code alone does not establish successful UI display.

## Completion evidence

The full target includes real Metal API work, desktop composition, application
interfaces and widgets on the panel. Per-process submissions, correct readback,
presentation and UI behavior have separate checkpoints. `--require-system`
checks actual compositor jobs and final-request error accounting. It does not
validate pixels, app responsiveness or widget content. Current Home Screen
frames still contain a white Weather widget. Settings launch and interaction
remain pending the application follow-up cycle.

## Device run 14

Image `46dd905864eabcce2f7a1a4440843f7892f4fac5906f6a992b692284bbcea2bb`
uses kernel `53e6fc837350df03bc07d6e7b40fa757bfaf994f532f7af5227c1e0942e50f51`,
trust `a667b028199a04d8c6474acf11f4f43670eefb11033fcbd7506d2d6c2b9f4f7f`
and payload `bf2ee2fad2b7016efbe44f5c8108298015654001e4c3a7e90aaa0bd58d9bb8af`.
The new output directory is isolated from the older `nmv2-system` artifacts.
The first pack attempt refused to overwrite an older image. It was not flashed.
The candidate was rebuilt in `out/nmv2-system14` and received fresh QEMU checks.

The full active boot_a backup matches run 13. The new image passed full
96 MiB readback, UEFI, UniXNU, DarwinBoot, XNU and user-space checkpoints.
The unchanged benchmark passes seven cases. Compute and clear pass again,
with 230 probe submissions and retirements and zero drops.

Backboardd completes 1949 submissions with zero drops. Its counter advances
across 41 timed observations spanning 290.177948 seconds. The final-request
counter records 2179 completions, zero pending API polls, zero expired requests
and zero failures. The old inner counter reports 44 timeout polls. This
separates completed outer requests from unfinished internal polls on hardware.
SpringBoard creates a device but records zero jobs.

The bounded error mirror records `MTLBinaryArchive is unsupported` in PID 30.
The strict `--require-system` result stays false because this error remains.
The Settings launch request returns 3. Seven panel frames end at a lock screen
with the swipe prompt. No Preferences launch or Settings crash is established.
The later probe obtains the system error string and normal unlock/launch
result using the existing SpringBoardServices and FrontBoardServices APIs.
Their signatures were checked against frida-core revision
`aeea5cac9abcb9bed364246202b861c2bb6223b5`. No Frida injection or bootstrap
interception is used.

Peak TSENS is 54.8 C. Explicit CDC-EDL returns to fresh COM10 `05c6:9008` on
USB `1-2.2` in 0.427 seconds at `2026-12-16T08:57:08.416Z`. Raw CDC SHA-256 is
`e75efadfa91782ca4462f599d9ef07846672ca500e31d700f537c8dee42a3692`.
Artifacts remain under `out/sm8650-loop/hw-nmv2-14`, a workspace junction to
`D:/UniXNU-NX769J/24A446/hw-nmv2-14`. The candidate is stored on D through the
same type of workspace junction to preserve free space on C.

The replay reports compositor progress separately. Its sustained-work check
requires at least three advancing timed samples spanning 30 seconds. This is
a bounded progress checkpoint and supplies no frame-rate or long-term
stability claim. Old captures retain their previous strict timeout behavior.

## Device run 15 with RGhA presentation

Image `d14d539d889ce8be6a82d8b14a53916568af4cdb4bf947e05ee14a93a15a7f25`
matched the complete 96 MiB boot_a readback. The active partition was backed
up first, and only boot_a at LUN 4 sector 112006 was programmed. UEFI,
UniXNU, DarwinBoot, XNU and the user-space probe completed. The capture
contains 2883536 CDC bytes with SHA-256
`86603787141fb2d7348c0fc28de5e6a1fcff0e57fb3e2635bc3dd1548b25be58`.

The compositor selected the 64-bit half-float surface format `0x52476841`
with zero planes and an 8960-byte source stride. The existing CPU conversion
passed all 2961 shared/blit pixel checks but wrote 111 words beyond the visible
63x47 rectangle into IOSurface padding. Run 15 therefore reports
`surface=FAIL pixels=2961 shared_wrong=0 blit_wrong=0 padding=111`.

The probe completed all seven benchmark cases with 232 submissions and
retirements and zero drops. Backboardd completed 288 jobs with zero drops
across 19 advancing samples spanning 200.121902 seconds. SpringBoard still
created a device without submitting a job. The strict system result remained
false because `MTLBinaryArchive is unsupported` remained visible in the driver
error mirror.

The Settings launch returned 11 with `ui-launch-error=timeout`; the later
FrontBoardServices completion callback reported no PID. This is a failed
launch observation, not a successful Settings start. The RGhA CPU copy at 240
samples had mean 46912 us and maximum 67475 us. Peak TSENS was 54.0 C. Explicit
CDC-EDL returned to fresh COM10 `05c6:9008` on USB `1-2.2` in 0.450 seconds.

## Device run 16 with exact linear stores

Patch 0012 prevents the A740 linear fast-store path from using allocation
slack to write the 64x48 block grid when a 63x47 render rectangle has
horizontal padding. Clear and DontCare render passes now use the exact
CPU-visible rectangle. The regression covers the run 15 geometry, a fully
aligned 64x48 control, Load capacity, MSAA, missing resources and tiled
layouts.

Image `a0a9d18903ff675d87117332a408814c86ac1ef0bfd3b3e8ca73afc570a189a9`
matched the complete boot_a readback. The raw CDC capture has SHA-256
`09b136e60458fde9d230161cee0558d0315b3cf25fb8864e55c1efcdf966d1aa`.
The surface check now reports
`surface=PASS pixels=2961 shared_wrong=0 blit_wrong=0 padding=0`. This
establishes preservation of the tested padding words; it does not yet prove
every IOSurface layout or every GPU resource lifetime.

Backboardd completed 185 jobs with zero drops. Its counter advanced across 12
timed samples spanning 180.111468 seconds. All 423 outer waits completed with
pending, expired and failed at zero. SpringBoard still submitted zero jobs.
The initial surface validation moved ahead of the UI launch, and the Settings
request returned 0 with Preferences activation PID 529. No new panel frame
captured the Settings interface, so application rendering, interaction and
crash-free operation remain unverified.

GOP swaps, copies and retirements advanced together to 167 and then remained
unchanged for the final timed window. This is a compositor progress stall
checkpoint, not proof of a fence deadlock. The 120 RGhA samples still averaged
44175 us with a 66918 us maximum. Peak TSENS was 54.8 C. Explicit CDC-EDL
returned to fresh COM10 `05c6:9008` on USB `1-2.2` in 0.451 seconds.

The next cycle must add runtime VM memory counters and stage timestamps for the
Settings process, then compare the last GPU retirement, longest unchanged GOP
interval and UI events. Optimizing the half-float conversion without changing
padding, cache or retirement semantics is the next display-copy task.

## Device run 17

Run 17 image `49dba883f6cdd8efe446782e54fe451695a7eee5ed54c9c5a9dcf71b539f2cee`
completed the boot_a readback, UEFI/UniXNU handoff, XNU, user-space probe and
explicit CDC-EDL return. The raw capture is
`4f1dc1b09fca1c8dcf21bebd48e83f92b77a79ff58d913a39a77e5616f346cfa`.

RGhA conversion now uses the paired integer path. The device reported 240
samples with mean `42191 us` and maximum `56395 us`; the IOSurface
validation remained `surface=PASS` with zero padding changes. Backboardd
completed 259 jobs with zero drops and 18 advancing samples. GOP progress
advanced through the capture and the stall detector did not fire.

Settings launched and remained alive as PID 584 through the 29-second monitor,
but `ui-frontmost` remained unavailable. Preferences,
WidgetRenderer_Default and the tested widget owners still submitted zero GPU
jobs. The panel showed a predominantly white Settings surface and white widget
cards, so this run establishes the remaining rendering boundary rather than a
Settings completion.

A later wildcard experiment (`83adbe64`) reached an early
`vm_pageout_page_queue` data abort and recovered through CDC-EDL. That image
did not carry Sheng's explicit wildcard branch or the connect-mapping grant.
The correct design remains service-scoped: only the accelerator's
`NativeSandboxGrantProcess` value is honored, and the mapping grant is limited
to `AGXDeviceUserClient`. Do not introduce an unconditional all-client
carveout.


## Sheng-aligned admission correction after run 17

The device log contains repeated `Sandbox: ... deny(1) iokit-open-user-client
AGXDeviceUserClient` messages for widget extensions. The earlier `"*"` value was
not sufficient because the NX769J XNU patch did not yet port Sheng's explicit
wildcard branch. The accelerator property only selects the grant for this
service; it is not a system-wide sandbox change.

The local XNU grant now follows Sheng's implementation. It returns success
when `NativeSandboxGrantProcess` is exactly `"*"`, and it adds the
`native_kobj_map_grant` path for selectors 2863 and 2864, limited to the
`AGXDeviceUserClient` class. `GpuPublish.cpp` restores the service-scoped `"*"`
property, adds Sheng's `IOGLBundleName`, and attaches to
`native_adreno_published_service()` when that weak export exists, falling back
to the platform service. The A750 chip, GMEM, UCHE and UBWC facts come from
`drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Gpu.h`; the board keeps
its rails, firmware, display geometry and client policy. Host checks cover the
wildcard branch, connect-map grant, shared A750 facts and the accelerator
properties. Hardware proof still requires a new boot that records widget and
app opens, non-zero GPU jobs, Settings and widget pixels, then returns through
CDC-EDL.
## Device run 18 with Sheng-aligned admission

Image `f9e915715af1b4b972ebb1b89f407758fbc2135646f0be1103e5dba8ef3c5a62`
was built from device `35f950e`, SM8650 common `9e6fc5d`, kernel
`88eb73753cd7c426eabe5e6dadc64e49cb6dcb85e0bd39ab3b65ce96c6a7993c`,
repacked addon `cf3fa6aaea9c8f1b0d74dded4880af4fad0c2aca3fce97780580001a37324787`
and trust `555e1fc2bb9b1d85412c11de2ad124349d22a6a230ee807f6898080cb4250c1b`.
QEMU passed all eleven packed-image, menu, Android fallback, DarwinBoot and
argument cases. The full active `boot_a` backup matched
`83adbe644d8d0048b4dc8fa3c7bc8190ab43247d03a102f0c47bc60db037c118`;
the complete 96 MiB readback matched the candidate.

The handset reached UEFI, UniXNU, XNU IRQ, SpringBoard and backboardd. The
benchmark completed with `overall: PASS`: 232 vktest submissions and
retirements, 235 GPU submissions and 235 completed final waits, with pending,
expired and failed all zero. Backboardd created one accelerator client and
completed three jobs without drops. The earlier `AGXDeviceUserClient` denial
records were limited to three early backboardd attempts before publication.

The Settings smoke still returned 11 (`timeout`), the FrontBoardServices
callback returned `completed=0 pid=-1`, and no `ui-monitor` samples followed.
Preferences, WidgetRenderer_Default, WidgetRenderer_Home, Weather and
CalendarWidget therefore remained at zero discovery and zero GPU jobs. This
run proves the Sheng wildcard and connect-map path reaches real user GPU work;
it does not yet prove Settings or widget rendering.

Explicit CDC-EDL returned to COM10 `05c6:9008` on USB `1-2.2` in 0.502 seconds.
Peak TSENS was 45.9 C. Raw CDC SHA-256 is
`0957f753fecdda5087e7c1be34e94bcf664178dc92fc3534215060a156e8cb78`.