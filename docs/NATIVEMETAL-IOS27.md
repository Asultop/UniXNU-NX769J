# NativeMetal V2 on iOS 27 (24A446)

## Mainline on NX769J

R366 and R367 use core `44ed3bf26dbbb74b9711cd4b975dabee67ca78bf`.
The signed R357 executables retain their original PAC source identity
`fed8ee0a`. The stager accepts only this reviewed pair of core revisions.
It checks the committed PAC tool and the on-disk tool against the same
digest, verifies the driver gitlinks and checkouts, then verifies the
entire effective tree. The binding test checks the actual checkout in
`link.json` separately from the immutable signed receipt. The observed
plugin digest starts with `710e24d7f9ef` on all three builds.

`NX769J_METAL_PROFILE=mainline` selects the [mainline pins](../scripts/data/nx769j-nativemetal-mainline.json).
UniXNU `fed8ee0afac76b60b02ef549c244bc39ec4dc63c` records NativeMetal
`6e484f522ef620d1fa93a58a32f3f27ea054b43e` and Adreno740
`9bf9160945029173f2c64a688f8caed8d74927c5` as gitlinks. Its component
catalog still lists the older NativeMetal revision `677cdbbb`. The
[source tool](../scripts/nx769j_nativemetal_mainline.py) checks both gitlinks
and their checked-out revisions. The separate AdrenoMetal component
uses the legacy Metal2Vulkan and Turnip runtime. This profile uses
NativeMetal's AIR, NIR, IR3 and PM4 pipeline with nine Mesa compiler
archives.

The [five patches](../patches/nativemetal/ios27/main-6e484f52/series)
carry the probe, exact linear GMEM stores, the board presenter, the iOS
frontend changes and the one-shot CoreAnimation readback. The following choices replace the R272 series.

| Upstream change | Effective NX769J behavior |
| --- | --- |
| #95 | Keep A750 layout and rotation checks. Format 542 uses a validated full-resolution RGB444 shadow. Reject a rotated RGB444 request. |
| #96 | Keep parallel compilation and per-key coalescing. Record compile durations around actual compiler calls. |
| #111 | Request triple buffering by default. `ca-triple-buffer=0` skips the setter and leaves the QuartzCore value unchanged. |
| #137 | Keep AIR C ABI 6, cache format 13, the PSO cache and two-plane YCbCr conversion. Omit the old recent-cache patch and format 12 seeds. |
| #140 | Keep scanout abort handling, UBWC lifetime checks and the upstream Rust submission backend. Use canonical methods 19 and 21. Omit the private compact manifest extensions. |

The presenter still checks each leased slot, CPU mapping and GPU access.
It completes a direct frame with `0x4e580100 | slot` only after GPU
retirement and sends format 5 for a valid retired fence. The kernel
must independently check slot ownership and the submitted writable range.

### R355 submission and CPU access

In the staged `6e484f52` source, `rust/native-metal-v2-ffi/src/lib.rs`
collects only imported root tokens from the prepared leases. The XNU
backend filters coherent read-only imports, combines duplicate access
flags and clears conflicting CPU tags. A complete Method 19 or 21
manifest therefore covers the imports that need maintenance. It says
nothing about which owned buffers the job touches. The historical
`NXRM` list and conversion bit are absent.

The frontend can request `NO_CPU_MAP` (bit `0x20`) for private and
memoryless textures independently of `NM_PRIVATE_BO_NONCOHERENT`.
Both Rust allocation paths then omit `BO_CPU_MAP`. Views inherit the
root pointer. Unmapped UBWC textures initialize their flags on the GPU.
Private texture reuse can also select an already CPU-mapped allocation.
Track CPU exposure for the lifetime of the backing storage. The PM4 ring
and temporary command buffers issue `BO_MAP` **before** `BO_CPU_MAP`.
The first GPU mapping cannot establish permanent GPU-only use. A late
CPU mapping must account for earlier GPU writes before exposing bytes.

The four matched gestures in `r355-cadence/logs/gpu-window.json` use
52 points each and have 265 touch votes on each build. The
[method counter](../package/gpu/Nx769jGpuMethods.inc) combines rendering
and conversion submissions on mainline. Sum both R352 categories before
comparing the completed compositor calls.

| Metric | R352 | R355 |
| --- | ---: | ---: |
| Submission time across calls | 392,336 µs / 368 | 623,257 µs / 314 |
| Mean per submission | 1,066 µs | 1,985 µs |
| Median SwapBegin to SwapEnd during contact | 9,148 µs | 10,273 µs |
| Contact intervals above one panel period | 59 / 85 | 74 / 77 |
| Confirmed moving FPS at 120 Hz | 58.324 | 52.000 |

The windows include different job mixes. These figures establish the
observed cost change. They cannot isolate cache work or CoreAnimation.

### R372 frontend comparison

The two optional [experimental patches](../patches/nativemetal/ios27/experimental-6e484f52)
adapt the [batch lookup changes](https://github.com/UniXNU/NativeMetal/pull/144)
and [linear anchor guard](https://github.com/UniXNU/NativeMetal/pull/145)
to the five R357 patches on `6e484f52`. R372 kept generation checks and
propagated the IOSurface flag from seven root assignments to both views
and the manual 3D subview. The 13 guarded calls leave the original anchor
lock, layout and reference checks in place for eligible textures.

R372 was rebuilt with the iPhoneOS 26.5 SDK for arm64e. The Apple
signature checks and the 4,501 code pages passed. The hardware readback
of `vendor_boot_a` contained the 17-member addon with plugin
`1e63161862d2c8b63f5506b158be7d5524ffc87c649f250325f17fae364e4e84`.
The GPU ABI fingerprint was unchanged. The desktop result was 61.006 fps
against 65.635 for R370. See the [measured comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r371-and-r372).
The current five-patch series and pair receipt still select R357.
The private `nx769j-mainline-6e484f52.r372` build retains its own
source, signatures and pins. Never mix the two pairs.

### R355 CoreAnimation readback

Run the [offline check](../scripts/nx769j_nativemetal_ca.py) with the
24A446 owner-symbols cache, prepared inputs and signed plugin.

```sh
python3 -B scripts/nx769j_nativemetal_ca.py "$CACHE" "$R355/inputs/inputs.json" \
  "$WORK/build/signed/NativeAdrenoMetal.bundle/NativeAdrenoMetal"
```

QuartzCore UUID `76ce2a6edba4335da5ac77a1c1b286a6` exports
`CAGetDebugOptionEnvVariableName`, `CAGetDebugOption` and
`CASetDebugOption`. On this build the name table contains
`CA_FORCE_TRIPLE_BUFFERED_LATENCY` at index 200. The getter reads the
low bit of the same byte the setter writes. Resolve the name in the
compositor process at runtime. The index belongs to this offline check.

The full 980-byte R355 command omits both `ca-triple-buffer=0` and
`ca-free-wakeup=1`. The constructor checks `/tmp/nm_disable_triple_buf`
at startup. Periodic checks require the free-wakeup hook. The signed
plugin remembers the requested value and never calls the getter.
Its effective option remains unknown. A future same-process check can
read the option after the setter and at the first external update,
reporting an unavailable getter separately. This requires a rebuilt
plugin and preserves the GPU ABI. The three confirmed DPU pages describe
scanout ownership independently of the CoreAnimation option.

### R357 CoreAnimation observation

The [frontend](../patches/nativemetal/ios27/main-6e484f52/0005-ca-note.patch)
records the startup request and schedules one read after a completed
frame with a retired ticket. The utility queue looks up the option by
name. A weak reference prevents the queued operation from extending
the channel lifetime. The existing 128-byte Method 18 pipeline note
carries the result. The [receiver](../patches/drivers/Adreno740/main-9bf91609/0008-ca-note.patch)
checks the version, length, fields, unused tail and live presenter task
before a single diagnostic message. Completion and display ownership
never depend on this message.

On R357 the registered compositor reported `trigger=1 startup=6 lookup=0
index=200 effective=on` at 53.262896 s. This proves the option value
at the sample. The independent [source and DPU records](NX769J-DISPLAY-DIRECT-AUDIT.md#r356-and-r357-motion)
measure different parts of the pipeline. The 980-byte boot arguments
are unchanged. A missing note or missing getter remains inconclusive.

The private build `nx769j-mainline-6e484f52.r357` used the same pinned
SDK, ABI, Mesa archives and PAC tool. Both executables passed Apple's
strict signature verification. The pair check validated 4,501 plugin
pages and retained 17 carrier records. The [pair receipt](../scripts/data/nx769j-mainline-pair.json)
records all digests. Its SHA-256 is
`f84f698375c3db90d8f3d9c5379366c0430aa16009ac5343022a9b8237bf3f6e`.

### Build and verify

Use a fresh workspace outside the UniXNU checkout. Set `ABI` to the
kernel driver's effective `NativeAdrenoABI.h`. Its expected SHA-256 is
`c080c225f3b4de38016eac8742573af1e257bedc7428e8d9fcd0f8e6cb963899`.
The source step compares all 209 effective files with the reviewed tree
and records `.unixnu-ios27-mainline.json`. Transfer the staged sources,
the board scripts, pins, include directory, entitlement file and patch
series to the Mac together with the merged core's PAC tool.

```sh
python3 -B scripts/nx769j_nativemetal_mainline.py source \
  --core "$CORE" --kernel-abi "$ABI" --out "$WORK/src/NativeMetal"
```

On the Mac, use Xcode with iPhoneOS 26.5 and its Metal toolchain,
Rust with rust-src, Cargo, llvm-objcopy, xxd and Apple codesign.
The [builder](../scripts/build-nx769j-nativemetal-ios27.py) checks
all nine arm64e archive hashes. `NM` points at the copied source tree
and `PAC` at `scripts/rust-pac-rewrite.py` from the pinned core.

```sh
NX769J_METAL_PROFILE=mainline python3 -B scripts/build-nx769j-nativemetal-ios27.py \
  --nativemetal "$NM" --mesa-source "$MESA" --mesa-build "$MESA_BUILD" \
  --pac-rewriter "$PAC" --out "$WORK/build" --jobs 6
```

Keep `build/manifest.json` with `build/signed/`. The signed plugin and
probe both embed a fingerprint of the source identity and kernel ABI.
The pair step checks the physical markers, Mach-O code pages, entitlements,
dependencies and embedded Metal library. The pinned R245 carrier supplies
13 auxiliary records and the other trust modules. The new build supplies
the plugin, bundle metadata, resource seal and probe. Both GPU CDHashes
are replaced. The output directory must be fresh.

```sh
python3 -B scripts/nx769j_nativemetal_mainline.py pair \
  --base "$R245" --build "$WORK/build" --out "$WORK/pair"
python3 -B scripts/nx769j_nativemetal_mainline.py verify \
  --base "$R245" --build "$WORK/build" --out "$WORK/pair"
NX769J_MAINLINE_CORE="$CORE" NX769J_MAINLINE_WORK="$WORK" \
  python3 -B scripts/test_nx769j_nativemetal_mainline.py -v
```

### Signed host result

The earlier R355 and R356 `nx769j-mainline-6e484f52.UD8pDp` build used Rust 1.98.0 and
the pinned PAC tool. The audit recorded 610 indirect calls, 55 tail calls
and 52 preserved jump tables. Apple strict signature verification passed
on both executables. The pair check verified 4,501 plugin code pages.
All six host tests passed. The archived Mesa working tree had a stale
Git metadata path. Its revision comes from the existing build record and
the upstream pin. The archive bytes and arm64e architecture were checked
directly. These results cover host construction and integrity only.

| Artifact | SHA-256 |
| --- | --- |
| Effective source tree | `679b87b372a49ce33e926f40035dc2517860888dae833391ec68a417e711ea62` |
| Patch series | `80e49d1db13740fbe683d6e08e4f9d05c820580c10c6b0e23bdeebe3c26f5d56` |
| Build manifest | `d98c79fe4fb45e7ddf47edf3df2fa3a159bd11b8b7c08f03cacc95416cc917f7` |
| Signed plugin | `1332ac5cded4ba90c1c03e5f0cc17b187b4c12013f3c5e136a48ff04578a0b74` |
| Signed probe | `117431defc1ab973ce7fadefae8b62a8576bca06ae48ce9a738430be7bc8cee2` |
| GPU addon | `4af3160e87d5079986c34f6a9836dd30680c9cd648606f980cf854a84a7addb0` |
| Trust cache | `0c19494d8facc0d05c9593de745b51c2d77d5ab7d22a691c93e9ef2b3615d513` |
| Pair receipt | `4229ace092078ff60d37f8c18a3ade6cde2a991ea2b868aa26ded43eebf6be84` |

## Historical R79–R81 baseline

R79 through R81 use [NativeMetal main after PR 88](https://github.com/UniXNU/NativeMetal/commit/24d15979cf470f90b312c2c5db42f41a80638e0b).
Only the seven patches under `main-24d15979/` listed in `series` apply. Patch 0007 imports private format 542 as a two-plane RGB surface.
The older patches remain historical fixtures. Rebuild Rust, PM4, AIR,
the frontend and the probe together. AIR C ABI 6 and cache version 12
replace ABI 5 and cache version 11. Do not reuse an R78 Rust archive.

The native device factory and IOKit transport come from upstream. As in
[sheng](https://github.com/UniXNU/UniXNU-sheng/blob/4c68819/scripts/pack27-gpu.sh),
the iOS bundle publishes NativeAdrenoMetalDevice. Pass `--core UNIXNU` to
the image builder or set `UNIXNU_ROOT`. The builder runs the core
`scripts/make-gpu-addon.py --publish --no-daemon` with the signed plugin
directory and verifies the extracted files before preserving the board's
other payload members. The R79 reference used UniXNU `c0748a38` for this
step. The standalone archive path remains available without either option.

The iOS 27 D94AP driver accepts the compact Method 19 manifest.
NX769J includes the validated owned handles during the locked preparation
step. Upstream releases the device lock around IOKit submission and
finishes the prepared job afterward. Do not add the compact extension
to a Method 21 or CPU-tagged request. Keep the client list, linear
RGhA conversion, leased BGRA pages and paired Magic9 display timing.
The R78 surface writer policy excludes conversion and surface writes from
command buffer coalescing. Entry points without a hardware implementation
can return nil. SDK selector counts alone cannot prove API compatibility.

### R81 hardware checkpoint

The R79 lock and home wallpaper had dark blocks. R80 restored the
render list by verifying descriptor roots against the actual leases.
Using linear color textures for Mercury alone changed the blocks into
streaks. R81 also keeps its private texture mappings accessible, skips
owned texture pool reuse, disables command buffer coalescing and requests
conservative clear, synchronization, VSC, compute tile and disk cache
policies for MercuryPosterExtension only. The combined change does not
identify which individual setting caused the artifact.

The R81 boot_a readback was
`6a8f5a7889f8d98b1f000e9b155b6bcf1483d19ac4b026e96ceccd99357c72be`.
Only the addon and trust members changed from the R78 boot payload.
The SDK audit matched 503 of 603 selectors in 25 protocols. The driver
still reports MTLBinaryArchive as unsupported.

Four lock screen previews showed a smooth gradient. All differed from
R78 copy 77 in the upper reference strip. The raw mean absolute channel
difference across the fixed comparison rectangle was 0.604 on a 0 to
255 scale, versus 71.186 for R80. This is an unregistered comparison.
Preview 7 crossed a CDC reconnect and was incomplete.

| Three paired runs | 360 ms | 400 ms |
| --- | ---: | ---: |
| Confirmed movement intervals | 257 | 299 |
| Missed refresh periods | 16 | 13 |
| Display counter FPS | 56.794 | 57.816 |
| Elapsed time FPS | 56.825 | 57.851 |
| Median touch to first confirmed swap in ms | 101.303 | 103.614 |
| Mean GPU conversion in ms | 0.789 | 0.780 |

The user confirmed normal lock screen, home screen and Control Center.
All 36 gestures completed with no excluded groups. Across both speeds,
556 intervals over 9.691190 seconds gave 57.372 FPS, up from 44.942 on
R78. Median time from contact to the first confirmed swap was 102.79 ms.
The wider touch windows in the archived log cover 2459 frames over
55.419319 seconds, including gaps between motions. They averaged
44.371 FPS. These measurements do not establish a sustained 60 FPS.

## Historical R54-based NativeMetal branch

Start from the local tag `nx769j-r54-stable` (d46e568). The reference boot
SHA-256 is `d535f9c9200e9421fd54bdd55c0c0adfc4221ee3b1a3489ad3d72498c2d50b6b`.
Keep the R54 kernel ABI, 60 Hz paired pipes and three splash slots. The
NativeMetal plugin has no Turnip library in its addon. The Rust backend
submits PM4 through NativeAdreno ABI 2 and can use the kernel's 60-entry
method 19 for imported memory.

Apply the full series before building. Patch 0016 embeds a Metal compute
shader for the RGhA to BGRA conversion, including the source stride of
8960 and output stride of 4464. Backboardd owns the worker. Patch 0021
targets an available splash page directly. The kernel verifies the latch
and retains the staged path for unavailable leases. The bridge's completion time
does not measure GPU cycles, so the presenter reports unsupported hardware
timestamps. Patch 0017 fixes deferred sampler LOD parameters, resource
barrier selection and render pipeline function lookup.

After the Mac build below, use `python scripts/build-nx769j-native-image.py
--source R54_BOOT --build BUILD_OUT --output OUT/boot.img --avbtool AVBTOOL
--report OUT/repack.json`. Supply `--kernel adapters.macho --watchdog-loader
LOADER_DIR` for a strictly linked thermal and reset diagnostic build.
The loader must pin the same expanded kernel. The image retains the R54
client list, storage service, networking configuration and Data seed.

Run `scripts/test_nx769j_nativemetal_sdk.py --audit SOURCE BOARD_INCLUDE
GENERATED_INCLUDE` on the compiler host. The iPhoneOS 26.5 audit found
489 direct selector matches out of 603 across 25 paired protocols. Another
49 protocols lack a direct pair. Optional and inherited methods require
individual checks. This metric does not establish runtime compatibility.
Read [the earlier runs](NATIVEMETAL-IOS27-USERLAND.md) as historical evidence.

## R60 performance changes

Patch 0018 separates standalone memoryless and eligible private MSAA
attachments from CPU-visible texture pool entries. Shared resources, UBWC
metadata and all single-sample private textures keep their CPU views.
The PM4 ring starts at 256 KiB and grows on demand. Patch 0019 moves
backboardd onto the display scheduling path and completes eligible
conversion submissions on the waiting thread. The dedicated worker still
waits for the hardware fence. Patch 0020 submits supported non-overlapping
linear private color rectangles to the GPU. Shared surfaces and aliased
resources retain the original copy rules.

The kernel coalesces cache barriers across fragmented ranges for at most
64 pages per batch. Run `python scripts/nx769j_display_rate.py CDC_RAW
--motion` for fresh HID windows and `--watchdog` for physical CPU1
observations. The reported HID age is a correlation at the display latch.
Use `python tools/nx769j_pipeline.py test --profile nativemetal` with the
signed build and pristine source paths from `configs/pipeline.toml`.
The build and package commands verify a pinned set of five artifacts.

### NX769J hardware comparison

The two 24A446 attachments had different gestures and sample durations.
Use the paired RATE and FLOW windows containing recent HID input.

| Metric | R59 | R60 |
| --- | ---: | ---: |
| Active intervals | 75 | 301 |
| GPU conversions | 75 | 301 |
| Frames per second | 10.76 | 16.94 |
| Display controller Hz | 60.24 | 60.31 |
| Fence wait in ms | 19.41 | 16.35 |
| GPU conversion round trip in ms | 37.67 | 16.96 |
| Last HID event age at latch in ms | 127.67 | 74.14 |
| Correlated HID samples | 31 | 90 |

Across 144 and 416 cumulative worker samples respectively, driver-wide
cache work fell from 22.08 to 9.52 ms per conversion interval. Other
submissions may overlap this time. R60 observed 421 swaps, zero GOP errors,
no logged conversion failures and no Preferences exit. The operator
reported normal display output and smoother interaction. The highest
periodic CPU1 temperature sample was 75.3 C. These samples do not verify
the thermal stop in hardware or determine why earlier boots reset.

## R61 display fence qualification

The comparison used [UniXNU-sheng at 2b40a2c](https://github.com/UniXNU/UniXNU-sheng/tree/2b40a2c0536be2c24b99a9dc94255519741e6e66).
Its DPU9 backend delegates producer waits to NativeLegacyDisplay. On this
DPU10 handoff the RGhA IOSurface is the producer target and the BGRA
splash page is only the destination. Compare each pending writer through
the captured global fence with the source descriptor's physical pages.
Use the global wait for incomplete plans, unmapped buffers, unavailable
scratch, excessive work, alias overlap or recovery. No CPU address or
descriptor pointer survives the query. The latch and conversion waits
remain independent.

The driver invalidates its idle proof on submit and publishes a new one
only when the last job completes cache maintenance and releases its VM
holds. The display may use this proof during lock contention. GPU recovery
or a poisoned submission disables it. The CDC FENCE row counts completed
checks, lock-busy polls, idle proofs, surface queries, disjoint results
and pending polls. Poll counts can exceed the frame count.

The R61 run recorded 628 motion intervals at 16.05 FPS, with 17.16 ms
of fence time. Through 768 completed checks only 2 of 556 surface queries
established disjoint writes. An idle proof answered 114 lock-busy polls.
The operator saw normal output. The R60 and R61 gestures differed.

## R62 display-driven GPU requests

The reference is sheng's display-bound interval in
[`GpuDcvsPolicy.h`](https://github.com/UniXNU/UniXNU-sheng/blob/2b40a2c0536be2c24b99a9dc94255519741e6e66/package/GpuDcvsPolicy.h).
The NX769J GMU startup worker remains the sole HFI command sender.
It samples the most recent display fence wait every 16 ms and requests
SM8650 level 6 (578 MHz) for 250 ms after a wait. The bandwidth index
comes from the same board table. Outside this window it requests level 1
(231 MHz). Both table entries must match and GPU publication must succeed.
Use `nx769j-gpu-display-vote=0` to disable runtime requests.

The thermal sampler authorizes a boost only below 65 C and revokes it
at 70 C. Missing, invalid or stale data revoke eligibility. Existing
thermal and supply stops remain active. A failed exchange ends the
policy and a failed boost attempts a floor request. The CDC display
vote records show requests and firmware replies, not measured frequency.

## R63 overlap and writer selection

The design follows the separation of scanout and retirement in
[NX789J MiniIOMobileFramebuffer](https://github.com/GIT-LINCC/nx789j-hakios-ios26/blob/2399474bf91ca7bde0b535b628e609440dfd3cf6/patches/xnu-12377/added/iokit/Kernel/MiniIOMobileFramebuffer.cpp#L2002).
On NX769J the display work loop owns both callbacks. After posting a flip
it can check the next validated RGhA request, wait for its producer and
start conversion into the free private BGRA target. The target stays
reserved until the previous request has retired. A snapshot can delay
retirement. A timeout cannot authorize a flip or target reuse.

For a complete set of pending jobs, select the latest writer of any page
of the source IOSurface up to the initial submitted fence. Wait on that
ticket using the completed global prefix. A younger submission cannot extend
this wait. Incomplete evidence keeps the original global target. This
retains the pinned kernel's ring synchronization contract.

The STAGE counters separate eligible requests, accepted offers, replies
before and after retirement, and aborts. TICKET records complete queries,
narrowed targets and surfaces with no pending writer. PIPE records the
portion of the next request already processed before the previous latch.
Use matched end timestamps and interval counts for RATE, FLOW and PIPE.
Stage durations can overlap. Calculate FPS from actual latch intervals.

On the R63 attachment, 391 of the first 640 flips had a successor offered
through the overlap path. Of these, 118 replies arrived before the previous
retirement and 273 afterwards. One candidate was abandoned. Of 456 ticket
queries, 437 were conclusive, 10 cleared the wait entirely and none selected
an intermediate earlier fence. No conversion failure or drain was recorded.

| Motion metric | R62 | R63 |
| --- | ---: | ---: |
| GPU converted intervals | 874 | 648 |
| Active seconds | 42.225 | 27.849 |
| Frames per second | 20.70 | 23.27 |
| Fence ms | 7.68 | 8.70 |
| Conversion round trip ms | 12.97 | 11.96 |
| Overlap ms | unavailable | 4.83 |
| Last HID event age at latch ms | 56.78 | 47.12 |
| Intervals over 16.667 ms | 89.13% | 83.80% |

The gestures and recording durations differed. R63 activated Preferences
at 165.86 s. The capture through 692 swaps showed no GOP errors, CPU fallback
or Preferences exit. The shorter run does not rule out the long-duration
Preferences watchdog exit seen on R62.

## R64 cache qualification and direct scanout

Before publishing Adreno, run four 4 KiB CP copies with separate controls.
Require at least 48 of 64 dirty and resident lines in the noncoherent
controls and all 1024 expected words in each data check. A pass enables
write-back inner-shareable mappings for driver-owned, CPU-cacheable,
GPU-read-only system buffers. Keep explicit maintenance for writable
buffers and ordinary imports. The CP test does not qualify render writes.

The display work loop grants backboardd one idle slot per sequence. It
excludes the firmware page, visible and pending flips, pinned pages and
quarantined slots. The three task mappings persist. The lease is a protocol
check, with no per-frame hardware unmap. The first use tests colors in
each slot. After the conversion fence retires, check the task, sequence,
slot and display state before programming the flip. Quarantine an
uncertain completion. Never present an unacknowledged buffer.

Image `7abb7bee91dc5006eedbddb2c04db204b34e44377d12c87c2fdbdeff8f5a759e`
matched the full boot_a readback. R64 recorded 64 dirty and 63 resident
lines and all four word checks passed. The release capture reports
owned-ro=1. Detailed counts of skipped maintenance were unavailable.
All three slots were imported. DIRECT reached 1344 with staging=0 and
unsafe=0. GOP reported no errors through 1356 swaps. No conversion failure,
watchdog reset or Preferences exit appeared in this capture.

Run `python scripts/nx769j_display_rate.py CAPTURE` on each release.
The extended R63 baseline includes subsequent activity before the R64
flash. Both runs use paired RATE and FLOW windows with recent input.
The secondary high_input subset requires at least five HID samples and
900 ms per window. One R64 window lacked usable flow data.

| Metric | R63 extended | R64 |
| --- | ---: | ---: |
| Motion intervals | 801 | 1021 |
| Motion FPS | 22.83 | 22.87 |
| Over 16.667 ms | 85.27% | 76.10% |
| Final CPU invalidate and copy ms | 3.38 | 0 |
| Producer fence ms | 9.56 | 10.21 |
| Conversion round trip ms | 12.83 | 12.75 |
| Latch ms | 11.14 | 11.32 |
| Latest HID age at latch ms | 49.86 | 54.51 |
| High input intervals | 566 | 561 |
| High input FPS | 24.05 | 27.35 |
| High input latest HID age at latch ms | 49.99 | 45.23 |

The workloads differ. The high input comparison is exploratory. The
60.33 Hz display counter measures scanout cadence. GPU round trips include
software waits. No hardware timestamps were available. The age of the
latest HID sample does not establish touch-to-photon latency.

## R78 NativeMetal surface synchronization

This experiment adapts the compositor rule in the NX789J t121 scanout
notes and t125 frontend patch at revision `2399474bf91c`. It uses the
existing Adreno 750 NativeMetal V2 renderer, PM4 emitter, GPU conversion
and three leased display slots. R77's experimental pass routing moved
out of the active series. The R77 kernel and loader are byte-identical.

At commit, patch 0032 records writes identified by an IOSurface ID,
fallback surface identity or explicit shadow write root. Only backboardd
uses the additional fence wait. Anonymous no-copy buffers, the private
conversion worker, command buffers with event waits and ordinary app
clients retain their existing scheduling. The synchronous retirement
path waits for the real fence and handles shadow writeback and the
direct lease before dispatching completion callbacks in queue order.

An eligible queued writer waits for its own finished submit sequence
only when there is no other pending submission. The caller drops the
condition lock while waiting. A 100 ms limit on this extra queue drain
does not signal the GPU fence or release resources. Reentrant submit
and callback paths skip that drain. The iOS 27 display family retains
its existing retirement logic. No NX789J kernel object offsets apply.

Run `scripts/test_nx769j_native_render_pace.py` with
`NX769J_RENDER_SOURCE` pointing to the composed tree on macOS. Compare
movement intervals from both swipe speeds, including the first response.
An earlier fence wait can reduce the display wait while increasing the
time before validation. Verify actual frame delivery and visual output.

### Handset checkpoint

R78 read back as `5f54537b88f7c06a033b5d2e1b30ed0da45cb1fe993246f880423a7e4973bafd`.
The user reported normal rendering after checking the home screen,
Control Center and Settings. Copy 77 matched the R68 lock reference in
all 1,955,232 compared RGB565 pixels. The subsequent fourth preview had
a CRC error and was excluded. Sparse checks cannot exclude transient
artifacts. During extended R77 use two panel policy changes appeared
after the original comparison. R78 withdraws that experiment and
changes fence scheduling together, so the visual result alone cannot
identify the cause of the R77 regression.

| Swipe | R77 FPS | R78 FPS | R77 median display fence | R78 median display fence |
| --- | ---: | ---: | ---: | ---: |
| 360 ms | 46.351 | 44.339 | 9.764 ms | 0.002 ms |
| 400 ms | 47.933 | 45.401 | 9.747 ms | 0.002 ms |

The first R78 warmup lost CDC bytes. The comparison covers sessions
2 through 4, with 18 contacts at each speed. The 405 movement intervals
missed 139 refreshes. At the estimated edges 82 were pending validation,
55 were in transfer, one was queued and one was awaiting latch. None
were still waiting for the writer fence. Median down-to-latch times were
99.75 and 105.31 ms. Keep this as a synchronization and visual checkpoint.
The measured throughput remains below R76 and R77.

## R68 NativeMetal application and compositor build

R68 uses the R65 kernel, the UniXNU loader and NativeMetal V2 in both
the compositor and eligible application processes. The K90 branch stays
separate. Its horizontal artifacts disqualified the mixed renderer.

* Patch 0022 handles reflected argument encoders, independent function
  handles and compilation concurrency. It preserves function identity
  across cache hits and snapshots descriptors for asynchronous creation.
* Patch 0023 bounds outstanding command buffers, preserves the callback
  queue and separates timeout from fence retirement. Shared event waits
  retain 64-bit values. Unsupported acceleration structure and resource
  state encoders return nil.
* Patch 0024 corrects mip selection, block-compressed copies, array
  slices and child view offsets. The tests cover guard regions around
  the copied bytes.
* Patch 0025 keeps compute and render pipeline entries in recency order.
  On capacity pressure, evict a single least recently used entry and
  release it outside the device lock. Preserve whole-cache purges under
  memory pressure. This follows the [K90 pipeline cache](https://github.com/iola1999/hackios-xnu-kernel/blob/9ff16cf344f19020bf01c7431c13b2294fd13714/tools/userland-driver/annibalemetal_pipecache.inc)
  with the existing A750 limits of 256 compositor entries and 128 for
  other processes. The patch also adds depth/stencil argument slots and
  pixel/tile coordinate conversions without advertising sparse allocation.

The arm64e SDK inventory for frontend
`694bd956e924c7b45f6536e36a233db35448778a4b25c5f95f45a3c64bd3107e`
matched 502 of 603 direct selectors across 25 protocol pairs, up from
489. Of the 13 additions, six report unavailable functionality. The
inventory excludes 49 protocols with no direct pair. It does not prove
hardware feature support. Mesh shaders, acceleration structures, sparse
allocation, indirect command buffers and the full Metal 4 API remain
outside the verified subset.

Use the nativemetal profile to verify the signed files. Run the four
native API test modules on macOS for the Objective-C and dispatch cases.
For a replay on the first home page stop the background reader and run
`python scripts/nx769j_ui_run.py --scene desktop --tail 32 --out NEW_DIRECTORY`.
Check the corresponding GOP preview for visual defects before comparing
complete gesture sets. The reconnect prelude and optional tail are
excluded from movement timings.

### Hardware result

The installed 96 MiB image matched
`31b6e7dce2a78461f0f4c8c802c158b1e756c1a21c1232accc1cae58ea786ce9`.
The R65 backup, recovery and LUN4 GPT hashes matched. All three GPU
slots latched. The first 1024 reported backboardd submissions used
scoped maintenance with zero invalid plans. A lock screen preview
showed the gradient wallpaper. The operator confirmed normal home
screen and Control Center rendering. The clock text was absent from
that lock screen sample. Check it separately after transitions.

The first six-swipe run reported 26.35 movement FPS and a 66.30 ms
p95. The earlier R65 control reported 27.36 FPS and a 49.73 ms p95.
These single runs did not establish a speedup. The second horizontal
run and the Control Center run lacked valid intervals for all gestures.
The capture also contains a task switcher frame. No test inferred the
foreground scene from the preset name.

## R71 combined build

Use the complete 28-patch series. Rebuild the arm64e Rust FFI and
backend for 0026. Recompile the AIR cache, PM4 emitter and Objective-C++
frontend for 0027 and 0028. Use the matching kernel, DarwinBoot observer
and signed addon in the nativemetal profile. The build checks the
presentation ABI and both fast gesture strings before packing.

* R69 narrows owned-buffer maintenance for a complete, single-dispatch
  display conversion. Method 19 negotiates bit 24 and retains the
  imported surfaces, owned roots and command upload through retirement.
  Incomplete jobs use conservative maintenance. Ordinary application
  drawing still walks owned mappings.
* The ring samples the 19.2 MHz CP counter on either side of the user
  command buffers. Match the conversion sequence, submitting PID and
  retired fence. Reject overwrites, replays and invalid tick intervals.
  This interval ends before the final BV rendezvous. It excludes host
  encoding, display latch and subsequent CPU cache work.
* R70 posts one-shot IOKit software events after lock release or a
  successful fence wait. The display thread still checks the fence.
  Timer retries remain active. The board does not unmask a physical
  GPU interrupt.
* R71 bounds the in-memory shader cache to 128 entries and 4 MiB. A
  serial utility queue writes verified blobs when storage is available.
  Read-ahead uses up to 48 recent keys. The GMEM change skips unnecessary
  preloads only for eligible interior clear tiles. Explicit loads and
  edge contents remain protected.

### Handset evidence

The only boot_a write for R69 through R71 matched
`be2ff66e7f17b425109f350110d612d49ed3b4c4b5fb130bfc09919563c55f0d`.
The R68 backup, LUN4 GPT and recovery matched. The lock screen and home
screen captures showed gradient wallpaper. The last sampled counters
showed 1471 GOP swaps without errors and 1456 valid CP samples averaging
1.421 ms. At 1408 conversions the seven-range plan averaged 2560 KiB
of owned buffers on submission and zero on completion. The wake counters
showed 1278 lock events, one fence event and 50612 timer checks.

| Desktop swipe | Valid sets | Motion intervals | FPS | Commit and wait | Global cache time |
| --- | ---: | ---: | ---: | ---: | ---: |
| R68 400 ms | 1 | 38 | 26.35 | 13.31 ms | 9.25 ms |
| R71 400 ms | 3 | 146 | 32.99 | 5.81 ms | 1.51 ms |
| R71 360 ms | 3 | 113 | 31.13 | 5.48 ms | 1.41 ms |

Five sessions ran both speeds in alternating order. One speed group
lacked complete movement coverage and three had malformed timeline
records. The runner excludes each affected speed group independently.
FPS uses total movement intervals divided by elapsed panel time.
Conversion costs use matching counter endpoints in each accepted run
and include concurrent clients. These measurements do not isolate the
effect of individual patches. The disk cache restart test ran on the
host. A second phone boot would be needed to measure persistent hits.

## R72 renderer working set

The R71 scanout list covers only the private conversion. R72 adds a
separate capability (bit 25) for other eligible jobs. The FFI validates
the descriptor roots and adds implicit render scratch. Unused IB records
carry sorted unique owned handles. The kernel resolves them against the
submitting client, includes each command backing object and holds the
result until retirement. An incomplete list retains the older full
owned-buffer walk. The import portion still describes only imports.

PRODUCER covers backboardd jobs outside the recognized conversion path.
Measure time from the start of cache preparation to submission, from
submission to observed completion, and from observation to release.
The 19.2 MHz command processor interval overlaps the host observations.
RENDER reports owned bytes per phase. PACE counts successor revisits
and timer decisions. Promotion still requires a validated request and
the DPU latch proof.

An accepted touch can request the existing 834 MHz OPP for 180 ms
under the same fresh temperature and supply authorization as the 578 MHz
vote. Both Android bins include this OPP. The HFI reply acknowledges a
request and does not establish actual frequency. The
`nx769j-gpu-touch=0` boot option disables the additional level.

The initial R72 image panicked on a kernel stack overflow after the
first scoped submissions. Both submit and release materialized a Job
temporary on the stack, and submission can retire another job. R72b
copies a constant initial value directly into the heap slot. The arm64e
objects reserve 496 bytes in submit and 240 bytes in release. The driver
build now rejects frames larger than 2048 bytes in NativeAdrenoSubmit.

R72b reached 3644 swaps with no reported GOP error, invalid manifest,
reset or compositor exit in the capture. The producer reported 3644
scoped jobs out of 3648. The home screen preview showed the wallpaper,
Settings icon and dock. One paired run passed both speeds at 53.98 FPS.
Across all four sessions the two valid 400 ms groups reached 51.84 FPS
and the one valid 360 ms group reached 53.98 FPS. Other groups had
malformed or missing records. After motion began, most frames latched
in one beat. At the start of a gesture several consecutive swaps still
arrived about 33 ms apart.

## Source pins

| Input | Revision |
| --- | --- |
| NativeMetal V2 | UniXNU/NativeMetal `24d15979cf470f90b312c2c5db42f41a80638e0b` |
| Mesa compiler | `85fda3b36405bcaea8bffc64aa4f2651dc90770d` |
| Target | arm64e, iphoneos, deployment target 26.5 |
| Kernel fixture | D94AP 24A446, XNU 12377.121.6, arm64e |

`scripts/data/nx769j-nativemetal.json` records the pins and the nine Mesa compiler
archives. Only Mesa's NIR/IR3/compiler static archives are linked; the addon contains
no Turnip runtime.

## Host build

Fetch the two source trees and apply the ordered iOS 27 patches from
`patches/nativemetal/ios27/series`:

```sh
python3 scripts/fetch-nx769j-nativemetal.py --mesa --out .cache/nativemetal-ios27
```

Build the plugin bundle and probe. `MESA_BUILD` must contain the nine archives
listed in `scripts/data/nx769j-nativemetal.json`; `SIGNED` receives the signed flat
directory used by the addon packer:

```sh
python3 scripts/build-nx769j-nativemetal-ios27.py \
  --nativemetal .cache/nativemetal-ios27/nativemetal \
  --mesa-source .cache/nativemetal-ios27/mesa \
  --mesa-build [MESA_BUILD] \
  --pac-rewriter [UNIXNU]/scripts/rust-pac-rewrite.py \
  --out [BUILD_OUT]
```

The script compiles the PM4 and AIR translation units with the Mesa headers, builds
the Rust `native-metal-v2-ffi` static library for `arm64e-apple-ios`, links the
`NativeAdrenoMetal.bundle` plugin, builds `nm-gpubench`, and signs both with the
probe entitlements in `patches/nativemetal/ios27/nmgpubench.entitlements`.
`SIGNED/vktest` is `nm-gpubench` renamed for the existing kernel job trace.
The nine Mesa archives must also be arm64e. The builder uses the existing
UniXNU PAC rewriter at the SHA-256 in the source pin file, with upstream
RustPacBoundary callbacks and a linked-image audit before 4 KiB-page signing.
The arm64e Cargo target needs Rust source and `build-std=std,panic_abort`.

Pack the NGPUADD2 addon and append its module hashes to the owner trust bundle:

```sh
python3 scripts/make-nx769j-gpu-addon.py [TRUST_IN] [ADDON_OUT] [TRUST_OUT] \
  --nmv2 [BUILD_OUT]/signed
```

The packer checks the bundle plist and probe entitlements, then writes:

* `addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal`
* `addons/NativeAdrenoMetal.bundle/Info.plist`
* `addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources`
* `addons/NativeAdrenoMetal.publish`, `addons/NativeAdrenoMetal.clients`, and
  `addons/NativeAdrenoMetal.manifest`
* `bin/vktest` and `daemons/org.unixnu.nx769j.vktest.plist`

Run 13 uses trust bundle
`6e27f116b07a2e9a3f740fffa5902ab0c39f8b85b5a2846d83816aac220e002d`
and a system-client addon. The profile retains earlier hashes for reproducible
historical candidates. Use `--system-clients` to write the service-scoped `*` client policy used by Sheng
and the opt-in `@ios-apps` selector. The current application follow-up can add
`--open-settings` after the original GPU tests. Default packaging leaves this
launch test disabled.

```sh
python3 scripts/make-nx769j-gpu-addon.py [TRUST_IN] [ADDON_OUT] [TRUST_OUT] \
  --nmv2 [BUILD_OUT]/signed --system-clients --open-settings
```

## Kernel and boot inputs

The iOS 27 RAM defconfig force-loads `libNX769JKeys.a` and `libNX769JGpu.a` after
the CDC and ShengUfs archives. The boot command line selects:

* `nx769j-gpu=11` for NativeAdrenoPublish and IOAcceleratorES/AGXAccelerator;
* `sheng-gpu-addon=1` for the read-only `/private/var/ngpu` addon mount;
* `nx769j-gpu-diag=1` for per-owner client and job counters;
* `nx769j-execswap=/usr/sbin/bluetoothd=/private/var/ngpu/bin/vktest` for the
  diagnostic launch path.

Do not set `gpu-addon`: the D94 user-space runtime skips its setup when that boot
argument is present. The shared mount patch was moved to `sheng-gpu-addon` by
`patches/xnu-12377/nx769j-gpu-addon-sheng.patch`.

Two iOS 27 build inputs are required in addition to the device sources:

* The Linux v6.16 files listed in `scripts/data/nx769j-adreno-inputs.json` are
  verified in `device/.cache/adreno-source`.
* `scripts/build-nx769j-gpu.py` resolves the SM8650 feed pinned in `unixnu.lock`
  from `out/feeds` (or `UNIXNU/out/feeds`). The feed must be a Git checkout whose
  HEAD is the pinned commit.
* The iOS 16-only `patches/drivers/Adreno740/ios16-no-gpu-role.patch` is skipped on
  iOS 27 because XNU 12377 already declares `task_get_gpu_role` and
  `PRIO_DARWIN_GPU_*`.

The iOS 27 OID runtime mounts the addon and starts the probe from the run-at-load
vktest plist or the bluetoothd exec swap. The addon's stage check still expects
`/System/Library/LaunchDaemons/org.blu-sharky.adrenoprobed.plist`; its absence is
logged but does not unmount the addon.

## Counter and probe observations

Each heartbeat reports:

* `NX769J GPU clients opened N closed M`;
* `NX769J GPU discovery vktest name ... class ... plugin ... created ...`;
* `NX769J GPU jobs vktest submit ... retire ... drop ...`;
* `NX769J GPU submits calls ... IBs ... max ... over16 ...`.

`vktest` runs all seven original nm-gpubench scenarios with the upstream
defaults of 60 timed iterations and five warmups, with `NM_GPU_TIMESTAMPS=1`. A successful probe prints `nm-gpubench`, the selected device,
the timing and correctness tables, and `overall: PASS`. A negative result is recorded
as the exact device/discovery line and the first error, without selecting Turnip or
metal2adreno as a fallback.

## Current hardware result

The [user-space follow-up](NATIVEMETAL-IOS27-USERLAND.md) has reached real Metal
device discovery, online MSL compilation, guarded compute and seven passing
render scenarios with the arm64e build. Run 13 also records actual backboardd
GPU jobs and Home Screen pixels. Weather and Settings remain separate open
UI checkpoints. This is separate from the earlier kernel repair below.

## Historical kernel and ABI diagnosis

The [December 16 hardware cycle](NATIVEMETAL-IOS27-HARDWARE.md) supersedes the
failure below. Image
`9ffc3e9f8fd21901fb094c8a716f91622bd78c1d3453b222c66f8a905cb0e929`
matched its full boot_a readback, booted through UEFI and UniXNU to the lock
screen, and returned through explicit CDC-EDL to fresh same-path COM10 9008.
GPU metadata and vtables now remain in permanent `__DATA`. GMU/HFI, CP_INIT
and the GPU scratch write completed. That earlier run had a user-space PAC failure.
The later arm64e builds and user-space record supersede that failure status.

The previous image `19a629175fc70cfb96a3d198a1ee5e35a838a18d61becb98d0c4501e3b9a96bb`
was written to active `boot_a` and its complete readback matched. The capture
in `out/sm8650-loop/hw-nmv2-2/final/cdc.raw` records a static-initialization
panic in `OSMetaClass::OSMetaClass` at `0xfffffff00b2433b0`, called from
`__GLOBAL__sub_I_NativeAdrenoPublish.cpp`. It reached corecrypto POST and
stopped before XNU IRQ, HID registration, GPU initialization and the probe.
The corrected build removes GPU data from `__KLDDATA`, which XNU makes
read-only and later reclaims.

The last bootable backup is
`out/sm8650-loop/hw-nmv2-2/final/backup/boot-before.img`, SHA-256
`6030b04b8d1bc867a6d1b082cb9b316d7816ea3ebf115247c7f31a3e21ebf818`.
After the corrected cycle, PnP enumeration on December 16, 2026 reports
`05c6:9008` on COM10 at USB `1-2.2`. The current cycle's backup is the failed
image above. It is retained separately from the earlier bootable backup.

## Existing A750 implementations and iOS backend

[The SM8650 source review](SM8650-METAL-REFERENCES.md) pins the existing
NativeMetal, Caihong, TB710FU, SnapMetal and metal2adreno implementations.
The selected NativeMetal already supplies A750 shader and PM4 support.

Ordered patch `0003-ios-xnu-backend.patch` makes its existing Rust IOKit,
PM4 emission and fence paths available on iOS. The earlier iOS build selected
`MockXnuTransport` and mock submissions because those gates recognized only
macOS. Unit tests and the explicit `host-mock` feature retain their mock paths.

An isolated build with `cargo build --locked --release -p native-metal-v2-ffi
--target aarch64-apple-ios` and `CARGO_PROFILE_RELEASE_LTO=false` completed.
Its library linked into the iOS bundle with the existing ObjC, PM4, AIR and
Mesa objects. Strict ad-hoc signature verification passed. The resulting
bundle imports `IOServiceOpen` and `IOConnectCallStructMethod`. This verifies
host linking and signing. This early arm64 link result is historical. Current arm64e device evidence is
recorded in the user-space follow-up.

The revised repository builder also completed a fresh full build in its own
directory. It used Cargo target `aarch64-apple-ios`, Clang deployment target
`arm64-apple-ios26.5` and the existing pinned Mesa compiler archives. The plugin
and probe passed strict signing checks. All four copied output hashes match
`out/nativemetal-reference-review/full-build-manifest.json`. The plugin SHA-256
is `0d0058eb7e46af44eab6e0066124b099e6b3733ac609325c05743e7cc8540db5`.
The final-binary check rejected the previous mock-only plugin for its missing
`IOConnectCallStructMethod` import and accepted the rebuilt plugin. The build
log retains upstream deprecation and dead-code warnings.

Run the source and conditional-compilation checks on the host with
`python -m unittest discover -s scripts -p 'test_nx769j_nativemetal*.py'`.
Set `NX769J_NATIVEMETAL_SOURCE` to the pristine pinned source when the default
reference snapshot is absent.
